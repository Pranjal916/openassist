package policy

import (
	"strconv"
	"sync"
	"testing"
	"time"
)

// The taint ledger's sweep, split out of taint_test.go along a seam: that file pins what taints a trace and what a tainted trace asks
// about; this one pins the sweep's own concurrency and its bound.

// TestEveryStaleTraceIsSweptWithinTheStatedBound pins the sweep's own progress guarantee,
// which Copilot's nit on the first round made a required fix once it reached the PR: the
// earlier batched sweep bounded the WORK one insert did, never the WAIT any one trace faced,
// since Go's own randomised map iteration gives no round-robin guarantee over which traces
// that work lands on. `taintOrder` (taint.go) is a real FIFO now, so with N stale traces
// queued, the stated bound — ceil(N/taintSweepBatch) further inserts — is exact rather than
// an expectation. N is deliberately many batches, not just more than one: a handful of traces
// was not enough to make the OLD random-batch sweep miss any within this same bound (Go's map
// iteration tends to cover a small map in one pass), so this is sized to the point where only
// a real round-robin clears every one of them on schedule.
func TestEveryStaleTraceIsSweptWithinTheStatedBound(t *testing.T) {
	freshTaintScope(t)
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })

	const n = taintSweepBatch*50 + 3 // many batches' worth, and not a multiple of one
	for i := 0; i < n; i++ {
		recordTaint("t-stale-"+strconv.Itoa(i), "bash", "", "")
	}

	withClock(t, func() time.Time { return t0.Add(TaintTTL() + time.Minute) })

	bound := (n + taintSweepBatch - 1) / taintSweepBatch // ceil(n / taintSweepBatch)
	for i := 0; i < bound; i++ {
		recordTaint("t-unrelated-"+strconv.Itoa(i), "bash", "", "")
	}

	for i := 0; i < n; i++ {
		if _, ok := taint["t-stale-"+strconv.Itoa(i)]; ok {
			t.Errorf("trace %d of %d is still in the taint map after the stated bound of %d "+
				"further inserts (batch %d) — the sweep is not reaching every queued trace",
				i, n, bound, taintSweepBatch)
		}
	}
}

// TestConcurrentRecordTaintAndReadsDoNotRace pins the data race Copilot found: `liveEntries`
// used to hand back a slice that ALIASES `taint[trace]`'s own backing array after `taintMu`
// was released, while `pruneExpired` filters every trace it touches — the one being read AND
// whatever `sweepLocked` revisits — IN PLACE. A reader outside the lock, still iterating the
// slice `taintedSources`/`firstTaintAt` gave it, raced a later `recordTaint` on the same trace
// compacting that same array. Run under `-race`: many traces churn concurrently so
// `sweepLocked`'s round-robin keeps revisiting the one trace a second goroutine keeps reading,
// which is what makes this hit rather than merely exist.
func TestConcurrentRecordTaintAndReadsDoNotRace(t *testing.T) {
	freshTaintScope(t)
	const trace = "t-race"
	const otherTraces = 2 * taintSweepBatch

	var wg sync.WaitGroup
	stop := make(chan struct{})

	wg.Add(1)
	go func() {
		defer wg.Done()
		i := 0
		for {
			select {
			case <-stop:
				return
			default:
			}
			recordTaint(trace, "bash", "", "")
			// CHURN ENOUGH OTHER TRACES that sweepLocked's round-robin keeps cycling back to
			// `trace` while the reader below is mid-iteration — the collision is the point.
			recordTaint("t-other-"+strconv.Itoa(i%otherTraces), "bash", "", "")
			i++
		}
	}()

	wg.Add(1)
	go func() {
		defer wg.Done()
		for {
			select {
			case <-stop:
				return
			default:
			}
			for _, s := range taintedSources(trace) {
				_ = len(s) // touch what the slice actually holds, not just its header
			}
			firstTaintAt(trace)
		}
	}()

	time.Sleep(100 * time.Millisecond)
	close(stop)
	wg.Wait()
}
