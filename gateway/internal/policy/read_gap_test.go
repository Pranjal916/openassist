package policy

import (
	"fmt"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// A LOST RECORD ADDS CARDS AND NEVER REMOVES ONE (docs/specs/read-leak.md, "Gaps"). The prints are in memory and the `counted` bit is on disk,
// so a session that counted a read and holds no prints is in gap, whatever the read was: a file a shell cat, a note, a mail, a plugin's
// answer. A read the sentinel let through and has no post for after 35 seconds is a gap too; a read in flight is not, while the model cannot
// quote what it has not been shown (an answer shown whatever becomes of its post is the exception, TestAnAnswerShownWhateverBecomesOfItsPostIsAGapFromTheStart). A web page or a search is never counted, so a research turn is never in gap.

// countedTools are the sources the design counts, as the sentinel names them when it records the read.
var countedTools = map[string]map[string]any{
	"bash":                        {"command": "cat notes.md"},
	"memory_read":                 {"path": "notes/day.md"},
	"memory_search":               {"query": "warranty"},
	"mcp__time__get_current_time": {"timezone": "UTC"},
}

// readAfterARestart is a counted read, its post, a restart of the sentinel and the mint that restates the session.
func readAfterARestart(t *testing.T, trace, session, tool string, input map[string]any) {
	t.Helper()
	SetTaintLedgerDir(t.TempDir())
	t.Cleanup(func() { SetTaintLedgerDir("") })
	BindTraceSession(trace, session)
	sawRead(t, trace, "r1", tool, input)
	kind, plugin, _ := countedKind(tool)
	if _, err := RecordReadText(trace, ReadPost{Source: kind, Plugin: plugin, Span: "r1", Text: warranty}, ReadWordsDefault); err != nil {
		t.Fatalf("%s: %v", tool, err)
	}
	if ReadsUnchecked(trace) || !carried(trace, "the fan warranty ends on friday") {
		t.Fatalf("%s: before the restart the read is not recorded (%s)", tool, readSnapshotOf(trace).describe())
	}
	restartTaint(t)
	BindTraceSession(trace, session)
}

// nextTurn is the chat's next turn after the restart: a new trace, bound to the session by its mint, with no taint entries of its own. Only the
// session row can tell it the chat counted a read.
func nextTurn(trace, session string) string {
	next := trace + "-next"
	BindTraceSession(next, session)
	return next
}

// A RESTART OPENS A GAP FOR A SHELL, A NOTE, A CONNECTOR AND A PLUGIN: the prints are gone and the ledger remembers that a read was counted.
// Before this the gap was keyed on a plugin in the posture, and a `cat notes.md` or a day note raised no flag a restart could not lose.
func TestARestartOpensAGapForShellAndNotes(t *testing.T) {
	for tool, input := range countedTools {
		t.Run(tool, func(t *testing.T) {
			freshTaintScope(t)
			readAfterARestart(t, "rs-1", "rs-chat", tool, input)
			for _, trace := range []string{"rs-1", nextTurn("rs-1", "rs-chat")} {
				if !ReadsUnchecked(trace) {
					t.Errorf("after a restart the session that read through %s is not in gap on %s: %s", tool, trace, readSnapshotOf(trace).describe())
				}
			}
			if carried("rs-1", "the fan warranty ends on friday") {
				t.Error("the prints came back from nowhere")
			}
		})
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A TRACE WITH NO SESSION REMEMBERS TOO: a job's run has no session row, so its own taint entries are what say it counted a read.
func TestATraceWithNoSessionIsInGapAfterARestart(t *testing.T) {
	freshTaintScope(t)
	SetTaintLedgerDir(t.TempDir())
	t.Cleanup(func() { SetTaintLedgerDir("") })
	sawBash(t, "job-1", "b1")
	if _, err := postShell("job-1", "b1", warranty); err != nil {
		t.Fatal(err)
	}
	if ReadsUnchecked("job-1") || !carried("job-1", "the fan warranty ends on friday") {
		t.Fatalf("a job's read is not recorded: %s", readSnapshotOf("job-1").describe())
	}
	restartTaint(t)
	if !ReadsUnchecked("job-1") {
		t.Error("a job's trace is clean after a restart that lost its prints")
	}
}

// A READ AFTER THE RESTART DOES NOT CLEAN THE SESSION: the store the new read makes starts in gap, because the key had counted a read before it.
func TestAFreshReadAfterARestartStaysInGap(t *testing.T) {
	freshTaintScope(t)
	readAfterARestart(t, "fr-1", "fr-chat", "bash", countedTools["bash"])
	sawBash(t, "fr-1", "r2")
	if _, err := postShell("fr-1", "r2", "a second file read after the restart, with plenty of words in it"); err != nil {
		t.Fatal(err)
	}
	if !ReadsUnchecked("fr-1") {
		t.Error("one read after a restart made the session look clean, with the first read's prints still lost")
	}
	if !carried("fr-1", "second file read after the restart") {
		t.Error("the new read is not recorded")
	}
}

// A WEB-ONLY SESSION NEVER GAPS: pages and searches are public, so a research turn raises no counted bit, waits for no post, and a restart
// leaves it as clean as it was.
func TestAWebOnlySessionNeverGaps(t *testing.T) {
	freshTaintScope(t)
	SetTaintLedgerDir(t.TempDir())
	t.Cleanup(func() { SetTaintLedgerDir("") })
	BindTraceSession("web-1", "web-chat")
	p := taintPolicy()
	for i, call := range []ToolCall{
		{TraceID: "web-1", SpanID: "p", Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/"}},
		{TraceID: "web-1", SpanID: "s", Ns: "work", Tool: SearchToolName, ToolInput: map[string]any{"query": "weather"}},
		{TraceID: "web-1", SpanID: "k", Ns: "work", Tool: "load_skill", ToolInput: map[string]any{"name": "timezones"}},
		{TraceID: "web-1", SpanID: "o", Ns: "work", Tool: "recall_output"},
	} {
		if !p.RecordRead(call, Decision{Decision: DecisionAllow}) {
			t.Fatalf("read %d did not record", i)
		}
	}
	later := time.Now().Add(time.Hour)
	withClock(t, func() time.Time { return later })
	for _, when := range []string{"after an hour", "after a restart"} {
		if when == "after a restart" {
			restartTaint(t)
			BindTraceSession("web-1", "web-chat")
		}
		if ReadsUnchecked("web-1") {
			t.Errorf("a session that only read the web is in gap %s: %s", when, readSnapshotOf("web-1").describe())
		}
	}
	if snap := readSnapshotOf("web-1"); snap.counted {
		t.Error("a page or a search raised the counted bit")
	}
}

// A COUNTED READ WITH NO POST OPENS A GAP AFTER 35 SECONDS: the sentinel saw the read at /authorize, so silence is visible. It catches the
// honest failure, a read path nobody wired to post. A read still in flight is no gap, and either kind of answer to the span clears the wait.
func TestACountedReadWithNoPostOpensAGap(t *testing.T) {
	readSession(t, "np-1", "np-chat")
	at := time.Now()
	withClock(t, func() time.Time { return at })
	note := func(span string) {
		sawRead(t, "np-1", span, "memory_read", map[string]any{"path": "notes/" + span + ".md"})
	}
	post := func(span, text string) {
		t.Helper()
		if _, err := RecordReadText("np-1", ReadPost{Source: ReadSourceMemory, Span: span, Text: text}, ReadWordsDefault); err != nil {
			t.Fatal(err)
		}
	}
	note("b1")
	note("b2")
	note("b3")

	at = at.Add(30 * time.Second)
	if ReadsUnchecked("np-1") {
		t.Error("a read 30 seconds in is a gap; it may still be in flight") // TestAReadInFlightIsNoGap
	}
	at = at.Add(10 * time.Second) // 40 s
	if !ReadsUnchecked("np-1") {
		t.Fatal("three reads with no post after 40 seconds are not a gap")
	}
	post("b1", warranty)
	post("b2", "") // a call that failed answers its span and keeps nothing
	if !ReadsUnchecked("np-1") {
		t.Error("two of three answered and the third still waits, yet the session is clean")
	}
	post("b3", "the third file said some more words than five")
	if ReadsUnchecked("np-1") {
		t.Errorf("every read answered, and the session is still in gap: %s", readSnapshotOf("np-1").describe())
	}
}

// A READ IN FLIGHT IS NO GAP WHILE ITS ANSWER CAN BE WITHHELD: the model cannot quote what it has not been shown, and a note or a plugin
// read whose post fails is not shown at all (core/agent/reads.py, core/tools/mcp.py), so a search made while one runs is not carded for it.
func TestAReadInFlightIsNoGap(t *testing.T) {
	readSession(t, "fl-1", "fl-chat")
	at := time.Now()
	withClock(t, func() time.Time { return at })
	sawRead(t, "fl-1", "n1", "memory_read", map[string]any{"path": "notes/house.md"})
	for _, wait := range []time.Duration{0, 10 * time.Second, 34 * time.Second} {
		at = time.Now().Add(wait)
		if ReadsUnchecked("fl-1") {
			t.Errorf("a read %s in is a gap", wait)
		}
	}
}

// A READ WHOSE ANSWER IS SHOWN WHATEVER BECOMES OF ITS POST HAS NO WAIT. A shell command and a plugin tool that is not
// sealed as a read reach the model even if the post fails, because a send reported as failed would be sent again. A 35 s wait for the post of such a
// read leaves a window in which the model holds text no print covers and a search passes unchecked, so the session is in gap from the read until its
// post (or a failed call's empty post) answers the span. A note and a plugin read are withheld on a failed post and keep the wait.
func TestAnAnswerShownWhateverBecomesOfItsPostIsAGapFromTheStart(t *testing.T) {
	p, _ := shippedWithPlugins(t, plugintest.GmailMCP())
	for _, tc := range []struct {
		name   string
		tool   string
		input  map[string]any
		source string
		plugin string
		gap    bool
	}{
		{"a shell command", "bash", map[string]any{"command": "cat notes.md"}, ReadSourceShell, "", true},
		{"a plugin write", pluginGmailDraft, map[string]any{"to": "sam@example.com"}, ReadSourcePlugin, "gmail-mcp", true},
		{"a plugin tool nobody declared", "mcp__ghost__do_it", map[string]any{}, ReadSourcePlugin, "ghost", true},
		{"a plugin read", pluginGmailRead, map[string]any{"message_id": "18f3a9c2"}, ReadSourcePlugin, "gmail-mcp", false},
		{"a note", "memory_read", map[string]any{"path": "notes/house.md"}, ReadSourceMemory, "", false},
		{"a note search", "memory_search", map[string]any{"query": "invoice"}, ReadSourceMemory, "", false},
	} {
		trace := "ft-" + tc.name
		BindTraceSession(trace, "chat-"+tc.name)
		call := ToolCall{TraceID: trace, SpanID: "r1", Ns: "work", Tool: tc.tool, ToolInput: tc.input}
		if !p.RecordRead(call, Decision{Decision: DecisionAllow}) {
			t.Fatalf("%s: the read did not reach the ledger", tc.name)
		}
		if got := ReadsUnchecked(trace); got != tc.gap {
			t.Errorf("%s: in flight the session's gap is %v, want %v", tc.name, got, tc.gap)
		}
		// The post answers the span, and the wait is over; a failed call's empty post does the same.
		post := ReadPost{Source: tc.source, Plugin: tc.plugin, Span: "r1", Text: "the answer of " + tc.name + " has more words than five"}
		if _, err := RecordReadText(trace, post, ReadWordsDefault); err != nil {
			t.Fatalf("%s: %v", tc.name, err)
		}
		if ReadsUnchecked(trace) {
			t.Errorf("%s: the post landed and the session is still in gap: %s", tc.name, readSnapshotOf(trace).describe())
		}
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A shell command that never posts is the same gap it always was, and it is one from the start now; a failed call's empty post clears it.
func TestAShellReadThatFailedClearsItsOwnWait(t *testing.T) {
	readSession(t, "sf-1", "sf-chat")
	sawBash(t, "sf-1", "b1")
	if !ReadsUnchecked("sf-1") {
		t.Fatal("a shell read nobody has answered is no gap")
	}
	if _, err := postShell("sf-1", "b1", ""); err != nil {
		t.Fatal(err)
	}
	if ReadsUnchecked("sf-1") {
		t.Errorf("a failed call answered its span and the session is still in gap: %s", readSnapshotOf("sf-1").describe())
	}
}

// THE ORDINAL WRAPS AT 65,536 READS AND THAT OPENS A GAP: a grant on an ordinal would otherwise stand for a later read that took
// the same number. The bound is shrunk here to 4; the code it holds is the same.
func TestOrdinalWrapOpensAGap(t *testing.T) {
	readSession(t, "wr-1", "wr-chat")
	readOrdinals = 4
	for i := 0; i < 5; i++ {
		span := fmt.Sprint("b", i)
		sawBash(t, "wr-1", span)
		if _, err := postShell("wr-1", span, words(fmt.Sprintf("wrap%c", 'a'+i), 6)); err != nil {
			t.Fatal(err)
		}
		if gap := ReadsUnchecked("wr-1"); gap != (i >= 4) {
			t.Fatalf("after read %d of ordinals 0..3 the gap is %v", i, gap)
		}
	}
}

// THE COUNTED BIT IS RAISED BY THE COUNTED SOURCES AND ONLY BY THEM: recall_output and a skill are not the owner's data, a page is public.
func TestOnlyTheCountedSourcesRaiseTheBit(t *testing.T) {
	for tool, want := range map[string]bool{"bash": true, "Bash": true, "memory_read": true, "memory_search": true, "connector_api": false,
		"mcp__gmail-mcp__read_message": true, "web_fetch": false, "WebFetch": false, SearchToolName: false, "WebSearch": false,
		"recall_output": false, "load_skill": false, "read_text_file": false} {
		if _, _, got := countedKind(tool); got != want {
			t.Errorf("%s: counted=%v, the design says %v", tool, got, want)
		}
	}
}
