package policy

import (
	"crypto/sha256"
	"fmt"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// WHAT A SESSION READ, AS KEYED PRINTS (docs/specs/read-leak.md, "Prints"). A plugin, the notes and a shell return text; core posts
// it; the sentinel keeps keyed hashes of every run of words and drops the text. These walls are the store's own: that it keeps hashes
// and only hashes, that a link in a read makes no print, and that every bound drops a read and says so (gap) and never lets a flood of
// one read push out the others. The session half (`counted`, gap, Start clean, forks) is read_gap_test.go.

// readSession is a fresh taint scope with a session bound to a trace and the store's bounds at their real values.
func readSession(t *testing.T, trace, session string) {
	t.Helper()
	freshTaintScope(t)
	limits := [6]int{maxReadPrints, maxSessionPrints, maxStorePrints, maxReadStores, maxReadSpans, readOrdinals}
	t.Cleanup(func() {
		maxReadPrints, maxSessionPrints, maxStorePrints, maxReadStores, maxReadSpans, readOrdinals =
			limits[0], limits[1], limits[2], limits[3], limits[4], limits[5]
	})
	if session != "" {
		BindTraceSession(trace, session)
	}
}

// shrinkReads makes the bounds small enough to reach in a test, and puts them back. Only the bounds change, never the code that holds them.
func shrinkReads(t *testing.T, perRead, perSession, total, stores int) {
	t.Helper()
	was := [4]int{maxReadPrints, maxSessionPrints, maxStorePrints, maxReadStores}
	t.Cleanup(func() {
		maxReadPrints, maxSessionPrints, maxStorePrints, maxReadStores = was[0], was[1], was[2], was[3]
	})
	maxReadPrints, maxSessionPrints, maxStorePrints, maxReadStores = perRead, perSession, total, stores
}

// sawRead is a counted read the sentinel let through and recorded, as /authorize records it.
func sawRead(t *testing.T, trace, span, tool string, input map[string]any) {
	t.Helper()
	call := ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: tool, ToolInput: input}
	if !taintPolicy().RecordRead(call, Decision{Decision: DecisionAllow}) {
		t.Fatalf("%s: the read did not reach the ledger", tool)
	}
}

func sawBash(t *testing.T, trace, span string) {
	t.Helper()
	sawRead(t, trace, span, "bash", map[string]any{"command": "cat notes.md"})
}

// postShell is the text of a shell read, posted as core posts it.
func postShell(trace, span, text string) (int, error) {
	return RecordReadText(trace, ReadPost{Source: ReadSourceShell, Span: span, Text: text}, ReadWordsDefault)
}

// words is n+4 distinct words, so a read of it makes exactly n runs of five. Each word is one token and holds no digit, so none is a number or
// an ID (idValues): its index is spelt in letters (word).
func words(prefix string, n int) string {
	var b strings.Builder
	for i := 0; i < n+4; i++ {
		b.WriteString(word(prefix, i) + " ")
	}
	return b.String()
}

// word is the i-th word of words(prefix, …), and run the five of them from the i-th on: one run of five, as a query carries it.
func word(prefix string, i int) string {
	b := []byte(prefix)
	for k, v := 0, i; k < 4; k, v = k+1, v/26 {
		b = append(b, byte('a'+v%26))
	}
	return string(b)
}

func run(prefix string, i int) string {
	return strings.Join([]string{word(prefix, i), word(prefix, i+1), word(prefix, i+2), word(prefix, i+3), word(prefix, i+4)}, " ")
}

// carried reports whether a query carries a run of the session's reads, by the same lookup a sink makes.
func carried(trace, query string) bool {
	snap := readSnapshotOf(trace)
	hit := false
	readGrams(query, snap.words, false, func(class byte, gram []byte) bool {
		if len(ordinalsOf(snap.prints, printOf(class, gram))) > 0 {
			hit = true
		}
		return !hit
	})
	return hit
}

const warranty = "The fan warranty ends on 14 March 2028 and the receipt is in the blue folder"

// A READ IS KEPT AS HASHES ONLY. The key is made at boot and lives in this process: a print is not the unkeyed hash of its words, a
// second boot makes other prints of the same text, and the store holds a number for each run and no string of the read.
func TestAReadIsKeptAsHashesOnly(t *testing.T) {
	readSession(t, "r-1", "r-chat")
	sawBash(t, "r-1", "b1")
	added, err := postShell("r-1", "b1", warranty)
	if err != nil || added == 0 {
		t.Fatalf("the post kept %d prints (%v)", added, err)
	}
	st := readStores[SessionKey("r-chat")]
	if st == nil || len(st.prints) != added {
		t.Fatalf("the session holds %v, the post said %d", st, added)
	}

	// 1. Not the unkeyed hash: someone who knows the words cannot recompute a print without the process's key.
	for _, gram := range []string{"the fan warranty ends on", "fan warranty ends on 14"} {
		sum := sha256.Sum256(append([]byte{'r', 0}, gram...))
		plain := (uint64(sum[0])<<40 | uint64(sum[1])<<32 | uint64(sum[2])<<24 | uint64(sum[3])<<16 | uint64(sum[4])<<8 | uint64(sum[5])) << 16
		if len(ordinalsOf(st.prints, plain)) > 0 {
			t.Errorf("%q is kept as an unkeyed hash", gram)
		}
		if len(ordinalsOf(st.prints, printOf('r', []byte(gram)))) == 0 {
			t.Errorf("%q, a run of the read, is not found under the key", gram)
		}
	}
	// 2. A process with another key makes other prints of the same words.
	was := readKeyBytes
	readKeyBytes = append([]byte("another boot, another key......"), 0, 0)
	other := printOf('r', []byte("the fan warranty ends on"))
	readKeyBytes = was
	if len(ordinalsOf(st.prints, other)) > 0 {
		t.Error("a print survives a change of key, so it is not made under the boot key")
	}
	// 3. The 16 low bits are the read's ordinal and the rest is the hash; no string of the read is anywhere in the store.
	for _, p := range st.prints {
		if uint16(p) != 0 {
			t.Errorf("print %x names ordinal %d; the first read is 0", p, uint16(p))
		}
	}
	if !carried("r-1", "when the fan warranty ends on friday") || carried("r-1", "when does the warranty end") {
		t.Error("the lookup of a run of five words is not a lookup of five words in a row")
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A LINK IN A READ MAKES NO PRINT: fetching it is what a file's links are for. Its host and path tokens would otherwise be a run, and a
// run never spans the place a link was cut.
func TestAUrlInAReadMakesNoPrint(t *testing.T) {
	readSession(t, "u-1", "u-chat")
	sawBash(t, "u-1", "b1")
	text := "the coupon says see https://shop.example/refund-returned-within-21-days-of-check-out for the refund rule and the check out date is fixed"
	if _, err := postShell("u-1", "b1", text); err != nil {
		t.Fatal(err)
	}
	for _, query := range []string{
		"refund returned within 21 days of check out", // the link's own words
		"shop example refund returned within",
		"see for the refund rule",      // the words either side of the cut, joined across it
		"21 days of check out for the", // a run that would span the cut
		"https://shop.example/refund-returned-within-21-days-of-check-out",
	} {
		if carried("u-1", query) {
			t.Errorf("%q makes a print though it is only a link or the place a link was", query)
		}
	}
	for _, query := range []string{"for the refund rule and the check", "the coupon says see"} {
		if len(strings.Fields(query)) >= 5 && !carried("u-1", query) {
			t.Errorf("%q, plain words either side of the link, makes no print", query)
		}
	}
	// The control for the first half: the same words, bare, are a run.
	sawBash(t, "u-1", "b2")
	if _, err := postShell("u-1", "b2", "refund returned within 21 days of check out"); err != nil {
		t.Fatal(err)
	}
	if !carried("u-1", "refund returned within 21 days") {
		t.Error("the same words with no link around them make no print, so the check above proved nothing")
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// ONE BIG READ CANNOT PUSH OUT THE OTHERS: a read keeps at most maxReadPrints, the rest of it is unrecorded, and the session is in gap for
// it. Without the per-read bound this read would fill the session and the others would go with it.
func TestOneBigReadKeepsOtherReadsPrints(t *testing.T) {
	readSession(t, "big-1", "big-chat")
	shrinkReads(t, 50, 120, 10_000, 16)
	for i, text := range []string{words("small", 20), words("note", 15)} {
		span := fmt.Sprint("s", i)
		sawBash(t, "big-1", span)
		if _, err := postShell("big-1", span, text); err != nil {
			t.Fatal(err)
		}
	}
	sawBash(t, "big-1", "huge")
	added, err := postShell("big-1", "huge", words("huge", 5000))
	if err != nil || added != 50 {
		t.Fatalf("a read of 5000 runs kept %d prints (%v), want its 50", added, err)
	}
	if !ReadsUnchecked("big-1") {
		t.Error("a read left unrecorded did not open a gap")
	}
	for _, query := range []string{run("small", 3), run("note", 2)} {
		if !carried("big-1", query) {
			t.Errorf("an earlier, smaller read lost its prints to the big one: %q", query)
		}
	}
	if !carried("big-1", run("huge", 0)) {
		t.Error("the start of the big read is not kept")
	}
	if carried("big-1", run("huge", 4000)) {
		t.Error("the part of the big read past its bound is kept")
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// THE LARGEST READ GOES FIRST when a session is over its bound, not the oldest: the oldest read may be the one that matters.
func TestTheLargestReadGoesFirst(t *testing.T) {
	readSession(t, "lg-1", "lg-chat")
	shrinkReads(t, 60, 130, 10_000, 16)
	for i, n := range []int{10, 60, 40, 30} { // 140 in all: over by 10 once the fourth lands
		span := fmt.Sprint("r", i)
		sawBash(t, "lg-1", span)
		if _, err := postShell("lg-1", span, words(fmt.Sprintf("read%c", 'a'+i), n)); err != nil {
			t.Fatal(err)
		}
	}
	if !ReadsUnchecked("lg-1") {
		t.Error("an evicted read did not open a gap")
	}
	if carried("lg-1", run("readb", 10)) {
		t.Error("the largest read (60) was kept and something else went")
	}
	for i, n := range map[int]int{0: 10, 2: 40, 3: 30} {
		c := 'a' + i
		if !carried("lg-1", run(fmt.Sprintf("read%c", c), 3)) {
			t.Errorf("read %d (%d runs), not the largest, was evicted", i, n)
		}
	}
	if got := readRecorded("lg-1"); got != 80 {
		t.Errorf("the session holds %d prints after the eviction, want 10+40+30", got)
	}
}

// THE STORE STAYS INSIDE ITS BUDGET (docs/specs/read-leak.md, "Prints"): sessions past the store's bound lose the one touched longest ago, whole, and that session reads as
// counted with no prints, which is a gap; and no more sessions are kept than maxReadStores.
func TestTheStoreStaysInsideItsBudget(t *testing.T) {
	readSession(t, "", "")
	shrinkReads(t, 100, 100, 250, 3)
	at := time.Now()
	withClock(t, func() time.Time { at = at.Add(time.Second); return at })
	for i := 0; i < 5; i++ {
		trace, session := fmt.Sprint("sb-", i), fmt.Sprint("sb-chat-", i)
		BindTraceSession(trace, session)
		sawBash(t, trace, "b")
		if _, err := postShell(trace, "b", words(fmt.Sprintf("session%c", 'a'+i), 100)); err != nil {
			t.Fatal(err)
		}
		taintMu.Lock()
		total, stores := totalPrintsLocked(), len(readStores)
		taintMu.Unlock()
		if total > 250 || stores > 3 {
			t.Fatalf("after session %d the store holds %d prints in %d sessions; the bounds are 250 and 3", i, total, stores)
		}
	}
	if !ReadsUnchecked("sb-0") {
		t.Error("the session the store dropped is not in gap")
	}
	if ReadsUnchecked("sb-4") {
		t.Errorf("the newest session is in gap: %s", readSnapshotOf("sb-4").describe())
	}
	if carried("sb-0", run("sessiona", 0)) {
		t.Error("the dropped session still matches")
	}
}

// NO MORE SESSIONS ARE KEPT THAN THE BOUND, whatever they hold: a flood of small sessions is not a way to a store without a limit.
func TestNoMoreSessionsAreKeptThanTheBound(t *testing.T) {
	readSession(t, "", "")
	shrinkReads(t, 100, 100, 10_000, 3)
	at := time.Now()
	withClock(t, func() time.Time { at = at.Add(time.Second); return at })
	for i := 0; i < 6; i++ {
		trace := fmt.Sprint("ns-", i)
		BindTraceSession(trace, fmt.Sprint("ns-chat-", i))
		sawBash(t, trace, "b")
		if _, err := postShell(trace, "b", words("tiny", 5)); err != nil {
			t.Fatal(err)
		}
		taintMu.Lock()
		stores := len(readStores)
		taintMu.Unlock()
		if stores > 3 {
			t.Fatalf("after session %d the store keeps %d sessions; the bound is 3", i, stores)
		}
	}
	if !ReadsUnchecked("ns-0") || ReadsUnchecked("ns-5") {
		t.Error("the session that went is not in gap, or the newest is")
	}
}

// ONE READ'S CHUNKS SHARE AN ORDINAL: the span names the read, so a grant on a read is one grant however many posts it took.
func TestChunksShareAnOrdinal(t *testing.T) {
	readSession(t, "ch-1", "ch-chat")
	sawBash(t, "ch-1", "long")
	sawBash(t, "ch-1", "other")
	first, second := words("one", 30), words("two", 30)
	for _, post := range []struct{ span, text string }{{"long", first}, {"other", "an unrelated read of five words here"}, {"long", second}} {
		if _, err := postShell("ch-1", post.span, post.text); err != nil {
			t.Fatal(err)
		}
	}
	st := readStores[SessionKey("ch-chat")]
	if len(st.reads) != 2 {
		t.Fatalf("two reads made %d ordinals", len(st.reads))
	}
	one, two := ordinalsOf(st.prints, printOf('r', []byte(run("one", 3)))), ordinalsOf(st.prints, printOf('r', []byte(run("two", 3))))
	if len(one) != 1 || len(two) != 1 || one[0] != two[0] {
		t.Errorf("the two chunks of one read are ordinals %v and %v", one, two)
	}
	if st.reads[one[0]].n != 60 {
		t.Errorf("the read holds %d prints, want its two chunks' 60", st.reads[one[0]].n)
	}
}
