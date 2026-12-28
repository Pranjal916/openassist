package server

import (
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// mintTerms settles what /turns/begin mints with: the ttl, and the principal and scope of the
// grant. A body naming a job takes all three from that job's manifest in the policy in force: the
// principal job:<name>, its scope, and a ttl clamped to its ttl_secs_max. A job the policy does not
// declare, or a scope that disagrees with the manifest's, is refused here and nothing is
// minted. A body naming no job has its ttl clamped to turn_ttl_secs_max.
func (s *gatewayServer) mintTerms(r *http.Request, req v1.TurnBeginRequest) (time.Duration, capability.Grant, int, string) {
	pol := s.currentPolicy()
	asked := time.Duration(req.TTLSeconds * float64(time.Second))
	// A TASK'S OCCURRENCE CANNOT BE RESUMED. A trace named task-leg:<id> is minted naming its task, or naming a park (parks.go), and
	// nothing else: a mint that names neither is a stray, and the store would otherwise re-mint it as svc:trusted with an empty scope, a
	// trusted service's authority for a run the owner never agreed to. It covers task traces on every road (`openassist resume`, a tap on a
	// stray card); a forged run with a plain trace id is today's chat-resume surface, still bound by the sentinel call by call.
	if strings.HasPrefix(req.TraceID, policy.TaskLegPrefix) && req.Task == "" {
		return 0, capability.Grant{}, http.StatusConflict, "a task's occurrence is minted naming its task, or its park: a trace named " +
			policy.TaskLegPrefix + "… cannot be resumed under another principal"
	}
	if req.Task != "" || strings.HasPrefix(s.capabilities.GrantOf(req.TraceID).Principal, policy.TaskPrincipalPrefix) {
		return s.mintTask(req, asked)
	}
	job := req.Job
	kept := ""
	// A re-mint of a live job's trace stays that job: its principal and its manifest's ttl. Naming
	// another job is refused, as naming another scope is.
	if rec := s.capabilities.GrantOf(req.TraceID); strings.HasPrefix(rec.Principal, policy.JobPrincipalPrefix) {
		if job != "" && policy.JobPrincipalPrefix+job != rec.Principal {
			return 0, capability.Grant{}, http.StatusConflict, fmt.Sprintf(
				"this trace was minted as %s and keeps it; it cannot be re-minted as job %q", rec.Principal, job)
		}
		if job == "" {
			job, kept = strings.TrimPrefix(rec.Principal, policy.JobPrincipalPrefix), rec.Principal
		}
	}
	if job == "" {
		grant, why := s.mintGrant(r, req.Scope, req.ParentTraceID)
		return clampTTL(asked, pol.TurnTTLMax()), grant, http.StatusBadRequest, why
	}
	principal, scope, ttlMax, ok := pol.MintJob(job)
	if !ok && kept != "" {
		// The manifest is gone (a reload removed it): the trace keeps its principal and scope, and
		// the general ceiling applies.
		grant, why := s.mintGrant(r, req.Scope, req.ParentTraceID)
		grant.Principal = kept
		return clampTTL(asked, pol.TurnTTLMax()), grant, http.StatusBadRequest, why
	}
	if !ok {
		return 0, capability.Grant{}, http.StatusBadRequest, fmt.Sprintf("job %q is not declared in the policy's jobs", job)
	}
	if pol.Jobs[job].RootOnly && (req.ParentTraceID != "" || req.ParentSpanID != "" || req.Depth != 0) {
		return 0, capability.Grant{}, http.StatusBadRequest, fmt.Sprintf(
			"job %q is minted as a fresh root (root_only): a mint naming a parent trace, span or depth is refused", job)
	}
	// The freshness bar handleTurnsBegin holds a spawn to: a known trace keeps its taint, lineage and grants.
	if pol.Jobs[job].RootOnly && (s.capabilities.Known(req.TraceID) || policy.HasRunState(req.TraceID)) &&
		s.capabilities.GrantOf(req.TraceID).Principal != principal {
		return 0, capability.Grant{}, http.StatusConflict, fmt.Sprintf(
			"job %q is minted as a fresh root (root_only): trace %q is already live as another principal", job, req.TraceID)
	}
	if req.Scope != "" && req.Scope != scope {
		return 0, capability.Grant{}, http.StatusBadRequest, fmt.Sprintf("job %q is minted under scope %q, not %q",
			job, scope, req.Scope)
	}
	return clampTTL(asked, ttlMax), capability.Grant{Principal: principal, Scope: scope}, http.StatusOK, ""
}

// mintTask settles /turns/begin for a standing task: principal task:<name>, minted only against terms the console wrote. It is a fresh root
// (no parent), with no scope of its own (a plugin's tools cannot be listed in a static scope; the task's boundary is its terms and the hard
// lines). A live task trace re-minted without naming a task (a resume after a card) keeps its principal, as a job's does; naming another task,
// or a job, is refused.
func (s *gatewayServer) mintTask(req v1.TurnBeginRequest, asked time.Duration) (time.Duration, capability.Grant, int, string) {
	pol := s.currentPolicy()
	live := s.capabilities.GrantOf(req.TraceID).Principal
	name := req.Task
	if held, isTask := strings.CutPrefix(live, policy.TaskPrincipalPrefix); isTask {
		if name != "" && name != held {
			return 0, capability.Grant{}, http.StatusConflict, fmt.Sprintf(
				"this trace was minted as %s and keeps it; it cannot be re-minted as task %q", live, name)
		}
		if req.Job != "" {
			return 0, capability.Grant{}, http.StatusConflict, fmt.Sprintf("this trace was minted as %s and keeps it", live)
		}
		return clampTTL(asked, pol.TurnTTLMax()), capability.Grant{Principal: live}, http.StatusOK, ""
	}
	switch {
	case req.Job != "":
		return 0, capability.Grant{}, http.StatusBadRequest, "a mint names a job or a task, not both"
	case req.ParentTraceID != "" || req.ParentSpanID != "" || req.Depth != 0 || req.Scope != "":
		return 0, capability.Grant{}, http.StatusBadRequest, fmt.Sprintf(
			"task %q is minted as a fresh root with no scope of its own: a mint naming a parent, a depth or a scope is refused", name)
	case req.OwnerText != "" || req.SessionID != "" || len(req.URLs) > 0:
		return 0, capability.Grant{}, http.StatusBadRequest, fmt.Sprintf(
			"task %q has no words, session or urls of its own: its words are its terms' instructions", name)
	}
	if _, err := pol.TaskTermsFor(name); err != nil {
		if errors.Is(err, policy.ErrNoTerms) {
			return 0, capability.Grant{}, http.StatusBadRequest, fmt.Sprintf(
				"task %q has no terms in the policy in force: the console writes them when the owner agrees to the task, and a task without them mints nothing", name)
		}
		return 0, capability.Grant{}, http.StatusBadRequest, "not minted: " + err.Error()
	}
	return clampTTL(asked, pol.TurnTTLMax()), capability.Grant{Principal: policy.TaskPrincipalPrefix + name}, http.StatusOK, ""
}

// clampTTL is the ttl a capability is minted with: what was asked (none: DefaultTTL) never above
// ceiling (none: DefaultTTL). The store fills a zero with DefaultTTL, so a ceiling above it lets a
// caller ask for more than the default but not for more than the policy allows.
func clampTTL(asked, ceiling time.Duration) time.Duration {
	if ceiling <= 0 {
		ceiling = capability.DefaultTTL
	}
	if asked <= 0 {
		asked = capability.DefaultTTL
	}
	if asked > ceiling {
		return ceiling
	}
	return asked
}

// childTTL is how long a child of the presented capability lives: DefaultTTL, and for a child of a
// job principal no longer than that job's ttl_secs_max, so a job's ttl bound holds for its subagents.
func (s *gatewayServer) childTTL(parent string) time.Duration {
	g, _ := s.capabilities.Grant(parent, s.turnGrace)
	if !strings.HasPrefix(g.Principal, policy.JobPrincipalPrefix) {
		return capability.DefaultTTL
	}
	if _, _, ttlMax, ok := s.currentPolicy().MintJob(strings.TrimPrefix(g.Principal, policy.JobPrincipalPrefix)); ok {
		return clampTTL(capability.DefaultTTL, ttlMax)
	}
	return capability.DefaultTTL
}
