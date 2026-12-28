package server

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// fetchPolicy allows web_fetch to the loopback address the allowlist admits by NAME but
// the dialer still refuses by ADDRESS
// (broker.TestALoopbackAddressIsRefusedEvenWhenTheHostIsAllowed). A loopback URL, never a
// real host: if the dispatch key or a verdict arm regresses, the test is refused at the dial
// instead of making a real outbound GET.
func fetchPolicy() *policy.Policy {
	return &policy.Policy{
		Version: 1, Allow: []string{"web_fetch"},
		EgressAllowlist: []string{"127.0.0.1"},
		Namespaces:      map[string]policy.NamespacePolicy{"work": {}},
	}
}

// dispatchKey is the production formula (execute.go's `dispatch`), spelled out here so a
// change to it has to be made by somebody who has read both.
func dispatchKey(call policy.ToolCall) string {
	return call.TraceID + ":" + call.SpanID + ":" + call.ToolUseID + ":" +
		digest.InputSHA256(call.Tool, call.ToolInput, digest.Context{Ns: call.Ns, Cwd: call.Cwd})
}

// THE LEDGER'S FOUR VERDICTS ARE FOUR DIFFERENT ANSWERS ON THE WIRE, and every one of them
// has to be told apart from the others and from an ordinary refusal. execute_test.go's own
// tests do not reach `dispatch` — its ledger key is built and interpreted only here — so this
// seeds the real execledger.Ledger through Begin and Finish, the same calls dispatch makes, and
// posts the exact call whose key those calls named.
func TestDispatchAnswersEachOfTheLedgersFourVerdicts(t *testing.T) {
	data, scratch := runScratch(t)
	srv, dir := executeServer(t, data, fetchPolicy(), true)

	fetch := func(span string) policy.ToolCall {
		return policy.ToolCall{
			Ns: "work", Tool: "web_fetch", SpanID: span, ToolUseID: span, Cwd: scratch,
			ToolInput: map[string]any{"url": "http://127.0.0.1:1/" + span},
		}
	}

	t.Run("already", func(t *testing.T) {
		call := fetch("s-already")
		key := dispatchKey(call)
		if _, _, err := srv.ledger.Begin(key); err != nil {
			t.Fatalf("seeding the ledger: %v", err)
		}
		if err := srv.ledger.Finish(key, 7, false, false); err != nil {
			t.Fatalf("finishing the seeded call: %v", err)
		}

		_, got := post(t, srv, "/execute", call)
		if got.Decision != policy.DecisionAllow {
			t.Fatalf("answered %s/%s, want the standing allow", got.Decision, got.Rule)
		}
		if got.Ran || got.NotRun != string(v1.AlreadyRan) {
			t.Errorf("ran=%v not_run=%q, want ran=false not_run=%q", got.Ran, got.NotRun,
				v1.AlreadyRan)
		}
		if got.ExitCode != 7 {
			t.Errorf("exit_code = %d, want the prior run's 7", got.ExitCode)
		}
		if !auditMentions(t, dir, policy.RuleBrokerAlreadyRan) {
			t.Errorf("the outcome row does not carry %s", policy.RuleBrokerAlreadyRan)
		}
	})

	t.Run("in-flight", func(t *testing.T) {
		call := fetch("s-inflight")
		key := dispatchKey(call)
		if _, _, err := srv.ledger.Begin(key); err != nil {
			t.Fatalf("seeding the ledger: %v", err)
		}
		// No Finish: the seeded row stays pending, which is what a call running right now
		// looks like on disk.

		_, got := post(t, srv, "/execute", call)
		if got.Decision != policy.DecisionAllow {
			t.Fatalf("answered %s/%s, want the standing allow", got.Decision, got.Rule)
		}
		if got.Ran || got.NotRun != string(v1.InFlight) {
			t.Errorf("ran=%v not_run=%q, want ran=false not_run=%q", got.Ran, got.NotRun,
				v1.InFlight)
		}
		if !auditMentions(t, dir, policy.RuleBrokerInFlight) {
			t.Errorf("the outcome row does not carry %s", policy.RuleBrokerInFlight)
		}
	})

	t.Run("unknown", func(t *testing.T) {
		call := fetch("s-unknown")
		key := dispatchKey(call)
		if _, _, err := srv.ledger.Begin(key); err != nil {
			t.Fatalf("seeding the ledger: %v", err)
		}
		if err := srv.ledger.Finish(key, 0, false, true); err != nil {
			t.Fatalf("failing the seeded call: %v", err)
		}

		_, got := post(t, srv, "/execute", call)
		if got.Decision != policy.DecisionAllow {
			t.Fatalf("answered %s/%s, want the standing allow", got.Decision, got.Rule)
		}
		if got.Ran || got.NotRun != string(v1.OutcomeUnknown) {
			t.Errorf("ran=%v not_run=%q, want ran=false not_run=%q", got.Ran, got.NotRun,
				v1.OutcomeUnknown)
		}
		if !auditMentions(t, dir, policy.RuleBrokerOutcomeUnknown) {
			t.Errorf("the outcome row does not carry %s", policy.RuleBrokerOutcomeUnknown)
		}
	})

	// PROCEED IS THE ONE VERDICT THIS SUBTEST DOES NOT SEED: an unseen key is dispatched, and
	// what happens next is the fetch itself. `127.0.0.1` is on the allowlist by name, so the
	// rules already said yes — the dialer refuses it by ADDRESS, which is a DISPATCH failure
	// and not a ledger one. The note has to say which: it names the loopback refusal, and it
	// must not read like the `Begin` error above ("not dispatched"), or a caller could not
	// tell a call the ledger stopped from a call that ran and failed to reach its host.
	t.Run("proceed", func(t *testing.T) {
		call := policy.ToolCall{
			Ns: "work", Tool: "web_fetch", SpanID: "s-proceed", ToolUseID: "s-proceed",
			Cwd: scratch, ToolInput: map[string]any{"url": "http://127.0.0.1:1/"},
		}

		_, got := post(t, srv, "/execute", call)
		if got.Decision != policy.DecisionAllow {
			t.Fatalf("answered %s/%s, want an allow reaching the fetch", got.Decision, got.Rule)
		}
		if !strings.Contains(got.Note, "loopback") {
			t.Errorf("note = %q, want it to name the loopback refusal", got.Note)
		}
		if strings.Contains(got.Note, "not dispatched") {
			t.Errorf("note = %q reads like the ledger's own Begin error, not a dispatch's",
				got.Note)
		}
	})
}

// A LEDGER THAT CANNOT WRITE IS A REFUSAL, NOT A RUN. `Begin` appends the pending row
// before anything is dispatched; if that append fails the call is answered `dispatch_failed`
// with "this command was not dispatched" — never run unrecognisably. The fault is injected
// the way production meets it: the ledger's directory goes away after `OpenLedger` opened it.
//
// THE BROKER'S RULE IS ON THE OUTCOME ROW, NOT THE WIRE. The answer's `rule` is the
// decision's (`allowed`), exactly as for the ledger's other three verdicts above: `not_run`
// is the wire's account of why an allow did not run, and `broker-dispatch-failed` is what
// the audit outcome row records.
func TestDispatchAnswersALedgerBeginError(t *testing.T) {
	data, scratch := runScratch(t)
	srv, dir := executeServer(t, data, fetchPolicy(), true)
	if err := os.RemoveAll(filepath.Join(data, "ledger")); err != nil {
		t.Fatalf("removing the ledger directory: %v", err)
	}

	call := policy.ToolCall{
		Ns: "work", Tool: "web_fetch", SpanID: "s-begin-error", ToolUseID: "s-begin-error",
		Cwd: scratch, ToolInput: map[string]any{"url": "http://127.0.0.1:1/"},
	}
	_, got := post(t, srv, "/execute", call)
	if got.Decision != policy.DecisionAllow {
		t.Fatalf("answered %s/%s, want an allow reaching dispatch", got.Decision, got.Rule)
	}
	if got.Ran || got.NotRun != string(v1.DispatchFailed) {
		t.Errorf("ran=%v not_run=%q, want ran=false not_run=%q",
			got.Ran, got.NotRun, v1.DispatchFailed)
	}
	if !auditMentions(t, dir, policy.RuleBrokerDispatchFailed) {
		t.Errorf("the outcome row does not carry %s", policy.RuleBrokerDispatchFailed)
	}
	if !strings.Contains(got.Note, "not dispatched") {
		t.Errorf("note = %q, want it to say the command was not dispatched", got.Note)
	}
	// The fetch was never attempted: past `Begin`, the dialer would have refused the
	// loopback address and said so (the "proceed" subtest above).
	if strings.Contains(got.Note, "loopback") {
		t.Errorf("note = %q names the dialer's refusal, so the fetch ran past a failed Begin",
			got.Note)
	}
}
