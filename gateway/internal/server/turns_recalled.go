package server

import (
	"encoding/json"
	"fmt"
	"net/http"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// handleTurnsRecalled takes a turn's word, before its model runs, that it is about to be handed notes the memory search found for it
// (policy.RecordRecall). The bearer is the turn's own capability, because the turn is assembled in the agent; the standing bearer owns no
// chat and is refused. The chat is the one the capability's trace is bound to and the body names none, so a post can only raise its own
// chat's posture. A recall whose row could not be written is refused (503), and core then hands the turn no notes.
func (s *gatewayServer) handleTurnsRecalled(w http.ResponseWriter, r *http.Request) {
	refuse := func(status int, why string) {
		writeJSON(w, status, v1.TurnRecalledResponse{Version: v1.Version, Error: why})
	}
	if r.Method != http.MethodPost {
		refuse(http.StatusMethodNotAllowed, "POST required")
		return
	}
	trace, _, _, _, viaCapability, ok, _ := s.bearerOrCapability(r)
	if !ok {
		refuse(http.StatusUnauthorized, "Authorization: Bearer <the turn's capability> required")
		return
	}
	if !viaCapability {
		refuse(http.StatusForbidden, "a recall is told under the turn's own capability; the standing bearer owns no chat")
		return
	}
	if g, _ := s.capabilities.Grant(bearerToken(r), s.turnGrace); g.Kind == capability.KindPerform {
		refuse(http.StatusForbidden, "a capability that runs one parked call recalls nothing: no model reads it")
		return
	}
	// Python's json escapes every non-ASCII character as \uXXXX and a control byte the same way: up to six bytes for each byte of the text.
	r.Body = http.MaxBytesReader(w, r.Body, 6*policy.MaxRecallTextBytes+(1<<10))
	var req v1.TurnRecalledRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		refuse(http.StatusBadRequest, fmt.Sprintf("the body could not be read as {\"notes\": n, \"text\": lines}: %v", err))
		return
	}
	held, written := policy.RecordRecall(trace, req.Notes, req.Text, req.Outside)
	if !written {
		refuse(http.StatusServiceUnavailable, "the chat's private posture could not be written, so the turn is not handed the notes")
		return
	}
	writeJSON(w, http.StatusOK, v1.TurnRecalledResponse{Version: v1.Version, Held: held})
}
