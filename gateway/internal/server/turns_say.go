package server

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strings"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// handleTurnsSay takes what the owner typed while a turn was running. It is /turns/begin's owner_text and urls for a message that arrives
// after the turn began, and it is the console's act alone: the gateway's own bearer, never a capability, so the agent (which holds a turn's
// capability and can write any row in its own database) cannot say the owner's words. It mints nothing and changes no posture.
//
// The run must be the owner's own (a run with a parent carries none of the owner's words, as a mint naming a parent carries none), live, and bound to
// the session the console names: the words go to that session's log and the message's URLs to this trace.
func (s *gatewayServer) handleTurnsSay(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, v1.TurnSayResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.TurnSayResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var req v1.TurnSayRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.TurnSayResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be read: %v", err)})
		return
	}
	session := strings.TrimSpace(req.SessionID)
	if strings.TrimSpace(req.TraceID) == "" || session == "" || strings.TrimSpace(req.OwnerText) == "" {
		writeJSON(w, http.StatusBadRequest, v1.TurnSayResponse{Version: v1.Version,
			Error: "trace_id, session_id and owner_text are required"})
		return
	}
	parent, live := s.capabilities.ParentOf(req.TraceID)
	if !live {
		writeJSON(w, http.StatusConflict, v1.TurnSayResponse{Version: v1.Version,
			Error: "this trace has no live turn to say it in"})
		return
	}
	if parent != "" {
		writeJSON(w, http.StatusBadRequest, v1.TurnSayResponse{Version: v1.Version,
			Error: "the owner's words are the owner's own run's; a run with a parent carries none"})
		return
	}
	if bound := policy.SessionOfTrace(req.TraceID); bound != session {
		writeJSON(w, http.StatusBadRequest, v1.TurnSayResponse{Version: v1.Version,
			Error: "this trace is not bound to that session; words go to the session the turn runs in"})
		return
	}
	policy.RecordOwnerText(session, req.OwnerText)
	s.currentPolicy().IssueOwnerURLs(req.TraceID, req.URLs)
	writeJSON(w, http.StatusOK, v1.TurnSayResponse{Version: v1.Version, Said: true})
}
