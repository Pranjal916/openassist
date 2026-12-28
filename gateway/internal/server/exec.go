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
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/exectoken"
	"openassist/gateway/internal/policy"
	"openassist/gateway/internal/shell"
)

// execTicketFor mints the runner's own signed ticket when this decision allows a shell
// command, or the room broker's when it allows a plugin call, and "" for everything else: a
// refusal, any other tool, a build with no signing key, or a caller that named no runner_boot
// to bind the ticket to. The ticket is returned only after its nonce is tracked (Mark), so a
// ticket that leaves this function always has an entry /exec/outcome can consume, never the
// reverse, which would let a report race a mint that had not finished.
func (s *gatewayServer) execTicketFor(c policy.ToolCall, d policy.Decision) string {
	if s.execKey == nil || d.Decision != policy.DecisionAllow {
		return ""
	}
	claims, ok := s.execClaimsFor(c)
	if !ok {
		return ""
	}
	// No runner_boot, no ticket. A ticket this process cannot bind to the runner that will verify
	// it would still work after that runner restarts, replayed against the fresh process's cleared
	// nonce memory. The caller names the boot (`core.agent.gate` asks the runner for its own boot
	// id before it asks here), never this process: nothing short of the runner's own say-so means
	// anything to bind against. For a plugin call the boot is the room's: the broker's boot plus
	// the room id, which its start reply carries.
	runnerBoot := strings.TrimSpace(c.RunnerBoot)
	if runnerBoot == "" {
		log.Printf("openassist-gateway: refusing to mint an exec ticket with no runner_boot")
		return ""
	}
	// A missing trace_id is normalized as the runner's own fallback does (`trace_id or
	// "unnamed"`, core/agent/bash._bash_over_the_socket), so the ticket's claim and the runner
	// agree in a caller that sends none. core never sends an empty one for a real run.
	traceID := c.TraceID
	if traceID == "" {
		traceID = "unnamed"
	}
	nonce, err := exectoken.NewNonce()
	if err != nil {
		log.Printf("openassist-gateway: could not mint an exec ticket's nonce: %v", err)
		return ""
	}
	now := time.Now()
	expires := now.Add(c.Budget() + exectoken.ExpirySkew)
	claims.V, claims.TraceID, claims.SpanID, claims.Cwd = exectoken.Version, traceID, c.SpanID, c.Cwd
	claims.IssuedMs, claims.ExpiresMs, claims.Nonce, claims.RunnerBoot = now.UnixMilli(), expires.UnixMilli(), nonce, runnerBoot
	// A shell command a human tapped runs unlocked; every other is locked by the runner. Only a shell ticket says so.
	claims.Approved = claims.Kind == exectoken.KindShell && policy.HumanApproved(d)
	// Every other shell command lands where the sentinel placed it, or the runner runs nothing: the places were judged by following
	// links on this process's disk, and the runner follows them on its own. A tapped command is the line the owner was shown, as it is unlocked.
	if claims.Kind == exectoken.KindShell && !claims.Approved {
		claims.Contained = d.Contained
	}
	ticket, err := exectoken.Mint(s.execKey, claims)
	if err != nil {
		log.Printf("openassist-gateway: could not sign an exec ticket: %v", err)
		return ""
	}
	// The outcome window, not the ticket's own `expires` (see `exectoken.OutcomeWindow`): a
	// command may run far longer than the ticket stays good for signature purposes, and its
	// outcome report must still find its nonce. The trace and span are marked too, so a report
	// attributing this nonce's outcome to a different call is refused rather than trusted.
	s.execOutcomes.Mark(nonce, expires.Add(exectoken.OutcomeWindowFor(s.currentPolicy().MaxBashSeconds)), traceID, c.SpanID)
	return ticket
}

// execClaimsFor is what a ticket for this allowed call is about, and false for a call that gets none.
//
// A SHELL TICKET IS NEVER A PLUGIN TICKET, and the kind is signed because the fingerprint cannot tell them apart: a shell
// ticket hashes the command text and a plugin ticket hashes `tool NUL ns NUL cwd NUL arguments`, so a command spelled as
// that preimage hashes alike. A plugin ticket names its tool as a claim of its own, though a call with no arguments has a fingerprint of its
// own (the hash holds the tool and the place), so a ticket for one argument-less tool is not good for another by either claim. Its fingerprint is the one the approval binds, so
// the tap of a held draft (ruleHold) is a ticket for exactly the arguments the card showed.
//
// A plugin call gets a ticket only in a trace that started a room for its plugin and whose spec names the tool: the same
// refusal that answers the call at the door, asked again here because a ticket is worth more than an answer. The standing
// bearer cannot start a room, so a call under it has none.
func (s *gatewayServer) execClaimsFor(c policy.ToolCall) (exectoken.Claims, bool) {
	if shell.IsTool(c.Tool) {
		command, _ := c.ToolInput["command"].(string)
		if command == "" {
			return exectoken.Claims{}, false
		}
		return exectoken.Claims{Kind: exectoken.KindShell, CommandSHA256: exectoken.CommandSHA256(command)}, true
	}
	if _, bare, isMCP := policy.SplitWireName(c.Tool); isMCP && bare != "" && s.rooms.refusal(c.TraceID, c.Tool) == "" {
		return exectoken.Claims{Kind: exectoken.KindPlugin, Tool: c.Tool,
			CommandSHA256: digest.InputSHA256(c.Tool, c.ToolInput, digest.Context{Ns: c.Ns, Cwd: c.Cwd})}, true
	}
	return exectoken.Claims{}, false
}

// handleExecOutcome records what an allowed shell command actually did, reported by the
// cell: the runner itself holds no network to report with, so every reply it gives the cell
// over the socket is relayed here, refusals included.
//
// One report per nonce this gateway minted. A nonce it never signed, or one already reported,
// is 409: the row that says a command ran is written once, by the one call entitled to write
// it. A refusal carries no nonce (the runner never returns one for a ticket it would not
// run), so every refusal is recorded under `runner-refused-unsigned`, bound to the trace and
// span of the call that was refused.
//
// A capability's trace binds the report as it does /authorize and /execute, before the body
// touches the nonce ledger: a capability presenting someone else's trace must not burn that
// trace's nonce on its own say-so.
func (s *gatewayServer) handleExecOutcome(w http.ResponseWriter, r *http.Request) {
	start := time.Now()
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, v1.ExecOutcomeResponse{
			Version: v1.Version, Error: "POST required"})
		return
	}
	capTrace, capParent, capParentSpan, _, viaCapability, authed, callerKey := s.bearerOrCapability(r)
	if !authed {
		writeJSON(w, http.StatusUnauthorized, v1.ExecOutcomeResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var body v1.ExecOutcomeRequest
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.ExecOutcomeResponse{Version: v1.Version,
			Error: fmt.Sprintf("the body could not be parsed: %v", err)})
		return
	}
	if s.refuseStandingOutcome(w, viaCapability, body, start, callerKey) {
		return
	}
	if err := validateExecOutcome(body); err != nil {
		writeJSON(w, http.StatusBadRequest, v1.ExecOutcomeResponse{
			Version: v1.Version, Error: err.Error()})
		return
	}
	// trace_id is checked exact; parent_trace_id and parent_span_id only when given. Nothing on
	// this wire populates them, so an exact match would refuse every real report from a
	// capability bound to a real lineage. The nonce check below binds the report to the trace and
	// span the ticket was minted for (`execOutcomes.Consume`), so a forged lineage claim has no
	// nonce to spend.
	if viaCapability && (body.TraceID != capTrace ||
		(body.ParentTraceID != "" && body.ParentTraceID != capParent) ||
		(body.ParentSpanID != "" && body.ParentSpanID != capParentSpan)) {
		call := policy.ToolCall{TraceID: body.TraceID, SpanID: body.SpanID, Tool: "Bash"}
		reason := fmt.Sprintf("this capability was minted for trace %s; it authorises only "+
			"that trace_id and the lineage it was minted under", capTrace)
		d := policy.Decision{Decision: policy.DecisionDeny, Rule: policy.RuleTraceNotYours,
			Reason: reason}
		if err := s.auditor.RecordFactFor(callerKey, call, d, time.Since(start).Microseconds()); err != nil {
			log.Printf("openassist-gateway: audit write failed on a refusal: %v", err)
		}
		writeJSON(w, http.StatusForbidden, v1.ExecOutcomeResponse{
			Version: v1.Version, Error: reason})
		return
	}

	rule := policy.RuleRunnerExec
	if body.Nonce != "" {
		// Checked against what this nonce was minted for, not trusted from the body: a report naming
		// a trace or span the ticket never bound is refused like an unknown nonce, so the row's
		// attribution is the sentinel's own.
		//
		// Reserved here, committed by surviving to the end of this function: Consume claims the
		// nonce so a concurrent duplicate cannot claim it while this row is written, and Release
		// below undoes the claim if the row never lands, since a legitimate retry must not be
		// refused for a write that never happened.
		if err := s.execOutcomes.Consume(body.Nonce, body.TraceID, body.SpanID); err != nil {
			writeJSON(w, http.StatusConflict, v1.ExecOutcomeResponse{
				Version: v1.Version, Error: err.Error()})
			return
		}
	} else {
		rule = policy.RuleRunnerRefusedUnsigned
	}

	call := policy.ToolCall{TraceID: body.TraceID, SpanID: body.SpanID, Tool: "Bash"}
	outcome := audit.Outcome{
		ExitCode: body.Exit, TimedOut: body.Status == "timeout", Failed: body.Reason,
		Rule: rule, DurationMs: body.DurationMs, BytesOut: body.BytesOut,
	}
	if err := s.auditor.RecordRefusableOutcomeFor(callerKey, call, outcome, time.Since(start).Microseconds()); err != nil {
		// The reservation is released, not left burned: an audit write this gateway could not
		// durably perform did not happen (as handleAuthorize answers a decision with
		// `policy.RuleAuditUnwritable`), and a nonce still marked reported would refuse a legitimate
		// retry.
		if body.Nonce != "" {
			s.execOutcomes.Release(body.Nonce)
		}
		log.Printf("openassist-gateway: an exec outcome was not recorded, releasing its nonce: %v", err)
		writeJSON(w, http.StatusServiceUnavailable, v1.ExecOutcomeResponse{Version: v1.Version,
			Error: "this outcome could not be recorded, and a report that leaves no row is " +
				"not one this machine accepts: retry — the nonce is still live"})
		return
	}
	writeJSON(w, http.StatusOK, v1.ExecOutcomeResponse{Version: v1.Version, OK: true})
}

// validateExecOutcome is the one shape /exec/outcome accepts, checked before any of it
// touches the nonce ledger or the audit log: a bearer buys authentication, not a free pass to
// write any shape into either. Every failure names its own field.
func validateExecOutcome(body v1.ExecOutcomeRequest) error {
	if body.TraceID == "" {
		return fmt.Errorf("trace_id is required")
	}
	if body.SpanID == "" {
		return fmt.Errorf("span_id is required")
	}
	switch body.Status {
	case "ok", "timeout", "exception", "refused":
	default:
		return fmt.Errorf("status must be one of ok, timeout, exception, refused — got %q",
			body.Status)
	}
	// Exit is not checked for sign. A negative exit code is `core/runner/protocol.run_shell`'s
	// correct answer for a command a signal killed (Python's returncode convention), and it
	// already rides the wire for an ordinary "ok" report. Rejecting it would turn the case that
	// most needs its row written into a 400.
	if body.BytesOut < 0 {
		return fmt.Errorf("bytes_out must not be negative")
	}
	if body.DurationMs < 0 {
		return fmt.Errorf("duration_ms must not be negative")
	}
	// A nonce is what a verified attempt carries back; the runner never returns one for a ticket
	// it refused, so its presence and "refused" are opposites, not two independent fields.
	if body.Status == "refused" {
		if body.Nonce != "" {
			return fmt.Errorf("nonce must be empty when status is refused — nothing was " +
				"verified to spend one against")
		}
	} else if body.Nonce == "" {
		return fmt.Errorf("nonce is required unless status is refused")
	}
	switch body.Status {
	case "refused", "exception":
		if body.Reason == "" {
			return fmt.Errorf("reason is required when status is %q", body.Status)
		}
	default:
		if body.Reason != "" {
			return fmt.Errorf("reason must be empty when status is %q", body.Status)
		}
	}
	return nil
}
