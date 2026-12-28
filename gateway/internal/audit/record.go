package audit

// The rows themselves: the JSONL shape, the two ways a decision is recorded (what the engine
// decided, and what came of it) and the predicates that shape them. audit.go has the lifecycle.

import (
	"fmt"
	"log"
	"time"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
	"openassist/gateway/internal/shell"
)

// auditRecord is the exact JSONL shape written per decision. The raw tool_input is never logged
// because it can hold the user's private content: only the extracted host and path are recorded,
// so an egress or containment denial is diagnosable without it. The one narrow exception is
// `input_digest`, a redacted rendering cut to 240 bytes (digest.Of), written for a need_approval
// decision (a human cannot meaningfully approve an action that is never written down) and for a
// decision isApprovedRule admits, whose arguments Host and Path cannot carry, and for any call of a search or a fetch that is not
// refused: what it sends, with each private value in it masked (policy leavingLine), so History shows what left.
type auditRecord struct {
	TsMs        int64  `json:"ts_ms"`
	TraceID     string `json:"trace_id"`
	SpanID      string `json:"span_id"`
	Ns          string `json:"ns"`
	Tool        string `json:"tool"`
	ToolUseID   string `json:"tool_use_id"`
	SessionID   string `json:"session_id"`
	Decision    string `json:"decision"`
	Rule        string `json:"rule"`
	Reason      string `json:"reason"`
	Host        string `json:"host,omitempty"`
	Path        string `json:"path,omitempty"`
	InputDigest string `json:"input_digest,omitempty"`
	// InputSHA256 fingerprints the arguments, where InputDigest renders them for a person. The
	// rendering is lossy, so two commands differing only after byte 240 share a string: comparing
	// it on resume asks whether the call looks like the approved one, this asks whether it is. A
	// hash discloses nothing, so it may ride the permanent log while the full action may not.
	InputSHA256 string `json:"input_sha256,omitempty"`
	// Cwd is where the call would run. The fingerprint covers it, and core needs this row to mint
	// an amended fingerprint against the place the original was shown in.
	Cwd string `json:"cwd,omitempty"`
	// Mutating: this allowed call changed something on this machine. The audit is what the
	// approval tap was traded for, so "what did the machine change" must be cheap to answer.
	Mutating bool `json:"mutating,omitempty"`
	// WouldAsk is the rule an observing rule would have asked with; the decision is unchanged.
	WouldAsk string `json:"would_ask,omitempty"`
	// Strict is the strict shell reader's answer to this call's command line, written beside Decision and Rule so the two can be compared row by row: `pass`, `ask` or `bounce`.
	// StrictReason is why it would not pass: the reason id and the program (`computed-word:git pull`, `unknown-program:gh`), never an argument, and only a name (a word that could be a
	// secret is `other`; docs/specs/shell-allowlist.md, "What ships today: shadow"). Both are empty for a call that
	// runs no shell command, and while `shell_reader` is off. Observation only: the decision is the same with or without them.
	Strict       string `json:"strict,omitempty"`
	StrictReason string `json:"strict_reason,omitempty"`
	// Private is the private-data check's observation (`class`, `source`, `would`): never the value.
	Private *policy.PrivateMatch `json:"private_match,omitempty"`
	// Ticket: whether a signed permit went to an outside performer with this allow: the runner (a shell command) or the room (a plugin call or its start).
	// Never the ticket itself. It does not say whether a call left the machine: a fetch or search the gateway performs itself and a built-in tool carry no ticket. It says a
	// permit was minted; a call refused after its row was written has a denial row beside this one.
	Ticket bool `json:"ticket,omitempty"`
	// Parked and ParkID: this pause was filed as a card for the morning (policy/parks.go), under the sentinel's own id.
	Parked bool   `json:"parked,omitempty"`
	ParkID string `json:"park_id,omitempty"`
	// ExitCode, TimedOut and OutputDropped are written on the outcome row, not the decision row:
	// "approved and never ran" and "ran" are different facts about an irreversible action.
	ExitCode      *int `json:"exit_code,omitempty"`
	TimedOut      bool `json:"timed_out,omitempty"`
	OutputDropped int  `json:"output_dropped,omitempty"`
	// DurationMs and BytesOut are a runner exec's own outcome, reported by the cell because the
	// runner itself has no network to report over.
	DurationMs int64 `json:"duration_ms,omitempty"`
	BytesOut   int   `json:"bytes_out,omitempty"`
	// Outcome and Results are written only on a `broker-searched` row (see broker.Outcome*).
	Outcome string `json:"outcome,omitempty"`
	Results int    `json:"results,omitempty"`
	// Prev is the SHA-256 (hex) of the previous audit line's raw bytes (see Auditor.lastHash);
	// ChainGenesis on the first line ever. Raw bytes, so a new field never breaks an old row.
	Prev string `json:"prev"`
	// ApprovalID: this call ran because a human tapped approve on exactly it. Written on the
	// spend; the approvals table records the decision, not the execution it authorised.
	ApprovalID string `json:"approval_id,omitempty"`
	// Scope is `run` on a spend or a repeat admitted by "Allow for this task", `once` on an
	// ordinary spend.
	Scope     string `json:"scope,omitempty"`
	LatencyUs int64  `json:"latency_us"`
	// ParentTrace, ParentSpan and Depth link a background task's row to the spawn that started
	// it.
	ParentTrace string `json:"parent_trace_id,omitempty"`
	ParentSpan  string `json:"parent_span_id,omitempty"`
	Depth       int    `json:"depth,omitempty"`
	// Caller is the fair-queue key (fairness.go) this row was attributed to: a capability hash,
	// the standing bearer, anon or internal, never a trace id. Written on every row, never
	// derived on read.
	Caller string `json:"caller"`
	// Principal is who acted, in the words a person reads: `svc:<service>` for a call under the
	// standing bearer or a capability a service minted, `job:<name>` for a scheduled job's.
	// Caller is a queue key; this is the name. Empty before authentication succeeded, and a
	// reader treats a missing key as "not named", never as an error.
	Principal string `json:"principal,omitempty"`
}

// Attribution is whom a row is written for: the fair-queue key (see Caller) and the principal
// that acted. Both come from how the request was AUTHENTICATED, never from the body.
type Attribution struct {
	CallerKey string
	Principal string
}

// Unauthenticated attributes a row written before any caller was named: the anonymous queue
// and no principal.
var Unauthenticated = Attribution{CallerKey: CallerAnonymous}

// Record appends one audit line for a decision and does not return until it is on disk. It is
// safe for concurrent use and rotates to a new file when the UTC date changes. Production code
// does not call Record: an HTTP handler writes under its caller's own key through RecordFor,
// RecordFactFor or one of the outcome forms.
func (a *Auditor) Record(c policy.ToolCall, d policy.Decision, latencyMicros int64) error {
	return a.RecordAs(CallerInternal, c, d, latencyMicros)
}

// RecordAs is Record, attributed to caller's own fair queue rather than CallerInternal.
//
// caller must come from how the call was authenticated (the server's bearerOrCapability), never
// from c.TraceID or any other field the request body carries: a holder of the standing bearer can
// assert any trace no capability was minted for. Its error is load-bearing: a row that cannot be
// written is a decision that must not be taken (see writer.go).
func (a *Auditor) RecordAs(caller string, c policy.ToolCall, d policy.Decision, latencyMicros int64) error {
	return a.RecordFor(Attribution{CallerKey: caller}, c, d, latencyMicros)
}

// RecordFor is RecordAs for a caller whose principal is known: the row carries both.
func (a *Auditor) RecordFor(who Attribution, c policy.ToolCall, d policy.Decision, latencyMicros int64) error {
	return a.recordFor(who, c, d, latencyMicros, true, false)
}

// RecordTicketedFor is RecordFor for an allow a ticket was minted for: the row says so (`ticket`), and says nothing for a decision that is not an allow.
func (a *Auditor) RecordTicketedFor(who Attribution, c policy.ToolCall, d policy.Decision, latencyMicros int64, ticketed bool) error {
	return a.recordFor(who, c, d, latencyMicros, true, ticketed)
}

// RecordFactFor is RecordFor for a row that records something already decided or done: the
// caller logs a failure and carries on, so a backlogged row must be written late rather than
// withdrawn. A row whose caller's queue stayed full for the whole deadline is not written at all;
// it is counted and reported as an audit-dropped row. Use RecordFor only where an error from here
// makes the caller refuse the call, and for every row that grants something.
func (a *Auditor) RecordFactFor(who Attribution, c policy.ToolCall, d policy.Decision, latencyMicros int64) error {
	return a.recordFor(who, c, d, latencyMicros, false, false)
}

func (a *Auditor) recordFor(who Attribution, c policy.ToolCall, d policy.Decision, latencyMicros int64, withdrawable, ticketed bool) error {
	caller := who.CallerKey
	// Host and path come from the decision, not from a second look at the arguments: the engine
	// already resolved them, whatever the tool calls its path or destination argument.
	host, path := d.Host, d.Path

	// The digest and fingerprint are written only when a person is about to be asked, or when one
	// already was and this call is the spend of that tap: the moments a human is accountable for
	// the arguments. An ordinary allowed or denied call logs no input at all, but for what a search or a fetch sends (below).
	shown := ""
	inputSHA := ""
	approvalID := ""
	cwd := ""
	parkID := ""
	if d.Decision == policy.DecisionNeedApproval {
		shown = shownOf(c, d)
		inputSHA = digest.InputSHA256(c.Tool, c.ToolInput, callContext(c))
		cwd = c.Cwd
		// The whole action, out of band (preview.go). Soft on every failure: an approval that
		// cannot be illustrated must still be recorded. Logged, not swallowed, because a card
		// that silently falls back to the digest looks like a call with short arguments.
		if err := a.WriteHeld(c, d); err != nil {
			log.Printf("openassist-gateway: held-call spool failed, card falls back to the digest: %v", err)
		}
		// The binding this gateway checks later. The spool is what a card is drawn from; the hold
		// is what /execute compares a resumed call against, so spending a tap needs a pause this
		// process actually held, not an id and fingerprint a caller could mint. A hold that
		// cannot be written costs a refusal when the owner taps, the safe direction, so it is
		// logged, not fatal.
		if err := policy.RecordHold(policy.Hold{
			SpanID: c.SpanID, Tool: c.Tool, InputSHA256: inputSHA,
			Ns: c.Ns, Cwd: c.Cwd, TsMs: time.Now().UnixMilli(), Rule: d.Rule,
		}); err != nil {
			log.Printf("openassist-gateway: a hold was not written, so the approval for this "+
				"call will not be honoured on /execute: %v", err)
		}
		// A PARKED CALL IS WRITTEN DOWN OR REFUSED: the file under /audit is what the morning's tap runs, so a call whose file cannot be
		// written is refused as unrecorded, as an allow with no row is, and the run is told so.
		if d.Parked {
			id, err := a.fileParked(c, d)
			if err != nil {
				return err
			}
			parkID = id
		}
	} else if isApprovedRule(d.Rule) {
		shown = shownOf(c, d)
		inputSHA = digest.InputSHA256(c.Tool, c.ToolInput, callContext(c))
		cwd = c.Cwd
		approvalID = c.ApprovalID
	} else if d.Decision == policy.DecisionAllow && shell.IsTool(c.Tool) {
		// Every shell allow carries the fingerprint and the place it would run, so a reader can
		// confirm the exec ticket was minted against this row's binding and not another allowed
		// call's.
		inputSHA = digest.InputSHA256(c.Tool, c.ToolInput, callContext(c))
		cwd = c.Cwd
	}
	// WHAT LEFT: a search or a fetch writes what it sends, an ordinary allow included, with each private value in it masked
	// (policy leavingLine), so History shows the URL and not only the host. A refusal sent nothing and keeps no line.
	if d.Leaving != "" && d.Decision != policy.DecisionDeny {
		shown = digest.Bound(d.Leaving)
	}
	scope := ""
	switch d.Rule {
	case policy.RuleApproved:
		scope = "once"
		if c.ApprovalScope == policy.ScopeRun || c.ApprovalScope == policy.ScopeMark {
			scope = c.ApprovalScope
		}
	case policy.RuleApprovedForTask:
		scope = policy.ScopeRun
	}
	if d.Scope != "" && scope != "" {
		scope = d.Scope
	}

	rec := auditRecord{
		TsMs:        time.Now().UnixMilli(),
		TraceID:     c.TraceID,
		SpanID:      c.SpanID,
		Ns:          c.Ns,
		Tool:        c.Tool,
		ToolUseID:   c.ToolUseID,
		SessionID:   c.SessionID,
		Decision:    d.Decision,
		Rule:        d.Rule,
		Reason:      d.Reason,
		Host:        host,
		Path:        path,
		InputDigest: shown,
		InputSHA256: inputSHA,
		Cwd:         cwd,
		Mutating:    d.Mutating,
		WouldAsk:    d.WouldAsk,
		Strict:      d.Strict, StrictReason: d.StrictReason,
		Private:     d.PrivateMatch,
		Ticket:      ticketed && d.Decision == policy.DecisionAllow,
		Parked:      parkID != "",
		ParkID:      parkID,
		ApprovalID:  approvalID,
		Scope:       scope,
		LatencyUs:   latencyMicros,
		ParentTrace: c.ParentTraceID,
		ParentSpan:  c.ParentSpanID,
		Depth:       c.Depth,
		Caller:      caller,
		Principal:   who.Principal,
	}
	// The call waits for the writer to chain, write and sync the row. Its error is the caller's:
	// a RecordFor caller refuses the decision on it, never taking one quietly.
	return a.enqueue(caller, rec, withdrawable)
}

// DecisionExecuted marks an outcome row: the gateway decided nothing here, it reports what the
// call it already allowed went on to do. A distinct value, not a second "allow", so one call is
// never read as two. A reader that does not recognise it must skip it, not fold it into the
// decision (core/security/audit.py reads it as an outcome; tests/security/test_audit_chain.py).
const DecisionExecuted = "executed"

// DecisionNotRun marks the other kind of outcome row: the call was allowed and this gateway did
// not perform it. Its own value, not `executed` with a note, because "this machine ran something"
// and "this machine was asked to and did not" are opposite facts. Additive, like
// DecisionExecuted: a reader that does not recognise it skips the row.
const DecisionNotRun = "not_run"

// Outcome is what an allowed call did when the broker ran it.
type Outcome struct {
	// ExitCode is a pointer, matching the ledger's `exit_code`: nil for an outcome that never ran
	// long enough to exit, not the zero a real `exit 0` carries.
	ExitCode *int
	TimedOut bool
	Dropped  int
	// Failed is why the dispatch itself did not happen (a refused ledger, or a fetch or search
	// that could not reach its target). Empty when the command ran, whatever its exit status.
	Failed string
	// Rule names who performed the act, or which way an allowed call was not performed: this
	// gateway is not always the one that acts (a forked shell, a connector read another process
	// signs), and a distinct id per case lets a reader count them.
	Rule string
	// Survivors are processes the command left behind: a command that leaves something running is
	// a fact about this machine.
	Survivors []int
	// DurationMs and BytesOut are a runner exec's own outcome; zero for every other kind.
	DurationMs int64
	BytesOut   int
	// NotRun marks a call that was allowed and not performed: the row carries DecisionNotRun.
	NotRun bool
	// Outcome classifies a web_search's own answer (broker.OutcomeOK, OutcomeAnomaly,
	// OutcomeRefused or OutcomeEmpty, decided in broker/search.go). Empty for every other tool.
	Outcome string
	// Results is how many results a search returned. Meaningful only alongside Outcome.
	Results int
}

// RecordOutcome writes the second row for one call: it ran, and this is how it went. It
// attributes the row to CallerInternal; RecordOutcomeFor takes an authenticated caller's.
func (a *Auditor) RecordOutcome(c policy.ToolCall, o Outcome, latencyMicros int64) error {
	return a.RecordOutcomeAs(CallerInternal, c, o, latencyMicros)
}

// RecordOutcomeAs is RecordOutcome, attributed to caller's own fair queue. See RecordAs for what
// caller must be derived from.
//
// There are two rows, not one: the decision row is written before the command is dispatched, so a
// crash mid-command still leaves the record that it was allowed, which is the log's whole trade.
func (a *Auditor) RecordOutcomeAs(caller string, c policy.ToolCall, o Outcome, latencyMicros int64) error {
	return a.RecordOutcomeFor(Attribution{CallerKey: caller}, c, o, latencyMicros)
}

// RecordOutcomeFor is RecordOutcomeAs for a caller whose principal is known.
//
// An outcome is a fact about something that already happened, so a backlogged row is written
// late, never withdrawn. RecordRefusableOutcomeFor is the one exception.
func (a *Auditor) RecordOutcomeFor(who Attribution, c policy.ToolCall, o Outcome, latencyMicros int64) error {
	return a.recordOutcomeFor(who, c, o, latencyMicros, false)
}

// RecordRefusableOutcomeFor is RecordOutcomeFor for a caller that treats an error as "this
// did not happen" and undoes its own state, so a row it was told failed must not appear later.
func (a *Auditor) RecordRefusableOutcomeFor(who Attribution, c policy.ToolCall, o Outcome, latencyMicros int64) error {
	return a.recordOutcomeFor(who, c, o, latencyMicros, true)
}

func (a *Auditor) recordOutcomeFor(who Attribution, c policy.ToolCall, o Outcome, latencyMicros int64, withdrawable bool) error {
	caller := who.CallerKey
	reason := "the command ran"
	switch {
	case o.Failed != "":
		reason = o.Failed
	case o.TimedOut:
		reason = "the command was killed when its time ran out"
	}
	rule := o.Rule
	if rule == "" {
		rule = policy.RuleBrokerDispatch
	}
	if len(o.Survivors) > 0 {
		reason = fmt.Sprintf("%s; it left %d process(es) running: %v",
			reason, len(o.Survivors), o.Survivors)
	}
	rec := auditRecord{
		TsMs:          time.Now().UnixMilli(),
		TraceID:       c.TraceID,
		SpanID:        c.SpanID,
		Ns:            c.Ns,
		Tool:          c.Tool,
		ToolUseID:     c.ToolUseID,
		SessionID:     c.SessionID,
		Decision:      outcomeDecision(o),
		Rule:          rule,
		Reason:        reason,
		Cwd:           c.Cwd,
		ExitCode:      o.ExitCode,
		TimedOut:      o.TimedOut,
		OutputDropped: o.Dropped,
		Outcome:       o.Outcome,
		Results:       o.Results,
		DurationMs:    o.DurationMs,
		BytesOut:      o.BytesOut,
		LatencyUs:     latencyMicros,
		Caller:        caller,
		Principal:     who.Principal,
	}
	return a.enqueue(caller, rec, withdrawable)
}

// isApprovedRule reports whether a decision was allowed because a human had already tapped. It is
// a function, not a comparison at the call site, so the row recording which tap paid for an act
// cannot miss a rule the engine can produce and this package cannot.
func isApprovedRule(rule string) bool {
	// RuleApprovedForTask is a spend too. An "Allow for this task" grant lets a later call
	// through with no tap of its own, but the call has its own arguments (a fetch's or a search's
	// query), and `subject()`'s Host and Path columns drop query strings by design.
	// `input_digest` is the only column left to carry them, so a row admitted this way writes one
	// as the first tap's row does.
	return rule == policy.RuleApproved || rule == policy.RuleApprovedForTask
}

// callContext is where a call would run, as the fingerprint needs it. One helper, so the row
// written at the pause and the comparison made at the spend cannot be built from different
// fields.
func callContext(c policy.ToolCall) digest.Context {
	return digest.Context{Ns: c.Ns, Cwd: c.Cwd}
}

func outcomeDecision(o Outcome) string {
	if o.NotRun {
		return DecisionNotRun
	}
	return DecisionExecuted
}

// OutcomeRuleIDs are the ids an outcome row can carry, read from `policy` because that package
// owns every rule id: an id spelled in two files comes to have two names.
func OutcomeRuleIDs() []string { return policy.OutcomeRuleIDs() }

// shownOf is the one-line reading of a call that is held for a person, or was tapped: the audit line's, except that a call with no
// arguments reads as the words that say so. Without them its row carries no digest, and an approval is re-presented with one (the
// gateway wants it present, though it never compares it), so a tool that takes none could not be approved.
func shownOf(c policy.ToolCall, d policy.Decision) string {
	if line := digest.Render(c.Tool, c.ToolInput); line != "" || len(c.ToolInput) > 0 {
		// Masked before the cut: a number the bound splits no longer matches its shape, and its first digits would be kept.
		if d.PrivateMatch != nil {
			line = policy.RedactPrivate(line, d.PrivateMatch)
		}
		return digest.Bound(line)
	}
	return digest.NoArguments
}
