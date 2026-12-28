package policy

import (
	"fmt"
	"path/filepath"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/effects"
)

// Doctrine rule 8: once a trace has read untrusted content, a send or a write in the SAME
// trace is shown to a person even where every other rule would let it flow. Not a shell: the
// hands run nothing unticketed and touch nothing but their own tmpfs, so a shell call after a
// read is unaffected — see TestAShellAfterATaintedReadIsStillAllowed.

// freshTaintScope resets every piece of state this file's tests touch, the same pattern
// freshScope (runscope_test.go) already follows for taps and run grants.
func freshTaintScope(t *testing.T) string {
	t.Helper()
	dir := freshScope(t)
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	return dir
}

// taintPolicy is the shared rails every case below is measured against: wide enough to admit
// each tainting tool, narrow enough that nothing here is irreversible — this test is about
// what taints a trace and what a tainted trace asks about, not about the irreversible rail,
// which rules_impl_test.go and friends already cover.
func taintPolicy() *Policy {
	return &Policy{
		Version: 1,
		Allow: []string{"web_fetch", "WebFetch", SearchToolName,
			"mcp__time__get_current_time", "recall_output", "load_skill", "bash", "Bash",
			"memory_read", "memory_search", "Write"},
		EgressAllowlist: []string{"pypi.org", "html.duckduckgo.com"},
		ToolHosts:       map[string]string{SearchToolName: "html.duckduckgo.com"},
		Skills:          []string{"timezones"},
		Declared: effects.Declarations{
			"mcp__time__get_current_time": {Effect: v1.NoEffect()},
		},
		Namespaces: map[string]NamespacePolicy{"work": {}},
	}
}

// scratchWrite is doctrine rule 8's cheapest write: a scratch path, which is granted to every
// run and is never a brain write (grants.go's brainsOnly does not include it) — so, untainted,
// it is a plain allow, exactly like TestV4_ScratchWritesFlowAndBrainWritesAsk's own case.
func scratchWrite(dir, trace, span string) ToolCall {
	return ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "Write",
		ToolInput: map[string]any{"file_path": filepath.Join(dir, "scratch", "x.txt")}}
}

// TestATaintedTurnAsksBeforeASendOrWrite is the coverage test TestEveryRuleTheEngine
// CanProduceIsExercisedSomewhere names for "tainted-turn-asks": every tool the issue lists as
// a read, driven through the real Authorize + RecordRead path, each checked against the same
// scratch write — which a trace that read nothing answers `allow` (the twin TestAWriteInAn
// UntaintedTraceIsPlainlyAllowed below pins on its own) and a trace that read one of these
// answers `need_approval`/`tainted-turn-asks`, naming what it read.
func TestATaintedTurnAsksBeforeASendOrWrite(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()

	cases := []struct {
		name  string
		call  ToolCall
		taint bool
		want  string // substring the card must name; empty when taint is false
	}{
		{"web_fetch", ToolCall{Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}, true, "pypi.org"},
		{"WebFetch (the cloud harness's own spelling)", ToolCall{Tool: "WebFetch",
			ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}, true, "pypi.org"},
		{"an mcp tool", ToolCall{Tool: "mcp__time__get_current_time",
			ToolInput: map[string]any{}}, true, "mcp__time__get_current_time"},
		{"recall_output", ToolCall{Tool: "recall_output",
			ToolInput: map[string]any{"ref": "call-1"}}, true, "recall_output"},
		{"load_skill, not in the system list", ToolCall{Tool: "load_skill",
			ToolInput: map[string]any{"name": "scraper"}}, true, "scraper"},
		{"load_skill, IN the system list", ToolCall{Tool: "load_skill",
			ToolInput: map[string]any{"name": "timezones"}}, false, ""},
		{"bash", ToolCall{Tool: "bash",
			ToolInput: map[string]any{"command": "ls"}}, true, "bash"},
		{"Bash", ToolCall{Tool: "Bash",
			ToolInput: map[string]any{"command": "ls"}}, true, "Bash"},
		{"memory_read under sources/", ToolCall{Tool: "memory_read",
			ToolInput: map[string]any{"path": "sources/mail/1.md"}}, true, "sources/mail/1.md"},
		{"memory_read of an own note (notes/)", ToolCall{Tool: "memory_read",
			ToolInput: map[string]any{"path": "notes/1.md"}}, true, "notes/1.md"},
		{"memory_read of MEMORY.md", ToolCall{Tool: "memory_read",
			ToolInput: map[string]any{"path": "MEMORY.md"}}, true, "MEMORY.md"},
		{"memory_read of a note in a person's folder", ToolCall{Tool: "memory_read",
			ToolInput: map[string]any{"path": "people/ada/2026-10-01.md"}}, true,
			"people/ada/2026-10-01.md"},
		{"memory_read via a dot-segment detour INTO sources/", ToolCall{Tool: "memory_read",
			ToolInput: map[string]any{"path": "notes/../sources/mail/1.md"}}, true,
			"sources/mail/1.md"},
		{"memory_search (no path to gate on; it taints unconditionally)", ToolCall{
			Tool: "memory_search", ToolInput: map[string]any{"query": "x"}}, true, "memory_search"},
	}

	for i, tc := range cases {
		trace := fmt.Sprintf("t-%d", i)
		read := tc.call
		read.TraceID, read.SpanID, read.Ns = trace, "1", "work"
		got := p.Authorize(read)
		if got.Decision != DecisionAllow {
			t.Fatalf("%s: the read itself answered %s/%s, want allow", tc.name,
				got.Decision, got.Rule)
		}
		p.RecordRead(read, got)

		asked := p.Authorize(scratchWrite(dir, trace, "2"))
		if tc.taint {
			if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
				t.Errorf("%s: the write after it answered %s/%s, want need_approval/%s",
					tc.name, asked.Decision, asked.Rule, RuleTaintedTurnAsks)
				continue
			}
			if !strings.Contains(asked.Reason, tc.want) {
				t.Errorf("%s: the card does not name %q: %q", tc.name, tc.want, asked.Reason)
			}
		} else if asked.Decision != DecisionAllow {
			t.Errorf("%s: the write after it answered %s/%s, want allow — this call must "+
				"not taint its trace", tc.name, asked.Decision, asked.Rule)
		}
	}
}

// TestAShellAfterATaintedReadIsStillAllowed: doctrine rule 8 gates a send or a write, never a
// shell — the hands run nothing unticketed and touch nothing but their own tmpfs, so a card
// here would protect nothing. A shell STAYS a taint source (the table above already shows a
// write after bash asking); what it must never become is a taint TARGET.
func TestAShellAfterATaintedReadIsStillAllowed(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	read := ToolCall{TraceID: "t-shell-target", SpanID: "1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	ran := p.Authorize(ToolCall{TraceID: "t-shell-target", SpanID: "2", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "cat notes.txt"}})
	if ran.Decision != DecisionAllow {
		t.Errorf("a shell call in a tainted trace answered %s/%s, want allow — taint gates a "+
			"send or a write, never a shell", ran.Decision, ran.Rule)
	}
}

// TestAnAllowedSearchTaintsTheTraceToo is `web_search`'s own case, apart from the table above: a search passes (ruleEgress,
// egress_asks.go) before rule 8 sees it, and the gateway records a read it allowed, so the write after it asks.
func TestAnAllowedSearchTaintsTheTraceToo(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	search := ToolCall{TraceID: "t-search", SpanID: "1", Ns: "work", Tool: SearchToolName,
		Cwd: dir, ToolInput: map[string]any{"query": "fernhollow weather"}}

	got := p.Authorize(search)
	if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Fatalf("the search answered %s/%s, want allow/allowed", got.Decision, got.Rule)
	}
	p.RecordRead(search, got)

	asked := p.Authorize(scratchWrite(dir, "t-search", "2"))
	if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("the write after an approved search answered %s/%s, want need_approval/%s",
			asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	if !strings.Contains(asked.Reason, "fernhollow weather") {
		t.Errorf("the card does not name the query: %q", asked.Reason)
	}
}

// TestAWriteInAnUntaintedTraceIsPlainlyAllowed is the fixture that must not supply its own
// answer: the exact same write the table above shows asking, with no read in its trace at
// all, is the ordinary allow it always was.
func TestAWriteInAnUntaintedTraceIsPlainlyAllowed(t *testing.T) {
	dir := freshTaintScope(t)
	got := taintPolicy().Authorize(scratchWrite(dir, "t-clean", "1"))
	if got.Decision != DecisionAllow {
		t.Fatalf("an untainted scratch write answered %s/%s, want allow", got.Decision, got.Rule)
	}
}

// TestATaintedChildTaintsItsParentToo is doctrine rule 8's lineage rule: the parent reads the
// child's result, so a background task's read taints the conversation's own trace as well —
// and nothing else's.
func TestATaintedChildTaintsItsParentToo(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	childRead := ToolCall{TraceID: "t-child", SpanID: "1", Ns: "work", Tool: "bash",
		ParentTraceID: "t-parent", ParentSpanID: "spawn-1", Depth: 1,
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(childRead)
	if got.Decision != DecisionAllow {
		t.Fatalf("the task's read answered %s/%s, want allow", got.Decision, got.Rule)
	}
	p.RecordRead(childRead, got)

	parentAsked := p.Authorize(scratchWrite(dir, "t-parent", "1"))
	if parentAsked.Decision != DecisionNeedApproval || parentAsked.Rule != RuleTaintedTurnAsks {
		t.Errorf("the parent's write after its task's read answered %s/%s, want need_approval/%s",
			parentAsked.Decision, parentAsked.Rule, RuleTaintedTurnAsks)
	}
	childAsked := p.Authorize(scratchWrite(dir, "t-child", "2"))
	if childAsked.Decision != DecisionNeedApproval || childAsked.Rule != RuleTaintedTurnAsks {
		t.Errorf("the task's own write after its read answered %s/%s, want need_approval/%s",
			childAsked.Decision, childAsked.Rule, RuleTaintedTurnAsks)
	}
	// A THIRD, UNRELATED TRACE IS NOT SWEPT IN. Lineage names one parent, not every run.
	other := p.Authorize(scratchWrite(dir, "t-unrelated", "1"))
	if other.Decision != DecisionAllow {
		t.Errorf("an unrelated trace answered %s/%s, want allow", other.Decision, other.Rule)
	}
}

// TestTaintExpiresWithTaintTTL: a read this old is not "this turn" any more, the same wall
// clock a run grant is bound to (rungrants.go).
func TestTaintExpiresWithTaintTTL(t *testing.T) {
	dir := freshTaintScope(t)
	start := time.Now()
	withClock(t, func() time.Time { return start })
	p := taintPolicy()
	read := ToolCall{TraceID: "t-expiry", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	if asked := p.Authorize(scratchWrite(dir, "t-expiry", "2")); asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("right after the read: %s/%s, want %s", asked.Decision, asked.Rule,
			RuleTaintedTurnAsks)
	}
	withClock(t, func() time.Time { return start.Add(TaintTTL() + time.Minute) })
	if asked := p.Authorize(scratchWrite(dir, "t-expiry", "3")); asked.Decision != DecisionAllow {
		t.Errorf("past the TTL: %s/%s, want allow — the read is too old to still be \"this turn\"",
			asked.Decision, asked.Rule)
	}
}

// TestAnExpiredTraceIsSweptByAnUnrelatedInsert pins a trace nobody ever queries again, which
// used to sit in the `taint` map until the process restarted,
// because the only prune `taintedSources`/`firstTaintAt` ever ran was of the SAME trace being
// read. `recordTaint` now sweeps on insert (taint.go's `sweepLocked`), bounded to
// `taintSweepBatch` traces per call, so an expired trace is gone after the very next insert
// into an unrelated one — this reads the package's own `taint` map directly, the same way
// `ForgetTaint` does, since whether the entry is gone is a question about the store, not about
// what any one trace's own query would report.
func TestAnExpiredTraceIsSweptByAnUnrelatedInsert(t *testing.T) {
	freshTaintScope(t)
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })
	recordTaint("t-stale", "bash", "", "")
	if _, ok := taint["t-stale"]; !ok {
		t.Fatalf("the taint entry was not recorded at all")
	}

	withClock(t, func() time.Time { return t0.Add(TaintTTL() + time.Minute) })
	recordTaint("t-unrelated", "bash", "", "")

	if _, ok := taint["t-stale"]; ok {
		t.Error("an expired trace is still in the taint map after an unrelated insert; " +
			"recordTaint's own sweep should have dropped it rather than leaving it to live " +
			"until a restart")
	}
}

// TestAReleasedTraceIsUntainted: /grants/release's own mechanism (ReleaseTaint), wired beside
// ReleaseRunGrants in the server's handler — this pins the policy-package half of it directly.
func TestAReleasedTraceIsUntainted(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	read := ToolCall{TraceID: "t-release", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)
	if asked := p.Authorize(scratchWrite(dir, "t-release", "2")); asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("before the release: %s/%s, want %s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}

	if released := ReleaseTaint([]string{"t-release"}); released != 1 {
		t.Fatalf("releasing the trace forgot %d entries, want 1", released)
	}
	if asked := p.Authorize(scratchWrite(dir, "t-release", "3")); asked.Decision != DecisionAllow {
		t.Errorf("after the release: %s/%s, want allow", asked.Decision, asked.Rule)
	}
}

// TestARunApprovalOfATaintedWriteDoesNotLiftTaintForADifferentWrite: "Allow for this task"
// admits a REPEAT of the exact call it was shown, never a licence for the next, different one
// — the same one-tap-one-action argument ruleHold's own run grants already rest on, reused
// rather than re-invented (ruleTaintedTurnAsks calls the same acceptTap/alreadyGrantedForRun).
func TestARunApprovalOfATaintedWriteDoesNotLiftTaintForADifferentWrite(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()

	// EVERY STEP ON ITS OWN TICK: the tap below must land strictly AFTER the read's own
	// taint timestamp, and real wall-clock calls this close together can land in the same
	// millisecond — exactly the tie `alreadyGrantedForRun`'s `<=` now (correctly) fails
	// closed, which would make this test about a different question than the one it means
	// to ask without a pinned clock.
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })
	read := ToolCall{TraceID: "t-run", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	withClock(t, func() time.Time { return t0.Add(time.Minute) })
	first := scratchWrite(dir, "t-run", "2")
	tapped := signed(first, "9", ScopeRun)
	if got := p.Authorize(tapped); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the tapped write answered %s/%s", got.Decision, got.Rule)
	}

	withClock(t, func() time.Time { return t0.Add(2 * time.Minute) })
	repeat := first
	repeat.SpanID = "3"
	if got := p.Authorize(repeat); got.Decision != DecisionAllow || got.Rule != RuleApprovedForTask {
		t.Errorf("the SAME write again in the same run answered %s/%s, want allow/%s",
			got.Decision, got.Rule, RuleApprovedForTask)
	}

	different := ToolCall{TraceID: "t-run", SpanID: "4", Ns: "work", Tool: "Write",
		ToolInput: map[string]any{"file_path": filepath.Join(dir, "scratch", "other.txt")}}
	if got := p.Authorize(different); got.Decision != DecisionNeedApproval || got.Rule != RuleTaintedTurnAsks {
		t.Errorf("a DIFFERENT write in the same tainted run answered %s/%s, want "+
			"need_approval/%s — a run-scoped tap must not lift taint for it",
			got.Decision, got.Rule, RuleTaintedTurnAsks)
	}
}

// outsideBrainWrite is a Write whose path resolves outside every root this run was granted —
// never the brain, never scratch — so `PauseIrreversible` routes it to `outsideWriteHolds`'s
// own four-conditions hold (chain.go, ahead of `ruleHold` and `ruleTaintedTurnAsks` both) on an
// approval tagged "run", exactly the shape the real bypass below is driven against.
func outsideBrainWrite(outside, trace, span string) ToolCall {
	return ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "Write",
		ToolInput: map[string]any{"file_path": filepath.Join(outside, "report.md")}}
}

func outsideWritePolicy() *Policy {
	return &Policy{Version: 1, Allow: []string{"Write", "bash"}, PauseIrreversible: true,
		Namespaces: map[string]NamespacePolicy{"work": {}}}
}

// TestARunGrantMintedBeforeTheTaintDoesNotCoverARepeatWrite is driven as the real bypass
// rather than as a unit of `alreadyGrantedForRun`: approve an exact write "for this task",
// read untrusted content in the SAME run, then present the identical write again. Before this
// fix, `ruleHold`/`outsideWriteHolds` answered `approved-for-task` from the grant the first
// tap wrote — several rules ahead of `ruleTaintedTurnAsks` in the chain — so the repeat flowed
// with no card naming what the trace had read since.
func TestARunGrantMintedBeforeTheTaintDoesNotCoverARepeatWrite(t *testing.T) {
	freshTaintScope(t)
	outside := t.TempDir()
	p := outsideWritePolicy()

	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })
	tapped := signed(outsideBrainWrite(outside, "t-before", "1"), "200", ScopeRun)
	if got := p.Authorize(tapped); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the tapped write outside every root answered %s/%s", got.Decision, got.Rule)
	}

	withClock(t, func() time.Time { return t0.Add(time.Minute) })
	read := ToolCall{TraceID: "t-before", SpanID: "2", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	withClock(t, func() time.Time { return t0.Add(2 * time.Minute) })
	repeat := p.Authorize(outsideBrainWrite(outside, "t-before", "3"))
	if repeat.Decision != DecisionNeedApproval {
		t.Fatalf("a run grant minted BEFORE the trace's first taint still covered a repeat "+
			"write: %s/%s — doctrine rule 8 was bypassed", repeat.Decision, repeat.Rule)
	}
}

// TestARunGrantMintedAfterTheTaintCoversARepeatWrite is the other order Copilot finding 550.1
// names: the trace reads untrusted content FIRST, the write asks and names it, and the owner
// taps "Allow for this task" having SEEN that card. That grant still covers a repeat — "allow
// for this task" is a licence for the repeat of the exact action the owner was shown, not a
// reason to ask about it forever once it has been shown once.
func TestARunGrantMintedAfterTheTaintCoversARepeatWrite(t *testing.T) {
	freshTaintScope(t)
	outside := t.TempDir()
	p := outsideWritePolicy()

	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })
	read := ToolCall{TraceID: "t-after", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	asked := p.Authorize(outsideBrainWrite(outside, "t-after", "2"))
	if asked.Decision != DecisionNeedApproval {
		t.Fatalf("the write after the read, before any tap, answered %s/%s, want need_approval",
			asked.Decision, asked.Rule)
	}

	withClock(t, func() time.Time { return t0.Add(time.Minute) })
	tapped := signed(outsideBrainWrite(outside, "t-after", "2"), "201", ScopeRun)
	if got := p.Authorize(tapped); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the write tapped after the card answered %s/%s", got.Decision, got.Rule)
	}

	withClock(t, func() time.Time { return t0.Add(2 * time.Minute) })
	repeat := p.Authorize(outsideBrainWrite(outside, "t-after", "3"))
	if repeat.Decision != DecisionAllow || repeat.Rule != RuleApprovedForTask {
		t.Errorf("a run grant minted AFTER the taint did not cover a repeat write: %s/%s — "+
			"the owner saw the card and approved anyway", repeat.Decision, repeat.Rule)
	}
}

// TestASameMillisecondTapAndTaintFailClosed pins the clock to ONE instant for the tap, the
// read and the repeat: a grant and a taint entry timestamped identically have no provable
// order — the clock that would settle it is coarser than the question — and
// `alreadyGrantedForRun` must read the tie as the grant not yet having seen that taint (`<=`,
// not `<`, in its own comparison). Fail OPEN on a tie would be the same bypass the two tests
// above already close, just reached through a clock too coarse to show which happened first.
func TestASameMillisecondTapAndTaintFailClosed(t *testing.T) {
	freshTaintScope(t)
	outside := t.TempDir()
	p := outsideWritePolicy()

	now := time.Now()
	withClock(t, func() time.Time { return now })

	tapped := signed(outsideBrainWrite(outside, "t-tie", "1"), "300", ScopeRun)
	if got := p.Authorize(tapped); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the tapped write answered %s/%s", got.Decision, got.Rule)
	}

	read := ToolCall{TraceID: "t-tie", SpanID: "2", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	repeat := p.Authorize(outsideBrainWrite(outside, "t-tie", "3"))
	if repeat.Decision != DecisionNeedApproval {
		t.Fatalf("a grant and a taint entry minted at the SAME instant still covered a repeat "+
			"write: %s/%s — a tie has no provable order and must fail closed",
			repeat.Decision, repeat.Rule)
	}
}

// TestAnAllowedSendAfterATaintedReadAsksToo is the send arm's own case: every tainted TARGET
// in the table above is a scratch write. A declared connector
// send to a model-provider host (rules_impl.go's `ruleEgress`, the one direction a `Sends`
// effect flows with no card at all) must ask once its trace is tainted too, and the card must
// name it a SEND rather than a write.
func TestAnAllowedSendAfterATaintedReadAsksToo(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	p.Allow = append(p.Allow, "mcp__mailer__send")
	p.EgressAllowlist = append(p.EgressAllowlist, "api.anthropic.com")
	p.ModelProviderHosts = []string{"api.anthropic.com"}
	p.Declared["mcp__mailer__send"] = effects.Declaration{Effect: v1.Effect{
		Kind: v1.KindNet, Certainty: v1.Exact, URL: "https://api.anthropic.com/v1/send",
		Method: "POST", Sends: true, SendField: "arguments this gateway cannot read",
	}}
	send := ToolCall{TraceID: "t-send", SpanID: "2", Ns: "work", Tool: "mcp__mailer__send",
		ToolInput: map[string]any{}}

	// UNTAINTED, IT FLOWS WITH NO CARD: the fixture every other case in this file checks is a
	// write; this is the send half of `taintableEffect`.
	if got := p.Authorize(send); got.Decision != DecisionAllow {
		t.Fatalf("an untainted send to an allowed provider host answered %s/%s, want allow",
			got.Decision, got.Rule)
	}

	read := ToolCall{TraceID: "t-send", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	asked := p.Authorize(send)
	if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("the send after a tainted read answered %s/%s, want need_approval/%s",
			asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	if !strings.Contains(asked.Reason, "send") {
		t.Errorf("the card does not name this as a send: %q", asked.Reason)
	}
}

// TestPostureCannotLoosenTaintedTurnAsks: the "what asks first" lever only narrows (ask.go);
// ruleTaintedTurnAsks reads none of it, so no posture — permissive or restrictive — turns a
// tainted write back into a plain allow.
func TestPostureCannotLoosenTaintedTurnAsks(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	p.Ask = map[string]string{AskWrite: PostureAsk, AskSend: PostureAsk, AskShell: PostureAsk}
	read := ToolCall{TraceID: "t-posture", SpanID: "1", Ns: "work", Tool: "bash",
		ToolInput: map[string]any{"command": "ls"}}
	got := p.Authorize(read)
	p.RecordRead(read, got)

	if asked := p.Authorize(scratchWrite(dir, "t-posture", "2")); asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("with every lever at its own default: %s/%s, want %s",
			asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
}
