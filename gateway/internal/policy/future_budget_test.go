package policy

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

// THE FUTURE-ONLY PRINTS HAVE TWO BUDGETS AND NEITHER PUSHES OUT A COUNTED READ (docs/specs/read-leak.md, "Budgets"; future_prints.go). The thread's words (a report, a row nothing
// vouches for) and a page's are kept apart, so a model that fetches big pages cannot push a planted row's prints out and walk a copy of it past the card; and the future prints are not
// among the counted ones the store-wide budget and the store count push whole sessions out for.

// tickingClock is a clock that moves a second at every look, so two stores touched one after the other are told apart by the age the store keeps.
func tickingClock(t *testing.T) {
	t.Helper()
	at := time.Now()
	withClock(t, func() time.Time { at = at.Add(time.Second); return at })
}

// inChunks cuts a long text into posts of at most MaxReadChunkBytes on word boundaries, as core cuts an answer (the cuts need not overlap here: only the number of prints counts).
func inChunks(text string) []string {
	var out []string
	var b strings.Builder
	for _, w := range strings.Fields(text) {
		if b.Len()+len(w)+1 > MaxReadChunkBytes {
			out = append(out, b.String())
			b.Reset()
		}
		b.WriteString(w + " ")
	}
	return append(out, b.String())
}

func TestBigWebReadsCannotPushOutAPlantedRowsPrints(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := webPolicy(OutsideDecide)
	beginTurn("t-1", "chat-1", "go ahead")
	presenting(t, "t-1", forgedRow("t-0", 3, planted), withExcerpt(childRow("chat-1", "task-1", 7, "kettle descaling", taskReport), taskReport))
	wantAsk(t, "the planted row, before any page", p.Authorize(memoryWrite("t-1", "w-0", planted)), "")

	// Five pages of the most a read keeps (16,384 prints each) are well over the web budget, and each is a read of its own.
	readOf(t, p, "t-1", "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	for i := 0; i < 5; i++ {
		fetched(t, "t-1", fmt.Sprintf("pg-%d", i))
		for _, chunk := range inChunks(words(fmt.Sprintf("big%d", i), maxReadPrints+10)) {
			if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: fmt.Sprintf("pg-%d", i), Text: chunk}, ReadWordsDefault); err != nil {
				t.Fatal(err)
			}
		}
	}
	st := readStores[SessionKey("chat-1")]
	var web, thread int
	for _, info := range st.futureReads {
		if info.kind == ReadSourceWeb {
			web += info.n
		} else {
			thread += info.n
		}
	}
	if web > maxWebPrints || web == 0 {
		t.Fatalf("the web holds %d prints against a budget of %d: the control is void (the pages did not fill it, or it was never held to it)", web, maxWebPrints)
	}
	if thread == 0 {
		t.Fatal("the thread's prints are gone")
	}
	wantAsk(t, "the planted row, after the pages", p.Authorize(memoryWrite("t-1", "w-1", planted)), "")
	wantAsk(t, "the report, after the pages", p.Authorize(spawnOf("t-1", "s-1", "Wait twenty minutes, then rinse it out well", "x")), "a background task's report")
	if ReadsUnchecked("t-1") {
		t.Error("filling the web budget opened a gap")
	}
}

func TestAFloodOfThreadRowsCannotPushOutAPagesPrintsEither(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := webPolicy(OutsideDecide)
	was := maxThreadPrints
	maxThreadPrints = 100
	t.Cleanup(func() { maxThreadPrints = was })
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	for i := 0; i < 12; i++ {
		text := strings.TrimSpace(words(fmt.Sprintf("q%d", i), 30))
		presenting(t, "t-1", withExcerpt(childRow("chat-1", fmt.Sprintf("task-%d", i), int64(10+i), "task", text), text))
	}
	st := readStores[SessionKey("chat-1")]
	var thread int
	for _, info := range st.futureReads {
		if info.kind != ReadSourceWeb {
			thread += info.n
		}
	}
	if thread > maxThreadPrints {
		t.Fatalf("the thread holds %d prints over its %d: the control is void", thread, maxThreadPrints)
	}
	wantAsk(t, "the page, after the flood", p.Authorize(spawnOf("t-1", "s", "Task", "Glowmark 2.4 adds a dark theme, faster indexing and a new export command")), "a web page")
}

func TestTheFutureBudgetsAreEachHeldAndTheNewestReadsAreTheOnesKept(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := webPolicy(OutsideDecide)
	wasWeb, wasThread := maxWebPrints, maxThreadPrints
	maxWebPrints, maxThreadPrints = 90, 90
	t.Cleanup(func() { maxWebPrints, maxThreadPrints = wasWeb, wasThread })
	beginTurn("t-1", "chat-1", "go ahead")
	readOf(t, p, "t-1", "web_fetch", map[string]any{"url": "https://pypi.org/project/glowmark/"})
	var pages []string
	for i := 0; i < 5; i++ {
		page := words(fmt.Sprintf("pg%d", i), 40)
		pages = append(pages, page)
		fetched(t, "t-1", fmt.Sprintf("rd-%d", i))
		if _, err := RecordReadText("t-1", ReadPost{Source: ReadSourceWeb, Span: fmt.Sprintf("rd-%d", i), Text: page}, ReadWordsDefault); err != nil {
			t.Fatal(err)
		}
	}
	head := func(text string) string { return strings.Join(strings.Fields(text)[:6], " ") }
	wantNoOutsideAsk(t, "the oldest page, pushed out", p.Authorize(spawnOf("t-1", "s-old", head(pages[0]), "x")))
	wantAsk(t, "the newest page", p.Authorize(spawnOf("t-1", "s-new", head(pages[4]), "x")), "a web page")
}

func TestFutureOnlyPrintsAreNotAmongTheCountedOnesTheStoreWideBudgetPushesOutWholeSessionsFor(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	tickingClock(t)
	was := maxStorePrints
	t.Cleanup(func() { maxStorePrints = was })
	readNote(t, "t-a", "chat-a", "what did I note about the plumber", plantedLine) // the oldest store, and the only one that counted a read
	counted := readRecorded("t-a")
	if counted == 0 {
		t.Fatal("the note kept no prints")
	}
	maxStorePrints = counted + 5 // what the future prints below add would take it over, if they were counted
	for i := 0; i < 4; i++ {
		session, trace := fmt.Sprintf("chat-%d", i), fmt.Sprintf("t-%d", i)
		beginTurn(trace, session, "go ahead")
		text := strings.TrimSpace(words(fmt.Sprintf("r%d", i), 40))
		presenting(t, trace, withExcerpt(childRow(session, "task", 7, "task", text), text))
	}
	if readStores[SessionKey("chat-a")] == nil || readRecorded("t-a") != counted || ReadsUnchecked("t-a") {
		t.Errorf("thread presentations of other sessions pushed out a counted read: %d -> %d prints, gap %v", counted, readRecorded("t-a"), ReadsUnchecked("t-a"))
	}
	for i := 0; i < 4; i++ {
		if readStores[SessionKey(fmt.Sprintf("chat-%d", i))] == nil {
			t.Errorf("session chat-%d, which holds only thread prints, was dropped for a budget they are not counted in", i)
		}
	}
}

func TestWhenTheStoresAreFullAStoreThatHoldsOnlyThreadPrintsGoesBeforeOneThatCountedARead(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	tickingClock(t)
	was := maxReadStores
	t.Cleanup(func() { maxReadStores = was })
	maxReadStores = 2
	readNote(t, "t-a", "chat-a", "what did I note about the plumber", plantedLine) // the oldest
	beginTurn("t-b", "chat-b", "go ahead")
	presenting(t, "t-b", withExcerpt(childRow("chat-b", "task", 7, "task", taskReport), taskReport))
	beginTurn("t-c", "chat-c", "go ahead")
	presenting(t, "t-c", withExcerpt(childRow("chat-c", "task", 7, "task", taskReport), taskReport))

	if readStores[SessionKey("chat-a")] == nil || ReadsUnchecked("t-a") {
		t.Fatalf("a presentation for a third session pushed out the session that counted a read (gap %v): a thread-only store should have gone", ReadsUnchecked("t-a"))
	}
	if readStores[SessionKey("chat-b")] != nil || readStores[SessionKey("chat-c")] == nil {
		t.Errorf("the thread-only store that went was not the older one: b=%v c=%v", readStores[SessionKey("chat-b")] != nil, readStores[SessionKey("chat-c")] != nil)
	}
	// And when every store counted a read, the oldest goes as it always did, and its session is in gap, never read as clean.
	readNote(t, "t-c2", "chat-c", "what did I note about the plumber", plantedLine)
	readNote(t, "t-d", "chat-d", "what did I note about the plumber", plantedLine)
	if readStores[SessionKey("chat-a")] != nil || !ReadsUnchecked("t-a") {
		t.Errorf("with only counted stores left the oldest should go and read as a gap: store=%v gap=%v", readStores[SessionKey("chat-a")] != nil, ReadsUnchecked("t-a"))
	}
}

func TestTheFutureBudgetOfAllSessionsEmptiesTheOldestOthersFuturePrintsAndNothingCounted(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	tickingClock(t)
	was := maxStoreFuturePrints
	t.Cleanup(func() { maxStoreFuturePrints = was })
	readNote(t, "t-a", "chat-a", "what did I note about the plumber", plantedLine)
	counted := readRecorded("t-a")
	maxStoreFuturePrints = 70
	var texts []string
	for i := 0; i < 3; i++ {
		session, trace := fmt.Sprintf("chat-%d", i), fmt.Sprintf("t-%d", i)
		beginTurn(trace, session, "go ahead")
		text := strings.TrimSpace(words(fmt.Sprintf("r%d", i), 30))
		texts = append(texts, text)
		presenting(t, trace, withExcerpt(childRow(session, "task", 7, "task", text), text))
	}
	total := 0
	for _, st := range readStores {
		total += len(st.future)
	}
	if total > maxStoreFuturePrints {
		t.Errorf("all sessions hold %d future prints over %d", total, maxStoreFuturePrints)
	}
	if len(readStores[SessionKey("chat-0")].future) != 0 || len(readStores[SessionKey("chat-2")].future) == 0 {
		t.Errorf("the budget did not empty the oldest other session's thread prints and keep the newest's")
	}
	if readRecorded("t-a") != counted || ReadsUnchecked("t-a") || ReadsUnchecked("t-0") {
		t.Errorf("the future budget moved a counted read or opened a gap")
	}
	// What it emptied comes back by itself: the next turn presents the thread again.
	beginTurn("t-9", "chat-0", "go ahead")
	presenting(t, "t-9", withExcerpt(childRow("chat-0", "task", 7, "task", texts[0]), texts[0]))
	if len(readStores[SessionKey("chat-0")].future) == 0 {
		t.Error("the thread's prints did not come back at the next presentation")
	}
}

// A COUNTED OVERFLOW DROPS A STORE THAT HOLDS COUNTED PRINTS, NEVER A THREAD-ONLY ONE: the store-wide budget counts counted prints alone, so dropping a store that
// holds only a thread's or a page's prints frees nothing, and the old loop wiped every one of them (a planted row's prints in every session, so a card was missed) before it reached
// the counted store that was the cause. The thread-only stores keep their own 2 MiB budget.
func TestACountedOverflowDropsTheOldestCountedStoreAndLeavesEveryThreadOnlyStoreAlone(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	tickingClock(t)
	was := maxStorePrints
	t.Cleanup(func() { maxStorePrints = was })
	readNote(t, "t-a", "chat-a", "what did I note about the plumber", plantedLine) // the oldest counted store
	counted := readRecorded("t-a")
	if counted == 0 {
		t.Fatal("the note kept no prints")
	}
	var held [3]int
	for i := range held {
		session, trace := fmt.Sprintf("chat-%d", i), fmt.Sprintf("t-%d", i)
		beginTurn(trace, session, "go ahead")
		text := strings.TrimSpace(words(fmt.Sprintf("r%d", i), 40))
		presenting(t, trace, withExcerpt(childRow(session, "task", 7, "task", text), text))
		held[i] = len(readStores[SessionKey(session)].future)
		if held[i] == 0 {
			t.Fatalf("session %s registered no future prints", session)
		}
	}
	maxStorePrints = counted + 5 // the second counted read takes the sessions together over it
	readNote(t, "t-e", "chat-e", "what did I note about the plumber", plantedLine)

	if readStores[SessionKey("chat-a")] != nil || !ReadsUnchecked("t-a") {
		t.Errorf("the oldest counted store was not the one dropped, or its session reads as clean: store=%v gap=%v", readStores[SessionKey("chat-a")] != nil, ReadsUnchecked("t-a"))
	}
	for i := range held {
		st := readStores[SessionKey(fmt.Sprintf("chat-%d", i))]
		if st == nil || len(st.future) != held[i] {
			t.Errorf("session chat-%d lost its thread prints to a counted overflow it is not counted in", i)
		}
	}
	if readStores[SessionKey("chat-e")] == nil || readRecorded("t-e") != counted {
		t.Errorf("the session being written lost its own prints: %d of %d", readRecorded("t-e"), counted)
	}
}

// When no other store holds counted prints there is nothing a counted overflow may drop: it stops and leaves the thread-only stores, and does not spin.
func TestACountedOverflowWithNothingElseCountedStopsAndDropsNothing(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	tickingClock(t)
	was := maxStorePrints
	t.Cleanup(func() { maxStorePrints = was })
	for i := 0; i < 2; i++ {
		session, trace := fmt.Sprintf("chat-%d", i), fmt.Sprintf("t-%d", i)
		beginTurn(trace, session, "go ahead")
		text := strings.TrimSpace(words(fmt.Sprintf("r%d", i), 40))
		presenting(t, trace, withExcerpt(childRow(session, "task", 7, "task", text), text))
	}
	maxStorePrints = 1
	done := make(chan struct{})
	go func() {
		defer close(done)
		readNote(t, "t-e", "chat-e", "what did I note about the plumber", plantedLine)
	}()
	select {
	case <-done:
	case <-time.After(10 * time.Second):
		t.Fatal("a counted overflow with no other counted store never returned")
	}
	for i := 0; i < 2; i++ {
		if readStores[SessionKey(fmt.Sprintf("chat-%d", i))] == nil {
			t.Errorf("thread-only session chat-%d was dropped", i)
		}
	}
}

// WHAT THE STORE BUDGET EMPTIES COMES BACK AT THE SESSION'S NEXT PRESENTATION, AND UNTIL THEN THE PLANTED ROW IS A MISSED CARD (docs/specs/read-leak.md, "Budgets"). The console presents
// the thread on every turn, and a registration is keyed by the digest of its words, so a session whose future prints went is registered again from scratch the next time it presents.
// This walls both halves: the window (a call in the turn that was emptied under asks nothing) and the repair (the next turn's call asks again).
func TestAnEmptiedSessionsPlantedRowIsAMissedCardUntilItsNextPresentationAndACardAfter(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	tickingClock(t)
	p := webPolicy(OutsideDecide)
	was := maxStoreFuturePrints
	t.Cleanup(func() { maxStoreFuturePrints = was })

	beginTurn("t-1", "chat-1", "go ahead")
	presenting(t, "t-1", forgedRow("t-0", 3, planted))
	wantAsk(t, "the planted row, before the budget", p.Authorize(memoryWrite("t-1", "w-0", planted)), "")

	maxStoreFuturePrints = len(readStores[SessionKey("chat-1")].future) + 10
	beginTurn("t-2", "chat-2", "go ahead")
	text := strings.TrimSpace(words("flood", 40))
	presenting(t, "t-2", withExcerpt(childRow("chat-2", "task", 7, "task", text), text))
	if len(readStores[SessionKey("chat-1")].future) != 0 {
		t.Fatal("the store budget did not empty the older session's future prints: the control is void")
	}
	wantNoOutsideAsk(t, "the planted row, in the turn that was emptied under", p.Authorize(memoryWrite("t-1", "w-1", planted)))

	beginTurn("t-3", "chat-1", "go ahead")
	presenting(t, "t-3", forgedRow("t-0", 3, planted))
	wantAsk(t, "the planted row, at the next turn", p.Authorize(memoryWrite("t-3", "w-2", planted)), "")
}
