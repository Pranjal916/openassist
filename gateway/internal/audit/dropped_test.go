package audit

import (
	"encoding/json"
	"fmt"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/policy"
)

// A FACT ROW THAT NEVER REACHES THE QUEUE LEAVES A MARK IN THE CHAIN. RecordFactFor and the
// outcome rows return an error their callers log and carry on from, so a caller that keeps its own
// queue full past the record deadline could keep its refusals out of the log with nothing in the
// hash chain to show the gap. The count of what was dropped is written as one `audit-dropped` row
// once the rows that were queued ahead of the first drop have been taken, never once the queue is
// empty: a caller with a sender always waiting keeps it from ever being empty.

// wantDroppedTool is the tool name the dropped-rows note carries.
const wantDroppedTool = "audit-dropped"

// floodedCaller holds the writer on a placeholder row, fills caller's queue to its depth and
// shortens the record deadline, so that caller's next row has nowhere to go. Nothing here waits on a
// clock: the queue is full and the writer is held until release, so the deadline is the only thing
// that can end a send, whatever its length.
func floodedCaller(t *testing.T, caller string) (a *Auditor, dir string, release func()) {
	t.Helper()
	a, dir, release = stallingAuditor(t)
	fillQueue(t, a, caller)
	a.recordDeadline = time.Millisecond
	return a, dir, release
}

// awaitSenderAttached returns once a sender holds caller's queue (enqueue takes the reference before
// it blocks), so a test releases the writer only with that sender in place. The ceiling is only a
// way to fail, not something the test measures.
func awaitSenderAttached(t *testing.T, a *Auditor, caller string) {
	t.Helper()
	limit := time.Now().Add(settledRecordDeadline)
	for {
		a.mu.Lock()
		cq := a.callers[caller]
		attached := cq != nil && cq.refs > 0
		a.mu.Unlock()
		if attached {
			return
		}
		if time.Now().After(limit) {
			t.Fatalf("no sender ever attached to %q's queue", caller)
		}
		runtime.Gosched()
	}
}

type ledgerRow map[string]any

func (r ledgerRow) str(key string) string { s, _ := r[key].(string); return s }

func ledgerRows(t *testing.T, dir string) []ledgerRow {
	t.Helper()
	var rows []ledgerRow
	for _, line := range readLines(t, dir) {
		var row ledgerRow
		if err := json.Unmarshal([]byte(line), &row); err != nil {
			t.Fatalf("an audit line is not JSON: %v\n%s", err, line)
		}
		rows = append(rows, row)
	}
	return rows
}

// indexOf is where the first row satisfying match sits, or -1.
func indexOf(rows []ledgerRow, match func(ledgerRow) bool) int {
	for i, r := range rows {
		if match(r) {
			return i
		}
	}
	return -1
}

func droppedNotes(rows []ledgerRow) (at []int) {
	for i, r := range rows {
		if r.str("tool") == wantDroppedTool {
			at = append(at, i)
		}
	}
	return at
}

func assertChainUnbroken(t *testing.T, dir string) {
	t.Helper()
	prev := ChainGenesis
	for i, line := range readLines(t, dir) {
		if got := prevOf(t, line); got != prev {
			t.Fatalf("line %d names %q as its parent, want %q: the chain is broken", i+1, got, prev)
		}
		prev = lineHash([]byte(line))
	}
}

var (
	allowDecision = policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	denyDecision  = policy.Decision{Decision: policy.DecisionDeny, Rule: policy.RuleToolDenied}
)

func readCall(span string) policy.ToolCall {
	return policy.ToolCall{SpanID: span, Ns: "work", Tool: "Read"}
}

// THE DROP IS VISIBLE, WITH THE RIGHT COUNT, WITHOUT THE FLOODER'S QUEUE EVER EMPTYING. Two refusal
// rows and one outcome row cannot be queued behind a full queue; a decision row cannot either, but
// its caller is refused and told, so it is not a gap and is not counted.
//
// A sender stays blocked on the flooder's full queue until the writer is released: a receive hands
// its row the freed slot, so the queue holds its full depth until that row is the last one taken. The
// note must not wait for the queue to be empty, which a caller that always has a request in flight
// never allows (and a reserved key never ends): it follows the rows that were queued ahead of the
// first drop.
func TestFactRowsDroppedFromAFloodedQueueSurfaceAsOneAuditDroppedRow(t *testing.T) {
	for name, flooder := range map[string]string{
		"a capability's key": CallerKeyForRoot("the-flooder"),
		"a reserved key":     CallerAnonymous,
	} {
		t.Run(name, func(t *testing.T) {
			a, dir, release := floodedCaller(t, flooder)
			who := Attribution{CallerKey: flooder}

			for i := 0; i < 2; i++ {
				if err := a.RecordFactFor(who, readCall(fmt.Sprintf("refusal-%d", i)), denyDecision, 1); err != ErrAuditBacklog {
					t.Fatalf("refusal row %d into a full queue: got %v, want ErrAuditBacklog", i, err)
				}
			}
			if err := a.RecordOutcomeFor(who, readCall("outcome"), Outcome{}, 1); err != ErrAuditBacklog {
				t.Fatalf("an outcome row into a full queue: got %v, want ErrAuditBacklog", err)
			}
			if err := a.RecordFor(who, readCall("decision"), allowDecision, 1); err != ErrAuditBacklog {
				t.Fatalf("a decision row into a full queue: got %v, want ErrAuditBacklog", err)
			}

			// The blocked sender queues behind the rows that were there when the first row was
			// dropped, so its row is the last of the flooder's the writer takes. It returns once that
			// row is on disk, and the note is on disk before then or never.
			settleRecordDeadline(a)
			blocked := make(chan error, 1)
			go func() { blocked <- a.RecordFactFor(who, readCall("blocked"), allowDecision, 1) }()
			awaitSenderAttached(t, a, flooder)
			release()
			select {
			case err := <-blocked:
				if err != nil {
					t.Fatalf("the blocked sender's row once the writer resumed: %v", err)
				}
			case <-time.After(settledRecordDeadline):
				t.Fatal("the blocked sender's row was never written after the writer resumed")
			}

			rows := ledgerRows(t, dir)
			notes := droppedNotes(rows)
			if len(notes) != 1 {
				t.Fatalf("the chain holds %d %s rows after 3 fact rows were dropped, want exactly 1:\n%s",
					len(notes), wantDroppedTool, strings.Join(readLines(t, dir), "\n"))
			}
			note := rows[notes[0]]
			if note.str("caller") != flooder {
				t.Errorf("the note names caller %q, want the flooder %q", note.str("caller"), flooder)
			}
			// The count, then the first and last drop's ts_ms, so a reader can place the gap by time.
			count, first, last := droppedNumbers(t, note.str("reason"))
			if count != 3 || first <= 0 || first > last {
				t.Errorf("the note's reason %q: count %d, first %d, last %d; want 3 rows and 0 < first <= last",
					note.str("reason"), count, first, last)
			}

			for i := 0; i < perCallerQueueDepth; i++ {
				span := fmt.Sprintf("%s-fill-%d", flooder, i)
				if at := indexOf(rows, func(r ledgerRow) bool { return r.str("span_id") == span }); at < 0 || at > notes[0] {
					t.Errorf("queued row %q is at %d and the note at %d: the note must follow the rows queued ahead of the first drop",
						span, at, notes[0])
				}
			}
			if at := indexOf(rows, func(r ledgerRow) bool { return r.str("span_id") == "blocked" }); at < notes[0] {
				t.Errorf("the blocked sender's row is at %d, ahead of the note at %d: the note waited for the flooder's queue to empty",
					at, notes[0])
			}
			assertChainUnbroken(t, dir)
		})
	}
}

// droppedNumbers reads the three numbers a note's reason carries, in order: how many rows were
// dropped, and the ts_ms of the first and the last.
func droppedNumbers(t *testing.T, reason string) (count int, first, last int64) {
	t.Helper()
	nums := regexp.MustCompile(`\d+`).FindAllString(reason, -1)
	if len(nums) < 3 {
		t.Errorf("the note's reason %q should carry the count and the first and last drop's ts_ms", reason)
		return 0, 0, 0
	}
	count, _ = strconv.Atoi(nums[0])
	first, _ = strconv.ParseInt(nums[1], 10, 64)
	last, _ = strconv.ParseInt(nums[2], 10, 64)
	return count, first, last
}

// A SHUTDOWN BETWEEN THE DROP AND THE NEXT WRITE DOES NOT ERASE IT.
func TestADropIsStillWrittenWhenTheAuditorIsClosedBeforeAnotherRow(t *testing.T) {
	a, dir, release := floodedCaller(t, CallerKeyForRoot("the-flooder"))
	who := Attribution{CallerKey: CallerKeyForRoot("the-flooder")}
	for i := 0; i < 2; i++ {
		if err := a.RecordFactFor(who, readCall(fmt.Sprintf("refusal-%d", i)), denyDecision, 1); err != ErrAuditBacklog {
			t.Fatalf("refusal row %d into a full queue: got %v, want ErrAuditBacklog", i, err)
		}
	}
	release()
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	rows := ledgerRows(t, dir)
	notes := droppedNotes(rows)
	if len(notes) != 1 {
		t.Fatalf("after Close the chain holds %d %s rows for 2 dropped fact rows, want 1:\n%s",
			len(notes), wantDroppedTool, strings.Join(readLines(t, dir), "\n"))
	}
	if count, _, _ := droppedNumbers(t, rows[notes[0]].str("reason")); count != 2 {
		t.Errorf("the note's reason %q should open with the count 2", rows[notes[0]].str("reason"))
	}
	assertChainUnbroken(t, dir)
}

// A DROP COUNTED AFTER THE QUEUE HAS ALREADY EMPTIED IS NOT LEFT WAITING FOR ANOTHER CALLER'S ROW.
// The deadline can expire in the same instant the writer takes the last queued row, so the count
// can arrive when nothing is left to drain.
func TestADropCountedOnAnEmptyQueueIsWrittenWithoutAnotherRow(t *testing.T) {
	a, err := newAuditor(t.TempDir(), testLimits)
	if err != nil {
		t.Fatalf("newAuditor: %v", err)
	}
	wrote := make(chan auditRecord, 4)
	a.writeNowFn = func(rec auditRecord) error {
		err := a.writeNow(rec)
		wrote <- rec
		return err
	}
	a.start()
	t.Cleanup(func() { _ = a.Close() })

	caller := CallerKeyForRoot("a-caller-with-nothing-queued")
	a.noteDropped(caller, "", 0)
	select {
	case rec := <-wrote:
		var count int
		if _, err := fmt.Sscanf(rec.Reason, "%d", &count); rec.Tool != droppedTool || rec.Caller != caller || err != nil || count != 1 {
			t.Fatalf("the first row written is %+v (parse error %v), want the audit-dropped row for %q with a count of 1", rec, err, caller)
		}
	case <-time.After(settledRecordDeadline):
		t.Fatal("no row was written: the count waits for another caller's row")
	}
}

// NEGATIVE CONTROL: a log that dropped nothing carries no note, whatever mix of rows it was handed
// and however its queues are used, so the count is not something every drain writes.
func TestNoRowIsDroppedAndNoAuditDroppedRowIsWritten(t *testing.T) {
	dir := t.TempDir()
	a, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	who := Attribution{CallerKey: CallerKeyForRoot("a-quiet-caller")}
	if err := a.RecordFor(who, readCall("decision"), allowDecision, 1); err != nil {
		t.Fatalf("decision: %v", err)
	}
	if err := a.RecordFactFor(who, readCall("refusal"), denyDecision, 1); err != nil {
		t.Fatalf("fact: %v", err)
	}
	if err := a.RecordOutcomeFor(who, readCall("outcome"), Outcome{}, 1); err != nil {
		t.Fatalf("outcome: %v", err)
	}
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	rows := ledgerRows(t, dir)
	if len(rows) != 3 || len(droppedNotes(rows)) != 0 {
		t.Fatalf("3 rows were written and none dropped, got %d rows, %d notes:\n%s",
			len(rows), len(droppedNotes(rows)), strings.Join(readLines(t, dir), "\n"))
	}
}

// THE DROP ROW NAMES WHOSE ROWS WERE LOST. `caller` is a queue key (a hash of a capability's root,
// or a reserved name), so on its own it cannot say which service or job flooded its queue; the
// principal the dropped rows carried does.
func TestTheDropRowCarriesThePrincipalOfTheRowsItCounts(t *testing.T) {
	flooder := CallerKeyForRoot("the-flooder")
	a, dir, release := floodedCaller(t, flooder)
	who := Attribution{CallerKey: flooder, Principal: "svc:flooder"}
	if err := a.RecordFactFor(who, readCall("refusal"), denyDecision, 1); err != ErrAuditBacklog {
		t.Fatalf("a refusal row into a full queue: got %v, want ErrAuditBacklog", err)
	}
	release()
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	rows := ledgerRows(t, dir)
	notes := droppedNotes(rows)
	if len(notes) != 1 {
		t.Fatalf("the chain holds %d %s rows, want 1:\n%s", len(notes), wantDroppedTool,
			strings.Join(readLines(t, dir), "\n"))
	}
	if got := rows[notes[0]].str("principal"); got != "svc:flooder" {
		t.Errorf("the note names principal %q, want %q: the analyst cannot say whose rows were lost",
			got, "svc:flooder")
	}
}

// A FACT ROW REFUSED FOR WANT OF A CALLER SLOT LEAVES A MARK TOO. A brand-new key meeting a full
// caller table gets ErrAuditCallersExhausted and no queue, so noteDropped never saw it and the
// chain showed no gap. A decision row refused the same way is not a gap (its caller is told and
// refuses the call), so it is not counted. The count is one row for all such callers: the table
// being full means these keys cannot each be given a slot of their own.
func TestFactRowsRefusedByAFullCallerTableAreCounted(t *testing.T) {
	lim := Limits{MaxLiveCallerKeys: 5, PerCallerQueueDepth: 2}
	a, dir, releaseAll := stallingAuditorWith(t, lim, CallerInternal)
	shortenRecordDeadline(a)
	fillQueue(t, a, "k1")
	fillQueue(t, a, "k2")

	for _, key := range []string{"k3", "k4"} {
		if err := a.RecordFactFor(Attribution{CallerKey: key, Principal: "svc:" + key}, readCall("fact-"+key), denyDecision, 1); err != ErrAuditCallersExhausted {
			t.Fatalf("a fact row from new key %s at the ceiling: got %v, want ErrAuditCallersExhausted", key, err)
		}
	}
	if err := a.RecordFor(Attribution{CallerKey: "k5"}, readCall("decision"), allowDecision, 1); err != ErrAuditCallersExhausted {
		t.Fatalf("a decision row from a new key at the ceiling: got %v, want ErrAuditCallersExhausted", err)
	}
	releaseAll()
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	rows := ledgerRows(t, dir)
	notes := droppedNotes(rows)
	if len(notes) != 1 {
		t.Fatalf("the chain holds %d %s rows for 2 refused fact rows, want 1:\n%s", len(notes),
			wantDroppedTool, strings.Join(readLines(t, dir), "\n"))
	}
	reason := rows[notes[0]].str("reason")
	if count, first, last := droppedNumbers(t, reason); count != 2 || first <= 0 || first > last {
		t.Errorf("the note's reason %q: count %d, first %d, last %d; want 2 rows (the decision row is not counted)",
			reason, count, first, last)
	}
	if !strings.Contains(reason, "caller table") {
		t.Errorf("the note's reason %q should say the live-caller table was full", reason)
	}
	assertChainUnbroken(t, dir)
}

// A FLOOD OF FACT ROWS REFUSED FOR WANT OF A CALLER SLOT DOES NOT STARVE A RESERVED CALLER. The one
// note that counts them takes its turn behind the queues and at most once an interval: made due at
// once, ahead of every queue, a stream of refusals kept the single writer on notes alone and every
// decision queued behind it timed out (what the fairness wall exists to prevent). The count
// coalesces, so a later note loses nothing.
func TestAFloodOfRefusedFactRowsDoesNotStarveAReservedCaller(t *testing.T) {
	lim := Limits{MaxLiveCallerKeys: 5, PerCallerQueueDepth: 2}
	dir := t.TempDir()
	a, err := newAuditor(dir, lim)
	if err != nil {
		t.Fatalf("newAuditor: %v", err)
	}
	const every = 100 * time.Millisecond
	a.refusedEvery = every
	// A sink that takes a little while per row, as a disk does, so a refusal can land during a write.
	a.writeNowFn = func(rec auditRecord) error {
		time.Sleep(2 * time.Millisecond)
		return a.writeNow(rec)
	}
	a.recordDeadline = 3 * time.Second
	a.start()
	t.Cleanup(func() { _ = a.Close() })

	// Both dynamic slots are held for good, so every other key is refused.
	a.mu.Lock()
	for _, key := range []string{"k1", "k2"} {
		if _, err := a.acquireQueueLocked(key); err != nil {
			a.mu.Unlock()
			t.Fatalf("holding %s: %v", key, err)
		}
	}
	a.mu.Unlock()

	begin := time.Now()
	stop := make(chan struct{})
	var flood sync.WaitGroup
	stopFlood := sync.OnceFunc(func() { close(stop); flood.Wait() })
	t.Cleanup(stopFlood)
	for g := 0; g < 4; g++ {
		flood.Add(1)
		go func() {
			defer flood.Done()
			for i := 0; ; i++ {
				select {
				case <-stop:
					return
				default:
				}
				who := Attribution{CallerKey: fmt.Sprintf("flood-%d-%d", g, i)}
				if err := a.RecordFactFor(who, readCall("flood"), denyDecision, 1); err != ErrAuditCallersExhausted {
					t.Errorf("a fact row from an unslotted key: got %v, want ErrAuditCallersExhausted", err)
					return
				}
			}
		}()
	}

	for i := 0; i < 5; i++ {
		if err := a.RecordFor(Attribution{CallerKey: CallerInternal}, readCall(fmt.Sprintf("decision-%d", i)), allowDecision, 1); err != nil {
			t.Fatalf("decision %d of the reserved internal caller during the flood: %v: the notes took the writer", i, err)
		}
	}
	stopFlood()
	elapsed := time.Since(begin)
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	// The notes are a few, one per interval, not one per refusal: the chain does not grow with the flood.
	notes := len(droppedNotes(ledgerRows(t, dir)))
	if limit := int(elapsed/every) + 2; notes < 1 || notes > limit {
		t.Errorf("%d audit-dropped rows over a %s flood at one per %s, want 1 to %d", notes, elapsed, every, limit)
	}
}
