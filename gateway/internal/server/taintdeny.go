package server

import (
	"log"
	"net/http"
	"openassist/gateway/internal/audit"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// denyTaintLedgerUnwritable answers a call this gateway had already decided to allow, after
// RecordRead reports that its own taint row could not be written durably: write-ahead or
// deny, doctrine rule 8's version of "a decision whose record cannot be written is not taken"
// (server.go's audit-unwritable branch). Shared by /authorize (server.go) and /execute's two
// tainting-read sites (execute.go). A second row is written beside the first allow one, best
// effort and logged rather than fatal if it too fails, since the call is refused either way:
// the audit trail then says what the caller was actually told, not only what the engine first
// decided.
func (s *gatewayServer) denyTaintLedgerUnwritable(w http.ResponseWriter, call policy.ToolCall,
	start time.Time, callerKey audit.Attribution) {
	denied := policy.Decision{
		Decision: policy.DecisionDeny,
		Rule:     policy.RuleTaintLedgerUnwritable,
		Reason: "this call reads untrusted content and the taint record of that could not " +
			"be written durably, so it is refused rather than allowed to flow unrecorded — a " +
			"restart before the next write would otherwise leave this trace looking clean " +
			"with the read already delivered (doctrine rule 8)",
	}
	if err := s.auditor.RecordFactFor(callerKey, call, denied, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: could not audit a %s refusal: %v",
			policy.RuleTaintLedgerUnwritable, err)
	}
	writeJSON(w, http.StatusServiceUnavailable, v1.Response{Version: v1.Version, Decision: denied})
}
