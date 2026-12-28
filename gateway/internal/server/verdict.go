package server

import (
	"encoding/json"
	"fmt"
	"net/http"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/policy"
)

// verdictResponse is what POST /verdict answers: the decision this gateway would make of the call, its rule, whether it holds the
// call as irreversible, the fingerprint it read and its tag over all of them (policy.VerdictMAC).
type verdictResponse struct {
	Version      int    `json:"version"`
	Decision     string `json:"decision"`
	Rule         string `json:"rule"`
	Irreversible bool   `json:"irreversible"`
	Fingerprint  string `json:"fingerprint"`
	MAC          string `json:"mac,omitempty"`
	// Unread is policy.Preview's: a shell line held only for code this gateway cannot read. Under the tag (policy.VerdictMAC).
	Unread bool `json:"unread,omitempty"`
	// Held is the card this gateway draws for the call when it holds it (audit.Shown: the spool record, its action and preview tag), so the
	// console draws a mode's card from the same rendering as the same call's card in Act. Absent for a call with nothing to show.
	Held json.RawMessage `json:"held,omitempty"`
	// ChatClass and ChatPrefixes are what "Allow for this chat" on the held call would write (policy/classgrants.go). Words for the card,
	// under the tag (policy.VerdictMAC); the grant itself is worked out again from the call when the tap is spent.
	ChatClass    string   `json:"chat_class,omitempty"`
	ChatPrefixes []string `json:"chat_prefixes,omitempty"`
}

// handleVerdict answers POST /verdict {the /authorize body}: what /authorize would decide of a call a conversation's mode held before it
// reached this gateway, asked by the console over the call on record (core/security/modeverdict.py). IT CHANGES NOTHING: no tap is spent,
// no ticket minted, no grant marked used and no audit row written for an answer, so asking cannot stand in for a decision. Only the
// standing bearer is taken; the answer carries the decision, the rule's name, the irreversible flag and whether that flag is only for code
// it cannot read (`unread`), never a reason or matched text,
// and the card the call is drawn as when held (`held`), which renders the console's own arguments and nothing the policy matched.
func (s *gatewayServer) handleVerdict(w http.ResponseWriter, r *http.Request) {
	start := time.Now()
	if r.Method != http.MethodPost {
		s.refuse(w, http.StatusMethodNotAllowed, policy.ToolCall{}, policy.RuleBadMethod, "POST required", start, audit.Unauthenticated)
		return
	}
	// THE CONSOLE'S ROUTE: the standing bearer only (`services.sentinel.console`), never a turn's capability, so neither the agent nor a room
	// can use it as a silent oracle on what the rules would say.
	if !s.bearerOK(r) {
		s.refuse(w, http.StatusUnauthorized, policy.ToolCall{}, policy.RuleUnauthenticated,
			"Authorization: Bearer <the instance's api token> required", start, audit.Unauthenticated)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var call policy.ToolCall
	if err := json.NewDecoder(r.Body).Decode(&call); err != nil {
		s.refuse(w, http.StatusBadRequest, call, policy.RuleMalformedRequest,
			fmt.Sprintf("request body could not be parsed as a tool call: %v", err), start, audit.Unauthenticated)
		return
	}
	verdict := s.currentPolicy().Preview(call)
	content := policy.Fingerprint(call)
	writeJSON(w, http.StatusOK, verdictResponse{Version: v1.Version, Decision: verdict.Decision, Rule: verdict.Rule,
		Irreversible: verdict.Irreversible, Unread: verdict.Unread, Fingerprint: content,
		MAC: policy.VerdictMAC(call.TraceID, call.SpanID, call.Tool, content, verdict), Held: audit.Shown(call, verdict.Decided()),
		ChatClass: verdict.ChatClass, ChatPrefixes: verdict.ChatPrefixes})
}
