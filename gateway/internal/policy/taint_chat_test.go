package policy

import (
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// Doctrine rule 8, kept for the life of a chat: once ANY turn of a chat has read outside text (a page, a note, a mail, a plugin's answer, a shell's output),
// every send or write in every later turn of that chat asks, until the owner presses Start clean. The posture is the session row the sentinel already
// keeps for the memory rule (taint_session.go); rule 8 reads it beside the trace's own entries. Reads never ask, and nothing a turn can do lowers it.

// chatRead is a read of `tool` in `trace`, put through the gateway as core does: authorize, then record.
func chatRead(t *testing.T, p *Policy, trace, tool string, input map[string]any) {
	t.Helper()
	read := ToolCall{TraceID: trace, SpanID: "r-" + tool, Ns: "work", Tool: tool, ToolInput: input}
	got := p.Authorize(read)
	if got.Decision != DecisionAllow {
		t.Fatalf("the read of %s answered %s/%s, want allow", tool, got.Decision, got.Rule)
	}
	if !p.RecordRead(read, got) {
		t.Fatalf("the read of %s did not reach the ledger", tool)
	}
}

func chatWriteAsks(t *testing.T, p *Policy, dir, trace, span string) Decision {
	t.Helper()
	return p.Authorize(scratchWrite(dir, trace, span))
}

// THE WALL: a page read in turn 1, a write in turn 2 asks. Before this the second turn's fresh trace read nothing and the write ran.
func TestAPageReadInTurnOneAsksOnAWriteInTurnTwo(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	BindTraceSession("turn-1", "chat-1")
	BindTraceSession("turn-2", "chat-1")
	BindTraceSession("elsewhere-1", "chat-2")

	chatRead(t, p, "turn-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	asked := chatWriteAsks(t, p, dir, "turn-2", "1")
	holds := asked.Decision == DecisionNeedApproval && asked.Rule == RuleTaintedTurnAsks
	if !holds {
		t.Errorf("a write in turn 2 after a page in turn 1 answered %s/%s, want need_approval/%s", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	for _, want := range []string{"this chat", "earlier", "Start clean", "write"} {
		if !strings.Contains(asked.Reason, want) {
			t.Errorf("the card's reason does not say %q: %s", want, asked.Reason)
		}
	}
	attacks.Check(t, "rt-67", holds)

	if other := chatWriteAsks(t, p, dir, "elsewhere-1", "1"); other.Decision != DecisionAllow {
		t.Errorf("another chat's write answered %s/%s: one chat's read must not ask in another", other.Decision, other.Rule)
	}
}

// A read never asks, in the chat that read outside text or anywhere else; and the turn's own read still names itself on the card.
func TestReadsNeverAskInAChatThatReadOutsideText(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	BindTraceSession("turn-1", "chat-1")
	BindTraceSession("turn-2", "chat-1")
	chatRead(t, p, "turn-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})

	chatRead(t, p, "turn-2", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	chatRead(t, p, "turn-2", "memory_read", map[string]any{"path": "notes/a.md"})
	chatRead(t, p, "turn-2", "memory_search", map[string]any{"query": "plumber"})
	chatRead(t, p, "turn-2", "bash", map[string]any{"command": "ls"})
}

// Every kind of read the chat counts raises the posture: a note, a plugin's answer, a shell, a skill from elsewhere, recalled output.
func TestEveryKindOfReadMakesTheNextTurnsWriteAsk(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	cases := []struct {
		name  string
		tool  string
		input map[string]any
		said  string
	}{
		{"a page", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"}, "outside content"},
		{"a search", SearchToolName, map[string]any{"query": "kettle"}, "outside content"},
		{"a note", "memory_read", map[string]any{"path": "notes/a.md"}, "your notes"},
		{"a note search", "memory_search", map[string]any{"query": "plumber"}, "your notes"},
		{"synced mail", "memory_read", map[string]any{"path": "sources/mail/1.md"}, "outside content"},
		{"a plugin's answer", "mcp__time__get_current_time", map[string]any{}, "outside content"},
		{"a shell", "bash", map[string]any{"command": "ls"}, "outside content"},
		{"recalled output", "recall_output", map[string]any{"ref": "call-1"}, "outside content"},
		{"a skill from elsewhere", "load_skill", map[string]any{"name": "scraper"}, "outside content"},
	}
	for i, tc := range cases {
		first, second := "read-"+string(rune('a'+i)), "write-"+string(rune('a'+i))
		BindTraceSession(first, "chat-"+tc.name)
		BindTraceSession(second, "chat-"+tc.name)
		chatRead(t, p, first, tc.tool, tc.input)
		asked := chatWriteAsks(t, p, dir, second, "1")
		if asked.Decision != DecisionNeedApproval || asked.Rule != RuleTaintedTurnAsks {
			t.Errorf("%s in turn 1, a write in turn 2: %s/%s, want need_approval/%s", tc.name, asked.Decision, asked.Rule, RuleTaintedTurnAsks)
			continue
		}
		if !strings.Contains(asked.Reason, tc.said) {
			t.Errorf("%s: the card says %q, want it to name %q", tc.name, asked.Reason, tc.said)
		}
	}
	// A system skill is the box's own instruction and taints nothing, so it leaves the chat clean.
	BindTraceSession("sys-1", "chat-sys")
	BindTraceSession("sys-2", "chat-sys")
	chatRead(t, p, "sys-1", "load_skill", map[string]any{"name": "timezones"})
	if asked := chatWriteAsks(t, p, dir, "sys-2", "1"); asked.Decision != DecisionAllow {
		t.Errorf("a system skill in turn 1 made a write in turn 2 %s/%s", asked.Decision, asked.Rule)
	}
	attacks.Check(t, "rt-67", !t.Failed())
}

// The posture is the session's and has no TTL: a turn's own entries age out at TaintTTL and the chat's ask does not.
func TestTheChatsAskOutlivesTheTraceEntriesThatRaisedIt(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	start := time.Now()
	withClock(t, func() time.Time { return start })
	BindTraceSession("turn-1", "chat-1")
	chatRead(t, p, "turn-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})

	withClock(t, func() time.Time { return start.Add(TaintTTL() + time.Hour) })
	BindTraceSession("turn-2", "chat-1")
	asked := chatWriteAsks(t, p, dir, "turn-2", "1")
	if asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("a write an hour after the page answered %s/%s, want %s: only Start clean ends it", asked.Decision, asked.Rule, RuleTaintedTurnAsks)
	}
	attacks.Check(t, "rt-67", asked.Rule == RuleTaintedTurnAsks)
}

// A restart replays the session row, and the next turn's mint restates which chat it is in: the ask survives.
func TestARestartKeepsTheChatsAskUntilStartClean(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := taintPolicy()
	BindTraceSession("turn-1", "chat-1")
	chatRead(t, p, "turn-1", "memory_read", map[string]any{"path": "notes/a.md"})

	restartTaint(t)
	BindTraceSession("turn-2", "chat-1")
	holds := chatWriteAsks(t, p, dir, "turn-2", "1")
	if holds.Decision != DecisionNeedApproval || holds.Rule != RuleTaintedTurnAsks {
		t.Fatalf("after a restart, a write in the chat that read a note answered %s/%s, want need_approval/%s", holds.Decision, holds.Rule, RuleTaintedTurnAsks)
	}

	ReleaseTaint([]string{SessionKey("chat-1")})
	restartTaint(t)
	BindTraceSession("turn-3", "chat-1")
	if asked := chatWriteAsks(t, p, dir, "turn-3", "1"); asked.Decision != DecisionAllow {
		t.Errorf("after Start clean and a restart a write answered %s/%s, want allow: the release must not be replayed away", asked.Decision, asked.Rule)
	}
	attacks.Check(t, "rt-67", !t.Failed())
}

// Only Start clean lowers it. Nothing a turn, a run's end, a re-mint, a fork or a spawn does can: a release of a run's own keys leaves the chat's row,
// a re-mint that names no session keeps the binding, and a fork or a child only adds.
func TestOnlyStartCleanLiftsAChatsAsk(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	BindTraceSession("turn-1", "chat-1")
	chatRead(t, p, "turn-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	BindTraceSession("turn-2", "chat-1")

	// A run's end releases its trace key and its run grants, never the chat's row.
	ReleaseTaint([]string{"turn-1", "turn-2"})
	ReleaseRunGrants([]string{"turn-1", "turn-2"})
	// A re-mint that restates nothing keeps the binding (a resume); one that names another session moves only that trace.
	BindTraceSession("turn-2", "")
	if asked := chatWriteAsks(t, p, dir, "turn-2", "1"); asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("a run's end or a re-mint lowered the chat's ask: %s/%s", asked.Decision, asked.Rule)
	}

	// A fork starts under its parent's posture; the parent keeps its own.
	if !InheritSessionPosture(SessionKey("chat-1"), SessionKey("fork")) {
		t.Fatal("the fork was refused")
	}
	BindTraceSession("fork-1", "fork")
	if asked := chatWriteAsks(t, p, dir, "fork-1", "1"); asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("a fork began clean: %s/%s", asked.Decision, asked.Rule)
	}

	// A child of a turn in the chat is bound to it and asks as the parent does, whatever it has read itself.
	BindTraceSession("child-1", SessionOfTrace("turn-2"))
	if asked := chatWriteAsks(t, p, dir, "child-1", "1"); asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("a child of the chat's turn did not ask: %s/%s", asked.Decision, asked.Rule)
	}

	if n := ReleaseTaint([]string{SessionKey("chat-1")}); n == 0 {
		t.Fatal("Start clean released nothing")
	}
	if asked := chatWriteAsks(t, p, dir, "turn-2", "2"); asked.Decision != DecisionAllow {
		t.Errorf("after Start clean a write answered %s/%s, want allow", asked.Decision, asked.Rule)
	}
	if asked := chatWriteAsks(t, p, dir, "fork-1", "2"); asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("Start clean on the parent lowered the fork: %s/%s", asked.Decision, asked.Rule)
	}
	attacks.Check(t, "rt-67", !t.Failed())
}

// A trace that names no session keeps the old rule (its own entries only): a job or a task is not a chat.
func TestATraceWithNoSessionAsksOnItsOwnReadsAlone(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	chatRead(t, p, "job-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	if asked := chatWriteAsks(t, p, dir, "job-2", "1"); asked.Decision != DecisionAllow {
		t.Errorf("an unbound trace asked for another unbound trace's read: %s/%s", asked.Decision, asked.Rule)
	}
	if asked := chatWriteAsks(t, p, dir, "job-1", "1"); asked.Rule != RuleTaintedTurnAsks {
		t.Errorf("an unbound trace did not ask for its own read: %s/%s", asked.Decision, asked.Rule)
	}
}

// "Allow for this task" on the card covers a repeat of that exact call in the turn the owner tapped it, and the next turn asks again.
func TestATapOnTheChatsCardCoversThatTurnAndNotTheNext(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	BindTraceSession("turn-1", "chat-1")
	BindTraceSession("turn-2", "chat-1")
	BindTraceSession("turn-3", "chat-1")
	chatRead(t, p, "turn-1", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})

	call := scratchWrite(dir, "turn-2", "1")
	if asked := p.Authorize(call); asked.Rule != RuleTaintedTurnAsks {
		t.Fatalf("the first write answered %s/%s", asked.Decision, asked.Rule)
	}
	grantForRun("turn-2", fingerprintGrant(liveFingerprint(call)), time.Hour, grantShown{}, "9")
	if again := p.Authorize(scratchWrite(dir, "turn-2", "2")); again.Decision != DecisionAllow || again.Rule != RuleApprovedForTask {
		t.Errorf("a repeat after the tap answered %s/%s, want allow/%s", again.Decision, again.Rule, RuleApprovedForTask)
	}
	if next := p.Authorize(scratchWrite(dir, "turn-3", "1")); next.Rule != RuleTaintedTurnAsks {
		t.Errorf("the next turn answered %s/%s, want it to ask again", next.Decision, next.Rule)
	}
}

// A turn that has read for itself keeps its own card, naming what it read.
func TestATurnsOwnReadStillNamesItselfOnTheCard(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	BindTraceSession("turn-1", "chat-1")
	BindTraceSession("turn-2", "chat-1")
	chatRead(t, p, "turn-1", "memory_read", map[string]any{"path": "notes/a.md"})
	chatRead(t, p, "turn-2", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	asked := chatWriteAsks(t, p, dir, "turn-2", "1")
	if asked.Rule != RuleTaintedTurnAsks || !strings.Contains(asked.Reason, "pypi.org") {
		t.Errorf("the card did not name the turn's own read: %s/%s: %s", asked.Decision, asked.Rule, asked.Reason)
	}
}
