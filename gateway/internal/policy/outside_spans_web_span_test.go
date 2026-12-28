package policy

import (
	"fmt"
	"strings"
	"testing"
)

// A WEB POST IS KEPT ONLY FOR A CALL THE SENTINEL LET THROUGH (docs/specs/read-leak.md, "The web"). A page is registered under the span of the call that made it, and the
// span is one the sentinel itself noted when it allowed the fetch or the search: a post under any other span (a span no web call made, a shell's, a note's) is refused and keeps
// nothing, so what a poster may add is bounded by the web calls the gateway let through, each at most one read's prints, and not by what it chooses to send.

// fetched is a web fetch the sentinel let through under each span: the calls a page may then be posted for.
func fetched(t *testing.T, trace string, spans ...string) {
	t.Helper()
	for _, span := range spans {
		sawRead(t, trace, span, "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	}
}

func futurePrints(session string) int {
	if st := readStores[SessionKey(session)]; st != nil {
		return len(st.future)
	}
	return 0
}

func TestAWebPostUnderASpanNoWebCallMadeIsRefusedAndKeepsNothing(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "read the page")
	fetched(t, "t-1", "pg-1")
	if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: "pg-1", Text: pageWords}, ReadWordsDefault); err != nil {
		t.Fatalf("the page of a fetch the sentinel let through was refused: %v", err)
	}
	held := futurePrints("chat-1")
	if held == 0 {
		t.Fatal("the control is void: the page kept no prints")
	}

	for _, span := range []string{"pg-2", "web:pg-1", "PG-1", " pg-1"} {
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: span, Text: words("fresh", 40)}, ReadWordsDefault); err == nil {
			t.Errorf("a web post under %q, which no web call made, was kept", span)
		}
	}
	// A shell's span and a note's are no web call's either: the kind of the call that made the span is the kind the post may name.
	sawBash(t, "t-1", "sh-1")
	readNote(t, "t-1", "chat-1", "what did I note", plantedLine)
	for _, span := range []string{"sh-1", "rd-t-1"} {
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: span, Text: words("other", 40)}, ReadWordsDefault); err == nil {
			t.Errorf("a web post under the span of a shell or a note (%q) was kept", span)
		}
	}
	if got := futurePrints("chat-1"); got != held {
		t.Errorf("refused posts moved the future prints: %d -> %d", held, got)
	}
}

// THE SPAN IS THE SESSION'S, NOT THE TRACE'S: a later turn of the chat posts the page its own call made, and a fetch in one chat licenses nothing in another.
func TestASpanIsNotedForTheChatAndNotForAnotherChat(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "read the page")
	beginTurn("t-2", "chat-2", "read the page")
	fetched(t, "t-1", "pg-1")
	fetched(t, "t-2", "pg-2")
	if _, err := RecordReadText("t-2", ReadPost{Source: ReadSourceWeb, Span: "pg-1", Text: pageWords}, ReadWordsDefault); err == nil {
		t.Error("a span another chat's fetch made licensed a post in this one")
	}
	if _, err := RecordReadText("t-2", ReadPost{Source: ReadSourceWeb, Span: "pg-2", Text: pageWords}, ReadWordsDefault); err != nil {
		t.Errorf("a chat's own fetch was refused: %v", err)
	}
}

// A CALL THE SENTINEL REFUSED OR HELD NEVER MADE A READ: only RecordRead of an allowed call notes a span.
func TestACallThatWasNotLetThroughNotesNoSpan(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "read the page")
	fetched(t, "t-1", "pg-1") // the licence for a web post at all: the trace has made a web read
	call := ToolCall{TraceID: "t-1", SpanID: "pg-9", Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/project/glowmark/"}}
	taintPolicy().RecordRead(call, Decision{Decision: DecisionNeedApproval})
	taintPolicy().RecordRead(ToolCall{TraceID: "t-1", Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/"}}, Decision{Decision: DecisionAllow}) // no span at all
	for _, span := range []string{"pg-9", ""} {
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: span, Text: pageWords}, ReadWordsDefault); err == nil {
			t.Errorf("a post under %q was kept for a call the sentinel did not let through", span)
		}
	}
}

// THE FLOOD THE POST COULD MAKE IS THE CALLS' OWN: a poster sending page after page under fresh spans keeps none of them, so the page the model really read, and every print of
// it, is still there for a brief that copies it; a span a call did make still holds at most one read's prints, however many chunks arrive for it.
func TestInventedSpansCannotPushOutARealPagesPrints(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	was := maxWebPrints
	maxWebPrints = 90
	t.Cleanup(func() { maxWebPrints = was })
	beginTurn("t-1", "chat-1", "read the page")
	fetched(t, "t-1", "pg-real")
	page := words("real", 40)
	if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: "pg-real", Text: page}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 20; i++ {
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: fmt.Sprintf("invented-%d", i), Text: words(fmt.Sprintf("flood%d", i), 40)}, ReadWordsDefault); err == nil {
			t.Fatalf("a post under invented span %d was kept", i)
		}
	}
	wantAsk(t, "the page the model read, after a flood of posts under invented spans", p.Authorize(spawnOf("t-1", "s", "Task", strings.Join(strings.Fields(page)[10:18], " "))), "a web page")
}

// A RESTART LOSES THE SPANS WITH THE PAGES (memory only): a post for a call made before it is refused, which is the missed card a page's words already cost after a restart.
func TestAPostForACallMadeBeforeARestartIsRefused(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "read the page")
	fetched(t, "t-1", "pg-1")
	taintMu.Lock()
	readStores = map[string]*readStore{}
	taintMu.Unlock()
	if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: "pg-1", Text: pageWords}, ReadWordsDefault); err == nil {
		t.Error("a post for a call made before a restart was kept")
	}
	if ReadsUnchecked("t-1") {
		t.Error("a refused web post opened a gap: a web read is never counted")
	}
}

// A SPAN A POST COULD NOT NAME TAKES NO SLOT: RecordReadText refuses a span over maxSpanBytes, so noting one would only spend the table.
func TestACallWhoseSpanIsTooLongForAPostNotesNoSpan(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "read the page")
	fetched(t, "t-1", "pg-1")
	long := strings.Repeat("s", maxSpanBytes+1)
	fetched(t, "t-1", long)
	if n := len(readStores[SessionKey("chat-1")].webSpans); n != 1 {
		t.Errorf("the store notes %d web spans, want 1: a span over %d bytes took a slot", n, maxSpanBytes)
	}
}
