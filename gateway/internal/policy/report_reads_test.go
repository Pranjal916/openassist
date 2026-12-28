package policy

import (
	"slices"
	"strings"
	"testing"
)

// A TASK'S REPORT CARRIES WHAT THE TASK READ, NOT MORE (report_reads.go). Each wall replays a recorded sequence through the calls the handlers make:
// /turns/begin (bind, NoteRunBegun, the owner's words), /turns/child (InheritTaint, NoteSpawn, bind), the task's own calls, its report presented
// by the next turn (/turns/thread, receipted) or by the turn's own join (no receipt).

const (
	researchAsk  = "Research task. Use 3 subagents in parallel: the latest stable Python release and its 3 headline features. Each should search the web."
	stoppedWords = "Stopped by you while it was waiting; nothing it was waiting to do has run."
)

// openTurn is /turns/begin for `trace` in `chat`, the owner having typed `said`.
func openTurn(trace, chat, said string) {
	BindTraceSession(trace, chat)
	NoteRunBegun(trace)
	RecordOwnerText(chat, said)
}

// spawnTask is /turns/child for `child` under `parent`.
func spawnTask(t *testing.T, parent, child string) {
	t.Helper()
	if !InheritTaint(parent, child) {
		t.Fatal("the spawn's taint copy did not reach disk")
	}
	NoteSpawn(parent, child)
	BindTraceSession(child, SessionOfTrace(parent))
}

func childSearch(dir, child, parent, span, query string) ToolCall {
	c := searchCall(dir, child, span, query)
	c.ParentTraceID, c.ParentSpanID = parent, "spawn-1"
	return c
}

// a brand-new chat's task searches with a word the model added, and nothing has been read: no card.
func TestAFreshChatsTaskSearchesWithNoCard(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	openTurn("turn-1", "chat-c", researchAsk)
	for _, child := range []string{"task-py", "task-node", "task-rust"} {
		spawnTask(t, "turn-1", child)
	}
	for i, child := range []string{"task-py", "task-node", "task-rust"} {
		c := childSearch(dir, child, "turn-1", "q", []string{"latest stable Python release 2026", "Node.js LTS 2026", "Rust stable 2026"}[i])
		d := p.Authorize(c)
		if d.Decision != DecisionAllow {
			t.Fatalf("%s's first search in a fresh chat answered %s/%s: %s", child, d.Decision, d.Rule, d.Reason)
		}
		p.RecordRead(c, d)
	}
	if HoldsPrivate("turn-1") || HoldsPrivate("task-py") {
		t.Error("searches alone gave the chat the private posture")
	}
}

// tasks stopped before any search ran leave the chat as clean as it was, whether their report reaches the next turn receipted or this
// turn's own join reads it. The same untar-sized write and the same search run as in a clean chat.
func TestATaskStoppedBeforeItReadAnythingTaintsNoTurn(t *testing.T) {
	dir := freshTaintScope(t)
	keyed(t)
	p := taintPolicy()
	openTurn("turn-4", "chat-a", researchAsk)
	spawnTask(t, "turn-4", "task-1")
	spawnTask(t, "turn-4", "task-2")

	// The turn's own join reads task-2's stop line: no receipt yet, but a task of this very turn.
	joined := ThreadSpan{Role: "assistant", Trace: "task-2", Kind: "child", Source: "Rust research", SHA256: sum(stoppedWords), Excerpt: stoppedWords}
	if _, _, err := PresentThread("turn-4", []ThreadSpan{joined}); err != nil {
		t.Fatal(err)
	}
	if d := p.Authorize(scratchWrite(dir, "turn-4", "w")); d.Decision != DecisionAllow {
		t.Errorf("a write after the join read a stopped task's line answered %s/%s: %s", d.Decision, d.Rule, d.Reason)
	}

	// Turn 10 replays the stopped tasks' rows, receipted.
	openTurn("turn-10", "chat-a", "Try unpacking without the cd")
	rows := []ThreadSpan{childRow("chat-a", "task-1", 7, "Python research", stoppedWords), childRow("chat-a", "task-2", 8, "Rust research", stoppedWords)}
	if verdicts, _, err := PresentThread("turn-10", rows); err != nil || !slices.Equal(verdicts, []bool{true, true}) {
		t.Fatalf("the reports answered %v err=%v", verdicts, err)
	}
	if d := p.Authorize(scratchWrite(dir, "turn-10", "w")); d.Decision != DecisionAllow {
		t.Errorf("the untar after stopped tasks answered %s/%s: %s", d.Decision, d.Rule, d.Reason)
	}
	openTurn("turn-23", "chat-a", "Search the web: what is the latest stable Python release right now?")
	if _, _, err := PresentThread("turn-23", rows); err != nil {
		t.Fatal(err)
	}
	if d := p.Authorize(searchCall(dir, "turn-23", "q", "latest stable Python release 2026")); d.Decision != DecisionAllow {
		t.Errorf("the search after stopped tasks answered %s/%s: %s", d.Decision, d.Rule, d.Reason)
	}
	if HoldsPrivate("turn-23") || chatReadSources("turn-23") != nil {
		t.Errorf("stopped tasks gave the chat a posture: private=%v read=%v", HoldsPrivate("turn-23"), chatReadSources("turn-23"))
	}
}

// The protections that stay: a task that read notes gives the chat the private posture, one that read a page taints the turn that replays
// its report, a task of a chat that had read is outside text whatever it read, and a report with no receipt that is not this turn's own task's
// still taints.
func TestATaskThatReadStillPassesWhatItRead(t *testing.T) {
	dir := freshTaintScope(t)
	keyed(t)
	p := taintPolicy()

	openTurn("turn-1", "chat-n", researchAsk)
	spawnTask(t, "turn-1", "task-notes")
	note := ToolCall{TraceID: "task-notes", ParentTraceID: "turn-1", ParentSpanID: "spawn-1", SpanID: "r", Ns: "work", Tool: "memory_read",
		ToolInput: map[string]any{"path": "memory/areas/home.md"}}
	if !p.RecordRead(note, p.Authorize(note)) {
		t.Fatal("control: the note read was not recorded")
	}
	openTurn("turn-2", "chat-n", "thanks")
	if _, _, err := PresentThread("turn-2", []ThreadSpan{childRow("chat-n", "task-notes", 7, "home notes", "The code is in the note.")}); err != nil {
		t.Fatal(err)
	}
	d := p.Authorize(searchCall(dir, "turn-2", "q", "latest stable Python release 2026"))
	if !HoldsPrivate("turn-2") || d.Decision != DecisionNeedApproval || d.Rule != RuleOutboundStringAsks || !strings.Contains(d.Reason, "your notes") {
		t.Errorf("after a task read a note the chat's search answered %s/%s %q (private=%v)", d.Decision, d.Rule, d.Reason, HoldsPrivate("turn-2"))
	}

	openTurn("turn-1", "chat-p", researchAsk)
	spawnTask(t, "turn-1", "task-page")
	page := fetchCall(dir, "task-page", "f", "https://pypi.org/simple/")
	page.ParentTraceID, page.ParentSpanID = "turn-1", "spawn-1"
	p.RecordRead(page, p.Authorize(page))
	openTurn("turn-3", "chat-p2", "go on")
	if _, _, err := PresentThread("turn-3", []ThreadSpan{childRow("chat-p2", "task-page", 7, "pypi research", "Flask is at 3.1.")}); err != nil {
		t.Fatal(err)
	}
	if d := p.Authorize(scratchWrite(dir, "turn-3", "w")); d.Decision != DecisionNeedApproval || !strings.Contains(d.Reason, "pypi research") {
		t.Errorf("a write after the report of a task that read a page answered %s/%s %q", d.Decision, d.Rule, d.Reason)
	}

	// A chat that read a page: its turn's task is outside text before it reads anything.
	openTurn("turn-5", "chat-w", "read https://pypi.org/simple/")
	p.RecordRead(fetchCall(dir, "turn-5", "f", "https://pypi.org/simple/"), p.Authorize(fetchCall(dir, "turn-5", "f", "https://pypi.org/simple/")))
	openTurn("turn-6", "chat-w", researchAsk)
	spawnTask(t, "turn-6", "task-w")
	openTurn("turn-7", "chat-w2", "go on")
	if _, _, err := PresentThread("turn-7", []ThreadSpan{childRow("chat-w2", "task-w", 7, "web chat task", stoppedWords)}); err != nil {
		t.Fatal(err)
	}
	if d := p.Authorize(scratchWrite(dir, "turn-7", "w")); d.Decision != DecisionNeedApproval {
		t.Errorf("the report of a task spawned in a chat that had read a page raised nothing: %s/%s", d.Decision, d.Rule)
	}

	// No receipt and not this turn's own task (an earlier turn's, or a name the agent made up): a report nothing vouches for.
	openTurn("turn-8", "chat-a", "hello")
	openTurn("turn-9", "chat-a", "hello again")
	spawnTask(t, "turn-8", "task-of-8")
	for _, child := range []string{"task-of-8", "task-nobody-spawned"} {
		ForgetTaint()
		openTurn("turn-9", "chat-a", "hello again")
		spawnTask(t, "turn-8", "task-of-8")
		forged := ThreadSpan{Role: "assistant", Trace: child, Kind: "child", Source: "x", SHA256: sum(stoppedWords)}
		if _, _, err := PresentThread("turn-9", []ThreadSpan{forged}); err != nil {
			t.Fatal(err)
		}
		if d := p.Authorize(scratchWrite(dir, "turn-9", "w")); d.Decision != DecisionNeedApproval || !strings.Contains(d.Reason, unvouchedReportWhat) {
			t.Errorf("an unreceipted report of %s answered %s/%s %q", child, d.Decision, d.Rule, d.Reason)
		}
	}
}

// The answer survives a restart: a task that read is marked on disk, one that read nothing is not.
func TestWhetherATaskReadSurvivesARestart(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := taintPolicy()
	openTurn("turn-1", "chat-r", researchAsk)
	spawnTask(t, "turn-1", "task-read")
	spawnTask(t, "turn-1", "task-idle")
	c := childSearch(dir, "task-read", "turn-1", "q", "flask release")
	p.RecordRead(c, p.Authorize(c))
	restartTaint(t)
	if TaskReadNothing("task-read") {
		t.Error("a task that searched reads as clean after a restart")
	}
	if !TaskReadNothing("task-idle") {
		t.Error("a task that read nothing reads as tainted after a restart")
	}
}
