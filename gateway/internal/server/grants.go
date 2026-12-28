package server

import (
	"encoding/json"
	"fmt"
	"net/http"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// THE GRANT ROUTES: /grants/release (core, when a run settles), and GET /grants and
// POST /grants/revoke (the Approvals page, through core). All three take the standing bearer
// and nothing else, because none of them can write a grant: one lists, two take away.

// handleReleaseGrants forgets the run grants of runs that have settled: core names each run's
// keys when it ends (its trace, and for a background task the key its web grant was tapped
// under), so an "Allow for this task" ends with the task rather than when a timer guesses it
// has (policy/rungrants.go).
//
// It takes the same bearer as /reload and nothing more. The grants part can only take away: a
// caller naming the wrong run costs that run a tap, and nothing is decided here (every call a grant
// would have admitted is decided again, and recorded, when it arrives). The taint part lowers a
// label (a chat's posture, when the key is its session), which is why it is the console's bearer
// alone, and why it is not "only Start clean": a chat's delete and a task run's end release too.
// Not audited.
func (s *gatewayServer) handleReleaseGrants(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.ReleaseResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.ReleaseResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var asked v1.ReleaseRequest
	if err := json.NewDecoder(r.Body).Decode(&asked); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.ReleaseResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read as {\"keys\": [...]}: %v", err)})
		return
	}
	// Taint releases beside run grants, under the same keys: a run's trace, a task's
	// `sub:<parent trace>:<spawn span>` key, or `session:<id>`, a conversation's posture. The grants
	// part can only take away. THE TAINT PART LOWERS A LABEL, which is why it is the console's
	// bearer alone (the standing token, never a turn's capability): Start clean, a chat's delete and
	// the end of a task run ask for it, and a key that names nothing releases nothing. The two counts stay apart on
	// the wire: summing them into `released` would redefine a field `api/v1/request.go` and
	// `schema.json` document as a count of run grants.
	policy.ReleaseHandles(asked.Keys)
	writeJSON(w, http.StatusOK, v1.ReleaseResponse{Version: v1.Version,
		Released:      policy.ReleaseRunGrants(asked.Keys),
		TaintReleased: policy.ReleaseTaint(asked.Keys)})
}

// handleListGrants answers GET /grants: every run and task grant this gateway holds, in the
// words the card showed, for the Approvals page's Standing grants card. Read-only.
func (s *gatewayServer) handleListGrants(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.GrantsResponse{Version: v1.Version, Grants: []v1.Grant{}, Error: "GET required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.GrantsResponse{Version: v1.Version,
			Grants: []v1.Grant{}, Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	out := []v1.Grant{}
	for _, g := range policy.LiveGrants() {
		out = append(out, v1.Grant{ID: g.ID, What: g.What, Tool: g.Tool, Target: g.Target,
			Scope: g.Scope, GrantedAt: g.GrantedAt, Until: g.Until,
			ApprovalID: g.ApprovalID, LastUsed: g.LastUsed})
	}
	writeJSON(w, http.StatusOK, v1.GrantsResponse{Version: v1.Version, Grants: out})
}

// handleRevokeGrant answers POST /grants/revoke {id}: the grant is dropped, so the next call it
// would have admitted asks again. An id no live grant has is a 404. Not audited, like a
// release: nothing is decided here, and the next call is decided, and recorded, when it comes.
func (s *gatewayServer) handleRevokeGrant(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.RevokeResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.RevokeResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var asked v1.RevokeRequest
	if err := json.NewDecoder(r.Body).Decode(&asked); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.RevokeResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read as {\"id\": \"...\"}: %v", err)})
		return
	}
	revoked, err := policy.RevokeGrantKept(asked.ID)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, v1.RevokeResponse{Version: v1.Version,
			Error: "the grant is dropped until a restart, which would bring it back: " + err.Error()})
		return
	}
	if !revoked {
		writeJSON(w, http.StatusNotFound, v1.RevokeResponse{Version: v1.Version,
			Error: "no live grant has that id"})
		return
	}
	writeJSON(w, http.StatusOK, v1.RevokeResponse{Version: v1.Version, Revoked: true})
}

// handleInheritPosture answers POST /posture/inherit {from, to}: a forked conversation starts under
// its parent's posture, so a fork is never a way to a clean one. The standing bearer and nothing
// else, like the release route beside it; it can only add (policy.InheritSessionPosture joins one
// posture into another), writes no grant, and an unwritable ledger is an error the caller must not
// start the fork past. Not audited: nothing is decided here.
func (s *gatewayServer) handleInheritPosture(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.InheritPostureResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.InheritPostureResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var asked v1.InheritPostureRequest
	if err := json.NewDecoder(r.Body).Decode(&asked); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.InheritPostureResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read as {\"from\": ..., \"to\": ...}: %v", err)})
		return
	}
	if !policy.InheritSessionPosture(asked.From, asked.To) {
		writeJSON(w, http.StatusConflict, v1.InheritPostureResponse{Version: v1.Version,
			Error: "the posture could not be carried over (two different session keys are required, and the taint ledger must be writable)"})
		return
	}
	writeJSON(w, http.StatusOK, v1.InheritPostureResponse{Version: v1.Version, Inherited: true})
}
