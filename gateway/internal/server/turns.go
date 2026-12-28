package server

import (
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"strings"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// handleTurnsBegin mints a capability for one trace. It is a trusted caller's act (web, or
// hostd asking on a host lane), behind the gateway's own bearer and never a capability.
// Minting again for a live trace ends the earlier capability (the resume path), so a trace
// never has two live bearers. The caller states the lineage (ParentTraceID, ParentSpanID,
// Depth) from its own run row, never recalled from this store's `known`, which does not
// survive a restart or outlive DefaultTTL. A fresh trace naming a parent also inherits that
// parent's live taint, write-ahead or deny (see the inheritance check below).
func (s *gatewayServer) handleTurnsBegin(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.TurnBeginResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.TurnBeginResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	// THE FIRST TURN BEGUN SHUTS THE ONE-TIME VOUCHING FOR OLD ROWS (policy.CloseBackfill): from here an agent is live and writing beside the console's rows, and what it writes is outside text.
	// A latch that could not be written is logged and the turn goes on: a refused turn helps nobody, and the latch is shut in memory either way.
	if err := policy.CloseBackfill(); err != nil {
		log.Printf("openassist-gateway: a turn began and the backfill latch could not be written: %v", err)
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.TurnBeginRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.TurnBeginResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read: %v", err)})
		return
	}
	// A MINT THAT NAMES A PARK takes everything from the park's own file (parks.go) and has no other way in.
	if req.Park != "" {
		s.mintPerform(w, req)
		return
	}
	if strings.TrimSpace(req.TraceID) == "" {
		writeJSON(w, http.StatusBadRequest, v1.TurnBeginResponse{Version: v1.Version,
			Error: "trace_id is required"})
		return
	}
	if (len(req.URLs) > 0 || strings.TrimSpace(req.OwnerText) != "") &&
		strings.TrimSpace(req.ParentTraceID) != "" {
		writeJSON(w, http.StatusBadRequest, v1.TurnBeginResponse{Version: v1.Version,
			Error: "urls and owner_text are the owner's own message's; a mint naming a parent carries none"})
		return
	}
	// A MODE NOBODY DEFINED is a 400 before anything is minted (policy/modes.go).
	if !policy.ValidMode(req.Mode) {
		writeJSON(w, http.StatusBadRequest, v1.TurnBeginResponse{Version: v1.Version,
			Error: fmt.Sprintf("mode must be one of %v, or empty to keep the chat's", policy.PermissionModes())})
		return
	}
	// THE TERMS FIRST: a refused job or scope must leave nothing behind, taint copies included.
	ttl, grant, status, why := s.mintTerms(r, req)
	if why != "" {
		writeJSON(w, status, v1.TurnBeginResponse{Version: v1.Version, Error: why})
		return
	}
	// Doctrine rule 8 has to reach this second door that mints a child (attack rt-08). This
	// trusted route takes the caller's stated lineage, so a fresh trace minted here under a
	// parent must not be a clean, uninherited child. Core's launch never answers a /turns/child
	// refusal with this route; it does not run the task instead.
	//
	// Only a genuinely fresh trace is eligible. Every other caller that names a parent is a
	// resume (a retry, a parked task waking up, a reopened conversation) restating the lineage
	// the trace already had from /turns/child, and inheriting again would double the rows for
	// taint it already carries. `policy.HasRunState` and `capabilities.Known` are the freshness
	// bar /turns/child holds a spawn to.
	//
	// Write-ahead or deny, as for /turns/child: a parent's taint that cannot be copied durably
	// refuses the whole mint, before `Begin` runs, rather than hand back a capability for a
	// child this ledger cannot prove is tainted after a restart.
	if strings.TrimSpace(req.ParentTraceID) != "" &&
		!policy.HasRunState(req.TraceID) && !s.capabilities.Known(req.TraceID) {
		if !policy.InheritTaint(req.ParentTraceID, req.TraceID) {
			log.Printf("openassist-gateway: refusing a /turns/begin spawn: the parent's "+
				"taint could not be copied durably for %q", req.TraceID)
			writeJSON(w, http.StatusServiceUnavailable, v1.TurnBeginResponse{Version: v1.Version,
				Error: "this parent has read untrusted content and that taint could not be " +
					"copied to the child durably, so the mint is refused (taint-ledger-unwritable)"})
			return
		}
		// Handles only after the taint copy held: a refused mint leaves the child nothing.
		policy.InheritHandles(req.ParentTraceID, req.TraceID)
		policy.NoteSpawn(req.ParentTraceID, req.TraceID)
		policy.InheritMode(req.ParentTraceID, req.TraceID)
	}
	token, expiresMs, err := s.capabilities.BeginWith(
		req.TraceID, req.ParentTraceID, req.ParentSpanID, req.Depth, ttl, grant)
	if errors.Is(err, capability.ErrScopeLocked) {
		writeJSON(w, http.StatusConflict, v1.TurnBeginResponse{Version: v1.Version, Error: err.Error()})
		return
	}
	if err != nil {
		writeJSON(w, http.StatusInternalServerError,
			v1.TurnBeginResponse{Version: v1.Version, Error: err.Error()})
		return
	}
	// After the mint, so a refused one binds nothing. A re-mint restates the session, and one that
	// names none keeps the binding it had. A new trace under a parent that names none (a task's
	// retry) reads for its parent's session, as a /turns/child does.
	session, ownerText := strings.TrimSpace(req.SessionID), req.OwnerText
	if session == "" && strings.TrimSpace(req.ParentTraceID) != "" {
		session = policy.SessionOfTrace(req.ParentTraceID)
	}
	// A task's words are its terms' instructions, read from the console's file and from nowhere else, and its session is its own, per run.
	if name, isTask := strings.CutPrefix(grant.Principal, policy.TaskPrincipalPrefix); isTask {
		if term, err := s.currentPolicy().TaskTermsFor(name); err == nil {
			session, ownerText = policy.TaskSessionKey(name, req.TraceID), term.Instructions
		}
	}
	policy.BindTraceSession(req.TraceID, session)
	// THE ONE PLACE A MODE IS BOUND: this door, behind the gateway's own bearer. A task's turn states none and is Manual.
	if _, isTask := strings.CutPrefix(grant.Principal, policy.TaskPrincipalPrefix); !isTask {
		policy.BindTraceMode(req.TraceID, session, req.Mode, req.PlanApproved)
	}
	// After the taint copy above, so a spawn is already struck from the runs a summary may be signed for (policy.NoteRunBegun).
	policy.NoteRunBegun(req.TraceID)
	policy.RecordOwnerText(session, ownerText)
	s.currentPolicy().IssueOwnerURLs(req.TraceID, req.URLs)
	writeJSON(w, http.StatusOK, v1.TurnBeginResponse{
		Version: v1.Version, Capability: token, ExpiresMs: expiresMs,
		Posture: postureOf(req.TraceID)})
}

// handleTurnsEnd marks this trace's own capability ended: it keeps answering OK through the
// deployment's grace, the window a call already in flight needs to land, then is refused. It
// releases nothing else: a run's grants and a trace's taint keep the release paths and TTLs
// they have everywhere else. A pause ends the leg the same way a settle does (the console's
// relay calls end_turn in its `finally`), and a parked run keeps its grants and taint until
// it is released or expires, so ending a capability early cannot launder what the turn read
// or was allowed.
func (s *gatewayServer) handleTurnsEnd(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.TurnEndResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.TurnEndResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.TurnEndRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.TurnEndResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read: %v", err)})
		return
	}
	count := 0
	if s.capabilities.End(req.TraceID) {
		count = 1
	}
	writeJSON(w, http.StatusOK, v1.TurnEndResponse{Version: v1.Version, Ended: count})
}

// handleTurnsCheck is hostd's own introspection: is this bearer a live capability, and for
// which trace. Behind the gateway's own bearer, asked fresh every time — never cached,
// which is what makes a revocation immediate.
func (s *gatewayServer) handleTurnsCheck(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.TurnCheckResponse{Version: v1.Version})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.TurnCheckResponse{Version: v1.Version})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.TurnCheckRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.TurnCheckResponse{Version: v1.Version})
		return
	}
	c, ok := s.capabilities.CheckWithRoot(req.Capability, s.turnGrace)
	// A PERFORM CAPABILITY OPENS NO DOOR BUT THE SENTINEL'S: hostd's turn routes and the console's courier routes ask this question and
	// believe the answer, so one `ok: false` closes model use, spend and every forwarded call for it at once. It needs none of them: the room
	// start and the call go through the sentinel and the broker, on tickets.
	if ok && c.Kind == capability.KindPerform {
		writeJSON(w, http.StatusOK, v1.TurnCheckResponse{Version: v1.Version})
		return
	}
	answer := v1.TurnCheckResponse{
		Version: v1.Version, OK: ok, TraceID: c.TraceID, Principal: c.Principal, ExpiresMs: c.ExpiresMs, RootTraceID: c.RootTraceID}
	// A TASK'S BUDGET IS ITS TERMS', read now and not carried on the capability: terms the console has since withdrawn leave no budget to spend.
	if name, isTask := strings.CutPrefix(c.Principal, policy.TaskPrincipalPrefix); ok && isTask {
		budget := 0.0
		if term, err := s.currentPolicy().TaskTermsFor(name); err == nil {
			budget = term.Budget()
		}
		answer.BudgetUSD = &budget
	}
	writeJSON(w, http.StatusOK, answer)
}

// handleTurnsChild mints a capability for a subagent's own trace. The bearer is the parent's
// own live capability, never the gateway's token: nobody else may say whose child a trace
// is. Live means CheckLive, not Check: an already-ended parent mints no child, grace or not,
// because minting is new work and not a call already in flight.
//
// The child's trace must be unknown. Under Begin's ordinary rules (mint, and whatever the
// trace held is forgotten) any live capability could name another live trace's id, inherit
// its run grants and taint, and revoke its real capability in the same call. A trace
// carrying run state the policy engine already has (`policy.HasRunState`: a grant, a taint
// read, a handle) is refused here, before the store is asked; one the capability store
// already knows is refused by BeginFresh, the same locked operation that mints, so the check
// and the mint cannot race two callers naming one fresh trace.
//
// parent_span_id is required: it is the one piece of the child's lineage the parent's
// capability does not carry, and what a presented call's own claim is bound to
// (`bearerOrCapability`'s callers refuse a sibling's span as they refuse a stranger's trace).
//
// The depth ceiling is enforced here as well as at /authorize's `spawn`: a capability
// already at the policy's `max_subagent_depth` is refused 403 before the body is read, off
// the parent's recorded depth, and again inside BeginFresh under its lock as the atomic
// backstop. Without it, code running in the agent (not the model, which `spawn-nested`
// stops at /authorize) could mint a child every DefaultTTL and chain capabilities forever;
// rule 3 names this ceiling, not a turn's expiry, as what bounds a hijacked agent's reach.
func (s *gatewayServer) handleTurnsChild(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.TurnChildResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	const prefix = "Bearer "
	got := r.Header.Get("Authorization")
	presented := ""
	if strings.HasPrefix(got, prefix) {
		presented = strings.TrimSpace(got[len(prefix):])
	}
	parentTrace, _, parentDepth, live := s.capabilities.CheckLive(presented)
	if !live {
		writeJSON(w, http.StatusUnauthorized, v1.TurnChildResponse{Version: v1.Version,
			Error: "a live parent capability is required as the bearer"})
		return
	}
	// A perform capability is handed to the agent and mints no child: a child lives DefaultTTL and carries the task's real budget, which
	// would be model calls with the agent's own prompt, unattended, from a tap that was for one call.
	if g, _ := s.capabilities.Grant(presented, s.turnGrace); g.Kind == capability.KindPerform {
		writeJSON(w, http.StatusForbidden, v1.TurnChildResponse{Version: v1.Version,
			Error: "a capability that runs one parked call mints no child"})
		return
	}
	ceiling := s.currentPolicy().MaxSubagentDepth
	if parentDepth >= ceiling {
		writeJSON(w, http.StatusForbidden, v1.TurnChildResponse{Version: v1.Version,
			Error: fmt.Sprintf("a child capability cannot mint a child: depth %d is the ceiling",
				ceiling)})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.TurnChildRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.TurnChildResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read: %v", err)})
		return
	}
	if strings.TrimSpace(req.TraceID) == "" {
		writeJSON(w, http.StatusBadRequest, v1.TurnChildResponse{Version: v1.Version,
			Error: "trace_id is required"})
		return
	}
	if strings.TrimSpace(req.ParentSpanID) == "" {
		writeJSON(w, http.StatusBadRequest, v1.TurnChildResponse{Version: v1.Version,
			Error: "parent_span_id is required"})
		return
	}
	if len(req.URLs) > 0 {
		writeJSON(w, http.StatusBadRequest, v1.TurnChildResponse{Version: v1.Version,
			Error: "urls are the owner's own message's; a child inherits its parent's and carries none"})
		return
	}
	if s.refuseWiderChild(w, presented, req, time.Now()) {
		return
	}
	if policy.HasRunState(req.TraceID) {
		writeJSON(w, http.StatusConflict, v1.TurnChildResponse{Version: v1.Version,
			Error: "this trace is already known; a child capability only mints for a " +
				"fresh one"})
		return
	}
	// The capability store's own freshness too, not only policy's, and before InheritTaint:
	// InheritTaint runs ahead of BeginFresh, so its durable write precedes the one lock that
	// makes "fresh" and "mint" atomic. `HasRunState` answers for policy's run-grant, taint and
	// handle maps and `Known` for this store's. A trace BeginFresh would refuse must not have
	// taint copied into it first, or a parent that read something after an earlier, still-known
	// spawn attempt could reach back into that trace on every repeated POST. BeginFresh stays
	// the atomic backstop for the race it closes; the residue is at most a duplicate row on the
	// race's winner, which `taintedSources` already de-duplicates.
	if s.capabilities.Known(req.TraceID) {
		writeJSON(w, http.StatusConflict, v1.TurnChildResponse{Version: v1.Version,
			Error: "this trace is already known; a child capability only mints for a " +
				"fresh one"})
		return
	}
	// Doctrine rule 8 follows the spawn, before the capability is minted rather than after: a
	// tainted parent's child must start tainted, or the spawn itself launders what the parent
	// read past the ask (attack rt-08). Write-ahead or deny, as for an ordinary tainting read
	// (RecordRead, taint.go): a copy that cannot be written durably refuses the spawn rather
	// than hand back a capability for a child this ledger cannot prove is tainted after a
	// restart. Running before BeginFresh is what makes "refuse" mean "mint nothing":
	// `BeginFresh` has no bucket to undo, and `Store.End` only starts a grace window, which
	// would leave a minted capability usable for one. The two freshness checks above proved
	// `req.TraceID` has no state of its own, so InheritTaint has nothing to merge with.
	if !policy.InheritTaint(parentTrace, req.TraceID) {
		log.Printf("openassist-gateway: refusing a /turns/child spawn: the parent's taint "+
			"could not be copied durably for %q", req.TraceID)
		writeJSON(w, http.StatusServiceUnavailable, v1.TurnChildResponse{Version: v1.Version,
			Error: "this parent has read untrusted content and that taint could not be " +
				"copied to the child durably, so the spawn is refused (taint-ledger-unwritable)"})
		return
	}
	policy.InheritHandles(parentTrace, req.TraceID)
	policy.InheritMode(parentTrace, req.TraceID)
	token, expiresMs, fresh, err := s.capabilities.BeginFreshScoped(
		req.TraceID, parentTrace, req.ParentSpanID, ceiling, s.childTTL(presented), req.Scope,
		s.currentPolicy().ScopeWithin)
	if errors.Is(err, capability.ErrDepthCeiling) {
		writeJSON(w, http.StatusForbidden, v1.TurnChildResponse{Version: v1.Version,
			Error: fmt.Sprintf("a child capability cannot mint a child: depth %d is the ceiling",
				ceiling)})
		return
	}
	if errors.Is(err, capability.ErrScopeWider) {
		s.writeWiderChild(w, presented, req, time.Now(), "a child may only narrow its parent's scope, "+
			"and "+fmt.Sprintf("%q", req.Scope)+" is not within the parent's scope now in force (or the parent is no longer live)")
		return
	}
	if errors.Is(err, capability.ErrUnknownParent) {
		writeJSON(w, http.StatusForbidden, v1.TurnChildResponse{Version: v1.Version,
			Error: "this gateway has no record of the parent; a child needs a lineage it can prove"})
		return
	}
	if err != nil {
		writeJSON(w, http.StatusInternalServerError,
			v1.TurnChildResponse{Version: v1.Version, Error: err.Error()})
		return
	}
	if !fresh {
		writeJSON(w, http.StatusConflict, v1.TurnChildResponse{Version: v1.Version,
			Error: "this trace is already known; a child capability only mints for a " +
				"fresh one"})
		return
	}
	// A child reads for its parent's session: its answers carry that session's posture, less the chat's recall when its brief carried none.
	policy.BindChildSession(req.TraceID, parentTrace, req.ParentSpanID)
	policy.NoteSpawn(parentTrace, req.TraceID)
	writeJSON(w, http.StatusOK, v1.TurnChildResponse{
		Version: v1.Version, Capability: token, ExpiresMs: expiresMs})
}
