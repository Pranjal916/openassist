package audit

import (
	"bytes"
	"encoding/json"
	"fmt"
	"log"
	"sync/atomic"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

// The durable half of the trade: actions that stay inside this machine flow without a tap, and
// what replaces the tap is this log, which only holds while every row is actually written.
//
// A dropped audit line is a denied execution. Every queue is bounded and the send blocks; a
// `select` with a `default:` drop branch is the shape never to write here, because a dropped row
// is indistinguishable from a call that never happened. If the writer cannot keep up,
// authorisation slows; past the deadline the decision is refused. Both are the safe direction,
// since no record means no trade. The queue is per caller (fairness.go), so one caller filling
// its own queue refuses only itself. A fact row has no decision to refuse, so one that cannot be
// queued by the deadline, or has no queue to join because the live-caller table is full, is counted
// and reported in the chain (noteDropped, noteRefusedFull).

// defaultRecordDeadline is how long a decision waits for the writer to take its row: long enough
// that a disk hiccup is invisible, short enough that a wedged disk with rows queued produces
// refusals somebody notices. For a decision row the bound ends once the writer has taken the row;
// that write is waited out with no deadline, so a disk that wedges mid-write can hang that one
// record rather than refuse it. Each Auditor carries its own copy (recordDeadline) for tests to
// shorten.
const defaultRecordDeadline = 5 * time.Second

// pending is one row on its way to disk, with the channel its writer answers on. It travels by
// pointer because `taken` is shared by the two parties that can settle its fate: the writer takes
// a row to write it, and a caller whose deadline expired takes it to withdraw it (decision rows
// only; a fact row is never withdrawn, see enqueue). Whoever swaps first wins, so a withdrawn row
// never reaches the file and a decision row the writer took is waited out and answered
// truthfully. dropped is how many fact rows an audit-dropped row stands for, and zero on every
// other row; nobody waits on that row, so the writer reports its failure itself.
type pending struct {
	record  auditRecord
	done    chan error
	taken   atomic.Bool
	dropped int
}

// ErrAuditBacklog is what a caller gets when the deadline passed before the row was queued, or
// before a queued decision row was taken, or before a queued fact row was written. A decision is
// refused, never warned about (see the header). A fact row already queued is written late; one
// that never reached the queue is not written, and is counted so the chain shows the gap (see
// noteDropped).
var ErrAuditBacklog = fmt.Errorf("the audit writer did not accept this row within %s; the "+
	"decision is refused rather than taken without a record", defaultRecordDeadline)

// ErrAuditClosed is what a caller gets once Close has shut the gate. A denial on the same terms
// as a backlog.
var ErrAuditClosed = fmt.Errorf("the audit writer is closed; the decision is refused rather " +
	"than taken without a record")

// start seeds the fair-queue table and launches the one writer goroutine. One writer keeps
// ordering and the hash chain serial without a lock every caller contends on.
func (a *Auditor) start() {
	a.initCallers()
	a.stopped = make(chan struct{})
	go a.run()
}

func (a *Auditor) run() {
	defer close(a.stopped)
	for {
		item, ok := a.next()
		if !ok {
			return
		}
		// A decision row its caller withdrew is not written: the caller already got
		// ErrAuditBacklog and refused. A fact row is never withdrawn, so it always wins this
		// swap.
		if !item.taken.CompareAndSwap(false, true) {
			continue
		}
		err := a.writeNowFn(item.record)
		if err != nil && item.dropped > 0 {
			log.Printf("openassist-gateway: %d dropped audit rows of caller %s are in no log: the "+
				"row that counts them could not be written: %v", item.dropped, item.record.Caller, err)
		}
		item.done <- err
	}
}

// writeNow chains, marshals, writes and syncs one row. Only the writer goroutine calls it
// (through writeNowFn), so lastHash needs no lock: there is exactly one advancer.
func (a *Auditor) writeNow(rec auditRecord) error {
	stamp := utcDateStamp(time.Now())
	if stamp != a.current {
		// The file being left may end in a fragment too, and the chain runs through it.
		if _, err := a.chainFragment(); err != nil {
			return err
		}
		if err := a.openForDate(stamp); err != nil {
			return err
		}
	}
	endsInFragment, err := a.chainFragment()
	if err != nil {
		return err
	}

	rec.Prev = a.lastHash
	line, err := json.Marshal(rec)
	if err != nil {
		return fmt.Errorf("gateway: marshaling audit record: %w", err)
	}
	written := append(line, '\n')
	if endsInFragment {
		written = append([]byte{'\n'}, written...)
	}
	if _, err := a.file.Write(written); err != nil {
		return fmt.Errorf("gateway: writing audit record: %w", err)
	}
	a.lastHash = lineHash(line)

	// Synced per row, so a row acknowledged to its caller survives a crash. The writer goroutine
	// waits on the disk; decisions queue behind it.
	return a.file.Sync()
}

// chainFragment looks at the end of the open file for what a failed or interrupted write left,
// part of a row and no newline, and chains to it by the hash the verifier computes (verifierHash).
// The verifier hashes such a line as a line and the Python ingest counts lines, so the fragment
// stays where it is: removing it would shift every line number the ingest has already counted, and a
// row appended straight after it would join it into one line whose hash is neither. endsInFragment
// tells the caller to start its row with a newline. The writer goroutine only.
func (a *Auditor) chainFragment() (endsInFragment bool, err error) {
	fragment, err := ledgerfile.Fragment(a.file)
	if err != nil {
		return false, fmt.Errorf("gateway: reading the end of the audit file: %w", err)
	}
	if len(fragment) == 0 {
		return false, nil
	}
	// A blank line is skipped by the verifier and by seedHash, so it does not enter the chain.
	if len(bytes.TrimSpace(fragment)) > 0 {
		a.lastHash = verifierHash(fragment)
	}
	return true, nil
}

// enqueue hands a row to caller's own fair queue (fairness.go) and waits for it to be durable. It
// blocks on a full queue rather than dropping and gives up only at the deadline, which a
// decision's caller treats as a refusal. No branch returns success without the row on disk.
//
// A fact row that gives up before it is queued leaves no line, and its caller carries on past the
// error, so it is counted per caller instead.
func (a *Auditor) enqueue(caller string, rec auditRecord, withdrawable bool) error {
	// Past the gate before touching a queue. inFlight tells Close this send is in progress, and
	// taking it under the lock that sets `closed` is what makes "no sender is left" true rather
	// than likely.
	a.mu.Lock()
	if a.closed {
		a.mu.Unlock()
		return ErrAuditClosed
	}
	a.inFlight.Add(1)
	defer a.inFlight.Done()
	cq, err := a.acquireQueueLocked(caller)
	a.mu.Unlock()
	if err != nil {
		if !withdrawable {
			a.noteRefusedFull()
		}
		return err
	}
	defer a.releaseQueue(cq)

	item := &pending{record: rec, done: make(chan error, 1)}
	timer := time.NewTimer(a.recordDeadline)
	defer timer.Stop()

	select {
	case cq.queue <- item:
		a.signal()
	case <-timer.C:
		if !withdrawable {
			a.noteDropped(caller, rec.Principal, len(cq.queue))
		}
		return ErrAuditBacklog
	}

	select {
	case err := <-item.done:
		return err
	case <-timer.C:
		// Queued but not yet written. A decision's caller refuses on this error, so winning the
		// swap makes the refusal true: the writer skips the row, even while Close drains the
		// queue. Losing the swap means the writer already has the row, so this caller reports its
		// result instead. A fact row records something that already happened and its caller
		// carries on, so it stays queued and is written late; the caller only stops waiting.
		if !withdrawable {
			return ErrAuditBacklog
		}
		if item.taken.CompareAndSwap(false, true) {
			return ErrAuditBacklog
		}
		return <-item.done
	}
}
