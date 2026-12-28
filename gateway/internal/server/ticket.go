package server

import (
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"strings"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/policy"
	"openassist/gateway/internal/ticket"
)

// handleRedeem spends a ticket for exactly the call it was minted for. Only a room start's is minted now (roomstart.go),
// so every other slug finds no ticket bound to it and is refused.
//
// The process on the other end holds the room's secrets and could always open them itself; this
// gateway cannot enforce against it and does not pretend to. What it enforces is against everything
// that does not hold them: the control plane, the untrusted side of this boundary and the one
// asking. Redeeming before a secret is read is what makes a decision here a precondition of the
// start rather than a message somebody is trusted to have read.
func (s *gatewayServer) handleRedeem(w http.ResponseWriter, r *http.Request) {
	start := time.Now()
	if r.Method != http.MethodPost {
		s.refuse(w, http.StatusMethodNotAllowed, policy.ToolCall{},
			policy.RuleBadMethod, "POST required", start, audit.Unauthenticated)
		return
	}
	if !s.bearerOK(r) {
		s.refuse(w, http.StatusUnauthorized, policy.ToolCall{}, policy.RuleUnauthenticated,
			"Authorization: Bearer <the instance's api token> required", start, audit.Unauthenticated)
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var presented v1.RedeemRequest
	if err := json.NewDecoder(r.Body).Decode(&presented); err != nil {
		s.refuse(w, http.StatusBadRequest, policy.ToolCall{}, policy.RuleMalformedRequest,
			fmt.Sprintf("request body could not be parsed: %v", err), start, s.bearerAttribution(r))
		return
	}

	binding := ticket.Binding(presented.Slug, strings.ToUpper(presented.Method), presented.Path,
		presented.BodySHA256)
	if presented.Slug == ticket.RoomStartSlug && strings.ToUpper(presented.Method) == ticket.RoomStartMethod {
		binding = ticket.RoomStartBinding(presented.Path)
	}
	err := s.tickets.Redeem(presented.Ticket, binding)
	if err != nil {
		// 403 rather than 404: "this call is not authorised" is a different fact from "no
		// such route", and only the first is one the caller can act on. The reason is the
		// error's own sentence, which says nothing about which ticket ids exist.
		writeJSON(w, http.StatusForbidden, v1.RedeemResponse{
			Version: v1.Version, OK: false, Error: err.Error(),
			Hint: "ask the gateway about this call and present the ticket it gives back. " +
				"A ticket authorises one call, once, for thirty seconds.",
		})
		return
	}

	// THE ROW THAT SAYS IT HAPPENED. The decision was recorded when the ticket was minted;
	// this is the other half, and they are different facts — a call authorised and never
	// made is not a call made.
	call := policy.ToolCall{Tool: policy.RoomStartTool, ToolInput: map[string]any{
		"slug": presented.Slug, "method": presented.Method, "path": presented.Path}}
	if err := s.auditor.RecordOutcomeFor(s.bearerAttribution(r), call,
		audit.Outcome{Rule: policy.RuleTicketSpent},
		time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: a spent ticket was not recorded: %v", err)
	}
	writeJSON(w, http.StatusOK, v1.RedeemResponse{Version: v1.Version, OK: true})
}
