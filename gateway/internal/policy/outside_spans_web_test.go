package policy

import (
	"fmt"
	"strings"
	"testing"
)

// A WEB PAGE OR A SEARCH RESULT AS WORDS A FUTURE PROMPT READS (docs/specs/read-leak.md, "The web"). core posts the output of a web read
// (`source: web`) at the seam it posts the notes and a shell at; the sentinel keeps its prints in the list only outside_spans.go reads. A search, a fetch and a
// plugin call never read it, a memory write never reads it (a page's words are labelled already), and a spawn's brief or a standing task that copies five of
// them asks, or, while `outside_spans.web` is `observe`, is noted on the audit row and runs.

const pageWords = "Glowmark 2.4 adds a dark theme, faster indexing and a new export command for every project you keep"

// readPage is a turn in which the owner asked for a page and the model fetched it: the sentinel let the read through and was told the words of the page.
func readPage(t *testing.T, p *Policy, trace, session, span, text string) {
	t.Helper()
	beginTurn(trace, session, "read the release notes")
	readOf(t, p, trace, "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	fetched(t, trace, span)
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourceWeb, Span: span, Text: text}, ReadWordsDefault); err != nil {
		t.Fatalf("the page's words were refused: %v", err)
	}
}

func webPolicy(mode string) *Policy {
	p := outsidePolicy()
	p.OutsideSpans = &OutsideSpans{Web: mode}
	return p
}

func TestASpawnBriefAndAStandingTaskCarryingAPagesWordsAskAndNameTheWebAtDecide(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	brief := "Write a changelog: Glowmark 2.4 adds a dark theme, faster indexing and a new export command"
	got := p.Authorize(spawnOf("t-1", "s", "Changelog", brief))
	wantAsk(t, "a spawn", got, "a web page")
	wantAsk(t, "a standing task", p.Authorize(standingTaskOf("t-1", "c", "Every day: "+brief)), "a web page")
	if strings.Contains(got.Reason, "Glowmark") {
		t.Errorf("the card holds a word of the run: %q", got.Reason)
	}
}

func TestAMemoryWriteCarryingAPagesWordsIsNotAskedAndAResearchTurnStaysAtNoCard(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	got := p.Authorize(memoryWrite("t-1", "w", "Glowmark 2.4 adds a dark theme, faster indexing and a new export command"))
	wantNoOutsideAsk(t, "a memory write after a page", got)
	if snap := readSnapshotOf("t-1"); snap.counted || snap.gap {
		t.Errorf("a page moved the counted bit or the gap: %s", snap.describe())
	}
}

func TestASearchAndAFetchCarryingAPagesWordsAskNobodyAndReadsUncheckedStaysFalse(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, false)
	readBy(t, "t-1", "chat-1", "filesystem", warrantyBody)
	sawRead(t, "t-1", "pg-1", "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: "pg-1", Text: pageWords}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	wantRead(t, "the control: a file's first line in a search", p.Authorize(searchCall(dir, "t-1", "s-2", warrantyLine)), "8 words in a row")
	notRead(t, "a search for a phrase of the page", p.Authorize(searchCall(dir, "t-1", "s-1", "Glowmark 2.4 adds a dark theme, faster indexing")))
	if ReadsUnchecked("t-1") {
		t.Error("a page's words opened a gap")
	}
}

func TestWebObserveNotesTheMatchOnTheAuditRowAndLetsTheCallRun(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideObserve)
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	got := p.Authorize(spawnOf("t-1", "s", "Changelog", "Write it: Glowmark 2.4 adds a dark theme, faster indexing and a new export command"))
	if got.Rule == RuleOutsideSpanAsks || got.Decision == DecisionNeedApproval {
		t.Fatalf("observe asked (%s/%s %q)", got.Decision, got.Rule, got.Reason)
	}
	if got.WouldAsk != RuleOutsideSpanAsks || got.PrivateMatch == nil || got.PrivateMatch.Source != ReadSourceWeb || got.PrivateMatch.Would != DecisionNeedApproval ||
		!strings.Contains(got.PrivateMatch.Masked, "words in a row") {
		t.Errorf("the audit row does not name the match: would_ask=%q match=%+v", got.WouldAsk, got.PrivateMatch)
	}
	// The default, a policy that says nothing, is observe.
	plain := outsidePolicy()
	if got := plain.Authorize(spawnOf("t-1", "s2", "Changelog", "Write it: Glowmark 2.4 adds a dark theme, faster indexing and a new export command")); got.Rule == RuleOutsideSpanAsks {
		t.Errorf("a policy with no outside_spans block asked about a page: web starts in observe")
	}
}

func TestAWebWordsAndAReportsWordsInOneCallAskForTheReportEvenInObserve(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := webPolicy(OutsideObserve)
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	presenting(t, "t-1", withExcerpt(childRow("chat-1", "task-1", 7, "kettle", taskReport), taskReport))
	both := "Glowmark 2.4 adds a dark theme, faster indexing and a new export command. Also: wait twenty minutes, then rinse it out well"
	wantAsk(t, "a brief with both", p.Authorize(spawnOf("t-1", "s", "Both", both)), "a background task's report")
}

func TestOwnerTypedWordsOfAPageAskNobody(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	beginTurn("t-1", "chat-1", "start a task: Glowmark 2.4 adds a dark theme, faster indexing and a new export command")
	readOf(t, p, "t-1", "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	fetched(t, "t-1", "rd-1")
	if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: "rd-1", Text: pageWords}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	wantNoOutsideAsk(t, "words the owner typed", p.Authorize(spawnOf("t-1", "s", "Task", "Glowmark 2.4 adds a dark theme, faster indexing and a new export command")))
}

// THE POST IS TAKEN FROM THE LEDGER: a `web` post from a trace that made no web read is refused, and so is one that names a plugin.
func TestAWebPostFromATraceWithNoWebReadInTheLedgerIsRefused(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "read a page")
	post := ReadPost{Source: ReadSourceWeb, Span: "rd-1", Text: pageWords}
	if _, err := RecordReadText("t-1", post, ReadWordsDefault); err == nil {
		t.Fatal("a web post with no web read in the ledger was accepted")
	}
	if readRecorded("t-1") != 0 || readStores[SessionKey("chat-1")] != nil && len(readStores[SessionKey("chat-1")].future) != 0 {
		t.Error("the refused post kept prints")
	}
	// A shell read is no licence for a page, nor a page for a shell.
	sawBash(t, "t-1", "b1")
	if _, err := RecordReadText("t-1", post, ReadWordsDefault); err == nil {
		t.Error("a shell read licensed a web post")
	}
	sawRead(t, "t-1", "pg-2", "web_search", map[string]any{"query": "glowmark release"})
	post.Span = "pg-2"
	if _, err := RecordReadText("t-1", post, ReadWordsDefault); err != nil {
		t.Errorf("a search is a web read and the post for it was refused: %v", err)
	}
	if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Plugin: "mail", Span: "rd-2", Text: pageWords}, ReadWordsDefault); err == nil {
		t.Error("a web post that names a plugin was accepted")
	}
}

func TestAPageInChunksIsOneReadAndSharesOneOrdinal(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	beginTurn("t-1", "chat-1", "read the page")
	readOf(t, p, "t-1", "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	fetched(t, "t-1", "rd-1")
	all := strings.Fields(words("pg", 60))
	first, second := strings.Join(all[:35], " "), strings.Join(all[30:], " ") // core's chunks overlap, so a run on the cut is whole in the second
	for _, chunk := range []string{first, second} {
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: "rd-1", Text: chunk}, ReadWordsDefault); err != nil {
			t.Fatal(err)
		}
	}
	if st := readStores[SessionKey("chat-1")]; len(st.futureReads) != 1 {
		t.Errorf("a page posted in two chunks holds %d reads, want one", len(st.futureReads))
	}
	wantAsk(t, "words across the cut", p.Authorize(spawnOf("t-1", "s", strings.Join(all[28:36], " "), "x")), "a web page")
}

func TestAPageDoesNotPushOutANoteOrOpenAGapWhenItsBudgetIsFull(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	was := maxWebPrints
	maxWebPrints = 90
	t.Cleanup(func() { maxWebPrints = was })
	readNote(t, "t-1", "chat-1", "what did I note about the plumber", plantedLine)
	counted := readRecorded("t-1")
	readOf(t, p, "t-1", "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	for i := 0; i < 6; i++ {
		fetched(t, "t-1", fmt.Sprintf("rd-%d", i))
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: fmt.Sprintf("rd-%d", i), Text: words(fmt.Sprintf("pg%d", i), 40)}, ReadWordsDefault); err != nil {
			t.Fatal(err)
		}
	}
	if readRecorded("t-1") != counted || ReadsUnchecked("t-1") {
		t.Errorf("the page budget moved a counted read or opened a gap: %d -> %d, gap %v", counted, readRecorded("t-1"), ReadsUnchecked("t-1"))
	}
	wantAsk(t, "the note, still held", p.Authorize(memoryWrite("t-1", "w", plantedLine)), "your notes")
}

func TestAPagesWordsAreLostWithARestartAndAReportsAreNot(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := webPolicy(OutsideDecide)
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	report := withExcerpt(childRow("chat-1", "task-1", 7, "kettle", taskReport), taskReport)
	presenting(t, "t-1", report)
	page := spawnOf("t-1", "s-p", "Task", "Glowmark 2.4 adds a dark theme, faster indexing and a new export command")
	wantAsk(t, "a page before the restart", p.Authorize(page), "a web page")

	taintMu.Lock()
	readStores = map[string]*readStore{}
	taintMu.Unlock()
	beginTurn("t-2", "chat-1", "go ahead")
	presenting(t, "t-2", report) // the next turn presents the thread again
	page.TraceID = "t-2"
	wantNoOutsideAsk(t, "a page read before a restart (it is memory only, as a note read is for this rule)", p.Authorize(page))
	wantAsk(t, "a report, presented again", p.Authorize(spawnOf("t-2", "s-r", "Wait twenty minutes, then rinse it out well", "x")), "a background task's report")
}

func TestTheOutsideSpansWebKeyIsValidated(t *testing.T) {
	for _, mode := range []string{"", OutsideObserve, OutsideDecide} {
		if err := (&Policy{OutsideSpans: &OutsideSpans{Web: mode}}).validateOutsideSpans(); err != nil {
			t.Errorf("web %q refused: %v", mode, err)
		}
	}
	for _, mode := range []string{"off", "Decide", "ask"} {
		if err := (&Policy{OutsideSpans: &OutsideSpans{Web: mode}}).validateOutsideSpans(); err == nil || !strings.Contains(err.Error(), "outside_spans.web") {
			t.Errorf("web %q accepted, or refused without naming the key: %v", mode, err)
		}
	}
}

func TestEverySourceAPostMayNameIsAClosedSetAndWebIsOne(t *testing.T) {
	if got := readSourceWords(ReadSourceWeb); got != "a web page" {
		t.Errorf("the card names a page %q", got)
	}
	for _, tool := range []string{"web_fetch", "WebFetch", "web_search", "WebSearch"} {
		if kind, _, counted := countedKind(tool); counted || kind != "" {
			t.Errorf("%s is a counted read (%q): a page must not set the counted bit", tool, kind)
		}
	}
}

// A PAGE OVER THE INLINE CAP IS POSTED WHOLE, so words from the part the model was shown only a preview of (and later brings back with `recall_output`) are still held.
func TestWordsFromTheTailOfALongPageAreHeldThoughTheModelWasShownAPreview(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideDecide)
	page := words("pg", 5000)
	if len(page) < 30<<10 {
		t.Fatal("the page is too short to be over the inline cap")
	}
	readPage(t, p, "t-1", "chat-1", "rd-1", page)
	tail := strings.Join(strings.Fields(page)[4500:4508], " ")
	wantAsk(t, "a brief that copies the tail of the page", p.Authorize(spawnOf("t-1", "s", "Task", tail)), "a web page")
}
