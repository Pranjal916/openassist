package server

import (
	"fmt"
	"log"
	"net/http"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/policy"
)

// A capability carries a principal and a scope. The principal is the service the hop table
// named for the /turns/begin that minted it ("svc:<caller>", or "svc:trusted" when nothing
// named one). The scope is the name of an entry in policy.json's `scopes`, looked up in the
// policy in force on every check and never copied into the capability: a /reload that edits
// the entry applies to a live capability at once, and one that removes it makes the
// capability refuse everything (policy.ScopeRefusal). Empty is unscoped.

// principalFor is the principal a /turns/begin from this request mints: the latest minter's, so a
// re-mint records the hop caller that made it (the scope, unlike the principal, never changes).
func principalFor(r *http.Request) string {
	return bearerAs(hops.CallerFrom(r.Context())).Principal
}

// bearerAs is who a call acted as when it presented the standing bearer over the hop socket
// naming caller (empty when nothing named one): its fair-queue key and its principal.
func bearerAs(caller string) audit.Attribution {
	if caller != "" {
		return audit.Attribution{CallerKey: audit.CallerForBearer(caller), Principal: "svc:" + caller}
	}
	return audit.Attribution{CallerKey: audit.CallerForBearer(caller), Principal: "svc:trusted"}
}

// mintGrant is the grant /turns/begin mints with: this caller's principal and the scope the body
// asked for. A scope the policy does not define is answered here, before anything is minted.
func (s *gatewayServer) mintGrant(r *http.Request, scope, parentTrace string) (capability.Grant, string) {
	g := capability.Grant{Principal: principalFor(r), Scope: scope}
	if scope == "" {
		return g, ""
	}
	pol := s.currentPolicy()
	if _, ok := pol.Scopes[scope]; !ok {
		return capability.Grant{}, fmt.Sprintf("scope %q is not defined in the policy's scopes", scope)
	}
	// A resumed child restates the narrower scope it was spawned with, which differs from its
	// parent's: let the store accept the difference only when the policy holds it within.
	if held := s.capabilities.GrantOf(parentTrace).Scope; parentTrace != "" && held != "" && held != scope {
		if pol.ScopeWithin(scope, held) {
			g.WithinParentOf = held
		}
	}
	return g, ""
}

// refuseWiderChild answers a /turns/child whose stated scope is not defined (400) or not within the
// presented parent's (403 scope-wider-than-parent, audited), and says whether it did. An unscoped
// parent may state any defined scope. Nothing has been minted when this runs.
func (s *gatewayServer) refuseWiderChild(w http.ResponseWriter, presented string, req v1.TurnChildRequest,
	start time.Time) bool {
	if req.Scope == "" {
		return false
	}
	pol := s.currentPolicy()
	if _, ok := pol.Scopes[req.Scope]; !ok {
		writeJSON(w, http.StatusBadRequest, v1.TurnChildResponse{Version: v1.Version,
			Error: fmt.Sprintf("scope %q is not defined in the policy's scopes", req.Scope)})
		return true
	}
	g, live := s.capabilities.Grant(presented, s.turnGrace)
	if !live || g.Scope == "" || pol.ScopeWithin(req.Scope, g.Scope) {
		return false // the store re-checks under its lock at the mint (ErrScopeWider)
	}
	return s.writeWiderChild(w, presented, req, start,
		fmt.Sprintf("a child may only narrow its parent's scope: %q is not within %q", req.Scope, g.Scope))
}

// writeWiderChild audits and answers the 403 scope-wider-than-parent refusal.
func (s *gatewayServer) writeWiderChild(w http.ResponseWriter, presented string, req v1.TurnChildRequest,
	start time.Time, why string) bool {
	call := policy.ToolCall{TraceID: req.TraceID, ParentSpanID: req.ParentSpanID, Tool: "turns_child"}
	d := policy.Decision{Decision: policy.DecisionDeny, Rule: policy.RuleScopeWiderThanParent, Reason: why}
	root, _ := s.capabilities.Root(presented, s.turnGrace)
	if err := s.auditor.RecordFactFor(audit.Attribution{CallerKey: audit.CallerKeyForRoot(root)}, call, d, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: audit write failed on a refusal: %v", err)
	}
	writeJSON(w, http.StatusForbidden, v1.TurnChildResponse{Version: v1.Version,
		Error: policy.RuleScopeWiderThanParent + ": " + why})
	return true
}

// refuseCall is the check every route that takes a capability or the bearer runs once the body names its trace: the
// standing bearer may not replay a minted trace (standing.go), and a capability may not call
// outside its scope. True when it refused.
func (s *gatewayServer) refuseCall(w http.ResponseWriter, r *http.Request, viaCapability bool,
	call policy.ToolCall, start time.Time, callerKey audit.Attribution) bool {
	if s.refuseStandingReplay(w, viaCapability, call, start, callerKey) {
		return true
	}
	return viaCapability && (s.refuseOutsidePerform(w, r, call, start, callerKey) ||
		s.refuseOutOfScope(w, r, call.Tool, call, start, callerKey) ||
		s.refuseOutsideRoom(w, call, start, callerKey))
}

// refuseOutsideRoom answers 403 room-tool-unnamed when this MCP tool's plugin has no room started in the trace, or the
// tool is not one its spec names. The offer already hides such a tool; this is the refusal if a model calls it anyway.
func (s *gatewayServer) refuseOutsideRoom(w http.ResponseWriter, call policy.ToolCall, start time.Time,
	callerKey audit.Attribution) bool {
	why := s.rooms.refusal(call.TraceID, call.Tool)
	if why == "" {
		return false
	}
	s.refuse(w, http.StatusForbidden, call, policy.RuleRoomToolUnnamed, why, start, callerKey)
	return true
}

// refuseOutOfScope answers 403 scope-outside, audited under the capability's caller key, when the
// presented capability's scope does not admit tool. tool is what the scope is asked about.
func (s *gatewayServer) refuseOutOfScope(w http.ResponseWriter, r *http.Request, tool string,
	call policy.ToolCall, start time.Time, callerKey audit.Attribution) bool {
	g, live := s.capabilities.Grant(bearerToken(r), s.turnGrace)
	if !live {
		s.refuse(w, http.StatusUnauthorized, call, policy.RuleUnauthenticated,
			"this capability ended before its scope could be read", start, callerKey)
		return true
	}
	why := s.currentPolicy().ScopeRefusal(g.Scope, tool)
	if why == "" {
		return false
	}
	s.refuse(w, http.StatusForbidden, call, policy.RuleScopeOutside, why, start, callerKey)
	return true
}

// stampCaller sets what the sentinel knows about a capability's call and the caller cannot state: its
// depth and, for the job grants (policy/jobegress.go, jobread.go, browse.go), the principal and scope the
// capability was minted for. Principal and Scope are `json:"-"`, so a standing bearer or a terminal
// arrives with both empty.
func (s *gatewayServer) stampCaller(call *policy.ToolCall, r *http.Request, depth int) {
	call.Depth = depth
	call.Principal, call.Scope, call.Kind = "", "", ""
	if g, live := s.capabilities.Grant(bearerToken(r), s.turnGrace); live {
		call.Principal, call.Scope, call.Kind = g.Principal, g.Scope, g.Kind
	}
}
