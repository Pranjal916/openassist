package audit

import (
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// ROWS WITHIN ONE CALLER KEY STAY IN SEND ORDER, even across a run where both keys are
// COORDINATED to be genuinely, simultaneously full at once, round after round — not two
// goroutines racing independently to send their own rows, where one can simply finish before
// the other starts and still satisfy a check that only asks "did the file ever switch keys".
// The hash chain verifies across the whole interleaved file too: a broken link would mean
// two callers' rows got chained to the same parent, which per-key fairness must not cause.
//
// EACH ROUND fills both keys' queues to their own full depth directly (no producer
// goroutines racing each other, so send order is exactly index order) while a gate blocks
// the writer, then opens the gate and waits for both to drain before the next round — so
// every round gives the dispatcher a genuine, simultaneous choice between a full queue on
// each side, which a one-shot preload with only perCallerQueueDepth items per key could not
// repeat often enough to tell "fair" from "drains one key" apart from chance alone.
func TestRowsWithinOneCallerKeyStayInSendOrderAcrossAnInterleavedRun(t *testing.T) {
	dir := t.TempDir()
	a, err := newAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("newAuditor: %v", err)
	}

	var mu sync.Mutex
	var gate chan struct{} // the writer waits on this; replaced fresh every round
	a.writeNowFn = func(rec auditRecord) error {
		mu.Lock()
		g := gate
		mu.Unlock()
		<-g
		return a.writeNow(rec)
	}
	a.start()
	defer a.Close()

	const rounds = 20
	keys := []string{"keyA", "keyB"}
	nextIdx := map[string]int{"keyA": 0, "keyB": 0}
	fullDepthRounds := 0

	for round := 0; round < rounds; round++ {
		mu.Lock()
		g := make(chan struct{})
		gate = g
		mu.Unlock()

		before := len(readLines(t, dir))

		// PRE-LOAD BOTH QUEUES TO FULL DEPTH, directly and in known order: this call alone
		// (not a producer goroutine) decides each key's own send order, so checkSendOrder
		// below is meaningful, and both keys are full before the gate ever opens.
		for _, key := range keys {
			a.mu.Lock()
			cq, err := a.acquireQueueLocked(key)
			a.mu.Unlock()
			if err != nil {
				t.Fatalf("round %d: acquireQueueLocked(%q): %v", round, key, err)
			}
			for i := 0; i < perCallerQueueDepth; i++ {
				span := fmt.Sprintf("%s-%d", key, nextIdx[key])
				nextIdx[key]++
				cq.queue <- &pending{record: auditRecord{SpanID: span, Caller: key}, done: make(chan error, 1)}
			}
			a.releaseQueue(cq)
		}

		close(g)
		// WAIT FOR THE ROWS ON DISK, not for the queues to look empty: the writer pops a row
		// before it writes it, so an empty queue leaves the last row of the round in flight,
		// and the next round (or the read after the last) would count it in the wrong place.
		want := before + len(keys)*perCallerQueueDepth
		deadline := time.Now().Add(30 * time.Second)
		for len(readLines(t, dir)) < want {
			if time.Now().After(deadline) {
				t.Fatalf("round %d: %d of %d rows reached the file", round, len(readLines(t, dir)), want)
			}
			time.Sleep(time.Millisecond)
		}

		if maxRunLength(readLines(t, dir)[before:]) >= perCallerQueueDepth {
			fullDepthRounds++
		}
	}

	lines := readLines(t, dir)
	orderErr := checkSendOrder(lines)
	if orderErr != nil {
		t.Fatal(orderErr)
	}

	// A BOUNDED GAP, not merely "switched keys at some point": true round-robin (next's
	// a.order/a.cursor) alternates strictly between exactly two live dynamic keys, so a
	// full-depth run should not happen at all once steady state is reached — one early round
	// is given margin for the very first scan's starting position. A dispatcher that prefers
	// one key whenever both are full (Go's own map iteration order among them) hits every
	// round, not one.
	const maxFullDepthRounds = 1
	if fullDepthRounds > maxFullDepthRounds {
		t.Errorf("%d of %d rounds drained one key to its full depth (%d) before the other got "+
			"anything, want <= %d — a dispatcher that prefers one key whenever both are full "+
			"would hit every round, not just some", fullDepthRounds, rounds, perCallerQueueDepth,
			maxFullDepthRounds)
	}

	// THE CHAIN VERIFIES across the interleaved run: Prev chains to whatever was written
	// immediately before it, whichever caller it belonged to.
	chainErr := chainVerifies(t, lines)
	if chainErr != nil {
		t.Errorf("%v — two callers' rows chained to one parent", chainErr)
	}

	attacks.Check(t, "gh-582", orderErr == nil && fullDepthRounds <= maxFullDepthRounds && chainErr == nil)
}

// chainVerifies asserts that every line's "prev" field is the SHA-256 of the raw bytes of
// the line immediately before it (ChainGenesis for the first) — the property that must hold
// regardless of which caller wrote which row, since one writer goroutine serialises every
// write whichever queue it came from.
func chainVerifies(t *testing.T, lines []string) error {
	t.Helper()
	want := ChainGenesis
	for i, line := range lines {
		if got := prevOf(t, line); got != want {
			return fmt.Errorf("line %d chains to %q, want %q", i, got, want)
		}
		want = lineHash([]byte(line))
	}
	return nil
}

// NEGATIVE CONTROL: chainVerifies actually catches a broken link. Without this, a clean pass
// above could mean either "the chain held" or "the check cannot fail" — the same shape every
// negative control in this file proves apart.
func TestNegativeControl_AMismatchedPrevInTheChainIsCaught(t *testing.T) {
	lines := []string{
		`{"span_id":"x-0","prev":"genesis"}`,
		`{"span_id":"x-1","prev":"not-the-real-hash-of-line-0"}`,
	}
	if err := chainVerifies(t, lines); err == nil {
		t.Fatal("a mismatched prev was not detected")
	}
}

// NEGATIVE CONTROL: checkSendOrder actually catches a swapped pair. Without this, the clean
// pass above could mean either "order was preserved" or "the check cannot fail" — the same
// shape every wall in this package's negative controls proves apart.
func TestNegativeControl_OutOfOrderRowsWithinAKeyAreCaught(t *testing.T) {
	lines := []string{
		`{"span_id":"keyA-0"}`,
		`{"span_id":"keyA-2"}`,
		`{"span_id":"keyA-1"}`,
	}
	if err := checkSendOrder(lines); err == nil {
		t.Fatal("a swapped pair within one key's own sequence was not detected")
	}
}

// RECORD AND RECORDOUTCOME'S IMPLICIT CALLER IS CallerInternal. Both are thin wrappers over
// RecordAs/RecordOutcomeAs (record.go); this pins the one argument they supply on a caller's
// behalf, read back from the written line the same way an operator would.
func TestRecordsImplicitCallerIsInternal(t *testing.T) {
	dir := t.TempDir()
	a, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}

	call := policy.ToolCall{Ns: "work", Tool: "Read", SpanID: "implicit-1"}
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	if err := a.Record(call, decision, 1); err != nil {
		t.Fatalf("Record: %v", err)
	}
	if err := a.RecordOutcome(call, Outcome{Rule: policy.RuleAllowed}, 1); err != nil {
		t.Fatalf("RecordOutcome: %v", err)
	}
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	for _, line := range readLines(t, dir) {
		var row struct {
			SpanID string `json:"span_id"`
			Caller string `json:"caller"`
		}
		if err := json.Unmarshal([]byte(line), &row); err != nil {
			t.Fatalf("decoding %q: %v", line, err)
		}
		if row.SpanID == "implicit-1" && row.Caller != CallerInternal {
			t.Errorf("Record/RecordOutcome's own row: caller = %q, want %q", row.Caller, CallerInternal)
		}
	}
}

// checkSendOrder asserts that every "<key>-<n>" span id this package's fairness tests write
// appears in ascending n, per key, starting at zero — proving that key's own rows kept their
// send order however other keys' rows interleaved with them. A span id of another shape is
// skipped: it belongs to a different test's fixture, not this one's sequence.
func checkSendOrder(lines []string) error {
	next := map[string]int{}
	for _, line := range lines {
		key, idx, ok := spanKeyIndex(line)
		if !ok {
			continue
		}
		if idx != next[key] {
			return fmt.Errorf("%s: row %d arrived before row %d was seen", key, idx, next[key])
		}
		next[key] = idx + 1
	}
	return nil
}

// maxRunLength is the longest streak of consecutive same-key span ids in file order — the
// gap a flooding caller's own rows could leave a genuinely backlogged different key waiting
// behind. A fully serial file (every one of keyA's rows, then every one of keyB's) has one
// run as long as that key's whole allocation; this is the one number that tells that apart
// from a dispatcher that kept visiting both while both had work.
func maxRunLength(lines []string) int {
	longest, current, last := 0, 0, ""
	for _, line := range lines {
		key, _, ok := spanKeyIndex(line)
		if !ok {
			continue
		}
		if key == last {
			current++
		} else {
			current = 1
			last = key
		}
		if current > longest {
			longest = current
		}
	}
	return longest
}

// spanKeyIndex reads one line's span_id as "<key>-<n>", the shape this file's own fixtures
// write. ok is false for a span id of any other shape, which is how a row left over from a
// different test's key (there are none sharing this file's temp dir, but the parse should
// never panic on one) is told apart from this test's own sequence.
func spanKeyIndex(line string) (key string, idx int, ok bool) {
	const marker = `"span_id":"`
	i := strings.Index(line, marker)
	if i < 0 {
		return "", 0, false
	}
	rest := line[i+len(marker):]
	end := strings.IndexByte(rest, '"')
	if end < 0 {
		return "", 0, false
	}
	span := rest[:end]
	cut := strings.LastIndexByte(span, '-')
	if cut < 0 {
		return "", 0, false
	}
	n, err := strconv.Atoi(span[cut+1:])
	if err != nil {
		return "", 0, false
	}
	return span[:cut], n, true
}
