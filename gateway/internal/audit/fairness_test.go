package audit

import (
	"fmt"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// stallingAuditor builds an Auditor whose writer goroutine blocks on the returned channel
// the first time it is asked to write a row — so a test can deterministically hold the
// single dispatcher stuck on one row while it fills a caller's queue behind it, with no
// sleep and no race against a real disk. Closing the returned channel (safe to do more than
// once) lets every write proceed normally from then on, through the REAL writeNow, so a test
// that reads the file back after releasing sees every row that was queued.
func stallingAuditor(t *testing.T) (a *Auditor, dir string, releaseAll func()) {
	t.Helper()
	return stallingAuditorWith(t, testLimits, "stall")
}

// stallingAuditorWith is stallingAuditor under chosen limits, holding the writer on a row of
// stallKey (a reserved key leaves every dynamic slot free).
func stallingAuditorWith(t *testing.T, limits Limits, stallKey string) (a *Auditor, dir string, releaseAll func()) {
	t.Helper()
	dir = t.TempDir()
	a, err := newAuditor(dir, limits)
	if err != nil {
		t.Fatalf("newAuditor: %v", err)
	}
	release := make(chan struct{})
	entered := make(chan struct{}, 1)
	a.writeNowFn = func(rec auditRecord) error {
		select {
		case entered <- struct{}{}:
		default:
		}
		<-release
		return a.writeNow(rec)
	}
	a.start()

	var once sync.Once
	releaseAll = func() { once.Do(func() { close(release) }) }
	t.Cleanup(func() { releaseAll(); _ = a.Close() })

	// STALL IT NOW: one throwaway row, under its own key, so the single writer goroutine is
	// confirmed blocked inside writeNowFn before the caller touches any real caller's queue.
	go func() {
		_ = a.RecordAs(stallKey, policy.ToolCall{Ns: "work", Tool: "Read"},
			policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}, 1)
	}()
	<-entered
	return a, dir, releaseAll
}

// fillQueue sends exactly perCallerQueueDepth rows directly onto caller's own channel,
// bypassing enqueue's timer entirely: with the single writer confirmed stuck elsewhere
// (stallingAuditor), nothing is draining this queue, so every one of these sends succeeds
// immediately and the queue is left genuinely, deterministically full.
func fillQueue(t *testing.T, a *Auditor, caller string) {
	t.Helper()
	a.mu.Lock()
	cq, err := a.acquireQueueLocked(caller)
	a.mu.Unlock()
	if err != nil {
		t.Fatalf("acquireQueueLocked(%q): %v", caller, err)
	}
	for i := 0; i < a.limits.PerCallerQueueDepth; i++ {
		cq.queue <- &pending{record: auditRecord{SpanID: fmt.Sprintf("%s-fill-%d", caller, i)},
			done: make(chan error, 1)}
	}
	a.releaseQueue(cq)
}

// shortenRecordDeadline shortens a's own deadline, so nothing outlives the test to restore. Call it
// right after the auditor is built: the one throwaway row stallingAuditor sends has already read it.
func shortenRecordDeadline(a *Auditor) {
	a.recordDeadline = 200 * time.Millisecond
}

// settleRecordDeadline lifts the record deadline to a ceiling no loaded machine reaches, for the half of a
// test that waits on the writer's own signal. shortenRecordDeadline is for the half that asserts a refusal
// (a full queue answers at the deadline, so it must be short); the half after the sink resumes must not run
// on the same 200 ms: enqueue's one timer started when the row was sent, so a slow scheduler would spend it
// before the row reached the disk and a correct writer would be reported as refusing. The test's own
// deadline stays on a's instance only. Call it only when no refusal is pending.
const settledRecordDeadline = time.Minute

func settleRecordDeadline(a *Auditor) {
	a.recordDeadline = settledRecordDeadline
}

// queuedWithin polls, bounded by timeout, for caller's own queue to hold at least one
// buffered row — proof that RecordAs's SEND half succeeded on caller's own queue.
//
// POLLED RATHER THAN INFERRED FROM RecordAs's RETURN, deliberately: enqueue shares ONE
// deadline timer across both the send and the wait-for-write halves (writer.go), so with the
// sink stalled, RecordAs does not return either way — queued-and-waiting or never-queued —
// until that one timer fires or the sink resumes. Only this package's own internals (the
// caller table a wall is allowed to read directly) can tell the two apart before then.
func queuedWithin(t *testing.T, a *Auditor, caller string, timeout time.Duration) bool {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for {
		a.mu.Lock()
		cq, ok := a.callers[caller]
		queued := ok && len(cq.queue) > 0
		a.mu.Unlock()
		if queued {
			return true
		}
		if time.Now().After(deadline) {
			return false
		}
		time.Sleep(time.Millisecond)
	}
}

// ONE FLOODING CALLER IS REFUSED; EVERY OTHER CALLER IS NOT. Before fairness.go, every
// decision shared one 256-deep channel, so a caller issuing calls fast enough to keep it
// full made every OTHER caller's own send time out too — denial of service for whoever was
// not flooding.
func TestOneFloodingCallerIsRefusedAndOthersAreNot(t *testing.T) {
	a, _, releaseAll := stallingAuditor(t)
	shortenRecordDeadline(a)

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	fillQueue(t, a, "A")

	// A's OWN queue is now full, and the sink is still stuck: A's next row has nowhere to
	// go and must refuse within the deadline.
	aErr := a.RecordAs("A", policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1)
	if aErr != ErrAuditBacklog {
		t.Fatalf("a caller flooding its own queue: got %v, want ErrAuditBacklog", aErr)
	}

	// CALLER B IS UNAFFECTED. Its SEND lands on its own queue almost at once — polled
	// (queuedWithin), because A's queue being full must not make B's send wait for a slot
	// that does not exist on A's side. Its row is then WRITTEN once the stalled sink
	// resumes, not before — proof it went through the same single writer rather than some
	// separate, untested path.
	settleRecordDeadline(a) // A's refusal is asserted; B now waits on the writer, not on a clock
	bDone := make(chan error, 1)
	go func() {
		bDone <- a.RecordAs("B", policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1)
	}()
	if !queuedWithin(t, a, "B", a.recordDeadline/2) {
		t.Fatal("B's row was never queued on its own key while A's queue stayed full")
	}

	releaseAll()
	var bErr error
	select {
	case bErr = <-bDone:
		if bErr != nil {
			t.Fatalf("B's row was not written once the sink resumed: %v", bErr)
		}
	case <-time.After(settledRecordDeadline):
		t.Fatal("B's row was never written after the sink resumed")
	}

	attacks.Check(t, "gh-582", aErr == ErrAuditBacklog && bErr == nil)
}

// NEGATIVE CONTROL: B is not immune to its OWN flood. If every caller but the one flooding
// always succeeded unconditionally — a bug that would still pass the test above — B filling
// its own queue would prove it: the quota has to be real for every key, not a free pass
// handed to whichever key is not A.
func TestNegativeControl_FloodingCallerBTooIsRefused(t *testing.T) {
	a, _, _ := stallingAuditor(t)
	shortenRecordDeadline(a)

	fillQueue(t, a, "B")

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	if err := a.RecordAs("B", policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1); err != ErrAuditBacklog {
		t.Fatalf("B's own queue, filled to its own depth: got %v, want ErrAuditBacklog", err)
	}
}

// AN IDLE CALLER KEY LEAVES THE TABLE. One more distinct key than the table could ever hold
// at once if nothing were ever forgotten runs through the REAL writer, sequentially; every
// one must still succeed, and the table must be back down to just the reserved keys after
// each — proof that a completed, drained key is actually forgotten rather than accumulating
// until a later caller finds the table permanently full.
func TestAnIdleCallerKeyLeavesTheTable(t *testing.T) {
	dir := t.TempDir()
	a, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer a.Close()

	a.mu.Lock()
	baseline := len(a.callers)
	a.mu.Unlock()

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	// ONE MORE THAN COULD EVER FIT AT ONCE if idle keys were never evicted: if that many
	// succeed in a row, eviction happened in between every one of them.
	turns := maxLiveCallerKeys - baseline + 1
	holds := true
	for i := 0; i < turns; i++ {
		key := fmt.Sprintf("turn-%d", i)
		call := policy.ToolCall{Ns: "work", Tool: "Read", SpanID: key}
		if err := a.RecordAs(key, call, decision, 1); err != nil {
			t.Fatalf("turn %d (key %s): unexpected refusal: %v", i, key, err)
		}
		a.mu.Lock()
		n := len(a.callers)
		_, stillThere := a.callers[key]
		a.mu.Unlock()
		if stillThere {
			t.Errorf("turn %d: key %q is still in the table after its own row completed", i, key)
			holds = false
		}
		if n != baseline {
			t.Errorf("turn %d: the table has %d entries, want %d (just the reserved keys)",
				i, n, baseline)
			holds = false
		}
	}
	attacks.Check(t, "gh-582", holds)
}

// NEGATIVE CONTROL: a key with a send still in flight is NOT evicted. Without this, the wall
// above could pass for the wrong reason — a dispatcher that forgot every key the instant its
// queue went empty, attached sender or not, would also leave the table at baseline between
// turns, right up until it forgot a row somebody was still waiting on.
func TestNegativeControl_AKeyWithAPendingSendIsNotEvicted(t *testing.T) {
	// A STALL ON K's OWN ROW, DELIBERATELY NOT stallingAuditor's: that helper's placeholder
	// "stall" row occupies the single dispatcher goroutine BEFORE K's row is ever sent, so
	// K's row sits in its channel, un-dequeued, for the whole test — the empty-queue window
	// this guards never arrives. Stalling on K's own write instead makes the window
	// deterministic: once writeNowFn is entered, the dispatcher HAS dequeued K's only row
	// (so its queue reads empty) and is blocked inside the write, while K's sender is still
	// waiting on item.done — refs > 0 with an empty queue, exactly the moment an eviction
	// check keyed on an empty queue alone, with no regard for refs, would misjudge.
	dir := t.TempDir()
	a, err := newAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("newAuditor: %v", err)
	}
	release := make(chan struct{})
	entered := make(chan struct{}, 1)
	a.writeNowFn = func(auditRecord) error {
		select {
		case entered <- struct{}{}:
		default:
		}
		<-release
		return nil
	}
	a.start()
	var once sync.Once
	releaseAll := func() { once.Do(func() { close(release) }) }
	t.Cleanup(func() { releaseAll(); _ = a.Close() })

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	done := make(chan error, 1)
	go func() { done <- a.RecordAs("K", policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1) }()
	<-entered

	a.mu.Lock()
	_, present := a.callers["K"]
	a.mu.Unlock()
	if !present {
		t.Fatal("K was evicted while its send was still in flight")
	}

	releaseAll()
	if err := <-done; err != nil {
		t.Fatalf("K's row was not written once the sink resumed: %v", err)
	}
}

// THE CEILING REFUSES THE NEXT NEW CALLER, AND NEVER POOLS IT. Fill the table to every
// dynamic slot it has, one sender attached per distinct key; the next brand-new key must be
// refused immediately with ErrAuditCallersExhausted and must never get a queue of its own —
// pooling it anywhere would rebuild the same flood one level up, one caller's churn of brand-new keys
// refusing every other brand-new key.
func TestTheCeilingRefusesTheNextNewCallerAndNeverPoolsIt(t *testing.T) {
	// THE DEADLINE IS SETTLED, NOT SHORTENED: the over-ceiling refusal below is immediate
	// (acquireQueueLocked's error return, no timer involved), and draining dynamicCapacity real
	// rows through the REAL writeNow after releaseAll waits on the writer, not on the default 5 s: each sender's
	// one timer started when its row was sent, and on a loaded runner under -race the default 5 s
	// ran out before the sink had drained the queue ahead of it.
	a, _, releaseAll := stallingAuditor(t)
	settleRecordDeadline(a)

	a.mu.Lock()
	baseline := len(a.callers)
	a.mu.Unlock()
	dynamicCapacity := maxLiveCallerKeys - baseline

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	dones := make([]chan error, dynamicCapacity)
	for i := 0; i < dynamicCapacity; i++ {
		key := fmt.Sprintf("cap-%d", i)
		done := make(chan error, 1)
		dones[i] = done
		go func() { done <- a.RecordAs(key, policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1) }()
		// NEGATIVE CONTROL, embedded: every key up to and including the last one that fits
		// (dynamicCapacity-1 already attached, this the dynamicCapacity-th) is admitted
		// normally — the ceiling must not fire a slot early.
		if !queuedWithin(t, a, key, a.recordDeadline/2) {
			t.Fatalf("key %s was never queued while the table still had room", key)
		}
	}

	// THE TABLE IS FULL NOW. One more distinct key is refused — immediately, since nothing
	// was ever offered to wait on — and gets no queue anywhere.
	overKey := "cap-over"
	overErr := a.RecordAs(overKey, policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1)
	if overErr != ErrAuditCallersExhausted {
		t.Errorf("a brand-new key at the ceiling: got %v, want ErrAuditCallersExhausted", overErr)
	}
	a.mu.Lock()
	_, pooled := a.callers[overKey]
	a.mu.Unlock()
	if pooled {
		t.Error("the over-ceiling key got a queue of its own — it must never be pooled anywhere")
	}

	releaseAll()
	for _, done := range dones {
		if err := <-done; err != nil {
			t.Fatalf("an attached sender was refused after the sink resumed: %v", err)
		}
	}

	attacks.Check(t, "gh-582", overErr == ErrAuditCallersExhausted && !pooled)
}

// THE CALLER KEY IS NEVER A TRACE ID. `policy.ToolCall.TraceID` rides the request body, and
// a caller holding this gateway's standing bearer can assert any trace it likes
// (gateway/internal/server's bearerOrCapability) — so two requests presenting that one
// bearer, claiming two different traces, must land on the SAME queue: if a fresh trace
// claim bought a fresh quota, the flood this lane exists to stop would simply mint a new
// trace per call.
func TestTheCallerKeyIsNeverATraceID(t *testing.T) {
	a, _, _ := stallingAuditor(t)
	shortenRecordDeadline(a)

	fillQueue(t, a, CallerTrustedBearer)

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	firstTrace := policy.ToolCall{Ns: "work", Tool: "Read", TraceID: "trace-one"}
	secondTrace := policy.ToolCall{Ns: "work", Tool: "Read", TraceID: "trace-two-totally-different"}

	// Two sends over the standing bearer, two different claimed traces, launched while the
	// sink is stalled and the bearer's own queue is already full.
	done1 := make(chan error, 1)
	go func() { done1 <- a.RecordAs(CallerTrustedBearer, firstTrace, decision, 1) }()
	done2 := make(chan error, 1)
	go func() { done2 <- a.RecordAs(CallerTrustedBearer, secondTrace, decision, 1) }()

	// NEITHER TRACE ID EVER GETS ITS OWN QUEUE. Polled rather than inferred from RecordAs's
	// own return — see queuedWithin — because a queue keyed by trace_id would ALSO still
	// return ErrAuditBacklog here (the sink is stalled, so even an uncontended queue's own
	// row cannot be WRITTEN in time), making the return value alone unable to tell "shares
	// the bearer's backlog" apart from "got its own queue, which then timed out waiting on
	// the stalled sink for an unrelated reason." A queue actually minted under the trace id
	// is the one thing a correct implementation must never produce.
	if queuedWithin(t, a, firstTrace.TraceID, a.recordDeadline/4) {
		t.Fatal("a queue appeared keyed by the first trace id, not the authenticated caller")
	}
	if queuedWithin(t, a, secondTrace.TraceID, a.recordDeadline/4) {
		t.Fatal("a queue appeared keyed by the second trace id, not the authenticated caller")
	}

	// NEITHER IS RELEASED EARLY: the sink stays stalled for both calls' whole deadline, so
	// both must exhaust it and back off on their own — releasing early here would let a
	// wrongly-keyed call's fresh, uncontended queue drain through anyway, the same way
	// wall 1 could not tell a queued-and-waiting row from one never queued at all from
	// timing alone.
	err1 := <-done1
	err2 := <-done2
	if err1 != ErrAuditBacklog {
		t.Fatalf("the trusted bearer's queue, already filled: got %v, want ErrAuditBacklog", err1)
	}
	if err2 != ErrAuditBacklog {
		t.Fatalf("a different trace id under the same standing bearer: got %v, want "+
			"ErrAuditBacklog — the queue is the bearer's, never the trace's", err2)
	}

	attacks.Check(t, "gh-582", err1 == ErrAuditBacklog && err2 == ErrAuditBacklog)
}

// NEGATIVE CONTROL: a genuinely different caller key is NOT backed up by the trusted
// bearer's own backlog. Proves the keying actually separates callers at all — without this,
// "two traces share a queue" above would be true for the trivial and wrong reason that
// EVERYTHING shares one queue.
func TestNegativeControl_ADifferentCallerKeyIsUnaffectedByTheBearersBacklog(t *testing.T) {
	a, _, releaseAll := stallingAuditor(t)
	shortenRecordDeadline(a)

	fillQueue(t, a, CallerTrustedBearer)

	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	capKey := CallerKeyForRoot("a-live-root-trace")
	settleRecordDeadline(a) // the bearer's backlog is set; the capability's row now waits on the writer, not on a clock
	capDone := make(chan error, 1)
	go func() {
		capDone <- a.RecordAs(capKey, policy.ToolCall{Ns: "work", Tool: "Read"}, decision, 1)
	}()
	if !queuedWithin(t, a, capKey, a.recordDeadline/2) {
		t.Fatal("the capability's row was never queued on its own key while the bearer's " +
			"queue stayed full")
	}

	releaseAll()
	select {
	case err := <-capDone:
		if err != nil {
			t.Fatalf("the capability's row was not written once the sink resumed: %v", err)
		}
	case <-time.After(settledRecordDeadline):
		t.Fatal("the capability's row was never written after the sink resumed")
	}
}

// THE POLICY'S NUMBERS ARE THE ONES THE QUEUES RUN ON. Every other fairness wall is written
// against the shipped 64 and 4, so a literal 64 and 4 in the code would pass them all; this
// one runs under 5 and 2 and checks both bounds bite exactly there, for a dynamic key and
// for a reserved one.
func TestTheQueuesRunOnTheLimitsTheyAreGiven(t *testing.T) {
	lim := Limits{MaxLiveCallerKeys: 5, PerCallerQueueDepth: 2}
	// The writer is held on a RESERVED key's row, so both dynamic slots (5 - 3) are free.
	a, _, releaseAll := stallingAuditorWith(t, lim, CallerInternal)
	shortenRecordDeadline(a)
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	call := policy.ToolCall{Ns: "work", Tool: "Read"}

	holds := true
	fillQueue(t, a, "k1")
	fillQueue(t, a, "k2")
	// The ceiling: a third distinct dynamic key is refused, never pooled.
	if err := a.RecordAs("k3", call, decision, 1); err != ErrAuditCallersExhausted {
		t.Errorf("a third dynamic key under a ceiling of 5: got %v, want ErrAuditCallersExhausted", err)
		holds = false
	}
	// The depth, dynamic: k1 holds exactly 2 rows, so its next one is refused as a backlog.
	if err := a.RecordAs("k1", call, decision, 1); err != ErrAuditBacklog {
		t.Errorf("a third row for a key at depth 2: got %v, want ErrAuditBacklog", err)
		holds = false
	}
	// The depth, reserved: the same bound applies to a reserved key's queue.
	fillQueue(t, a, CallerAnonymous)
	if err := a.RecordAs(CallerAnonymous, call, decision, 1); err != ErrAuditBacklog {
		t.Errorf("a third row for a reserved key at depth 2: got %v, want ErrAuditBacklog", err)
		holds = false
	}
	releaseAll()
	attacks.Check(t, "gh-582", holds)
}
