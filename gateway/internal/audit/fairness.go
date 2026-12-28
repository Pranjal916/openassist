package audit

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"time"

	"openassist/gateway/internal/policy"
)

// Per-caller fair queues in front of the one writer goroutine (writer.go) that touches disk. Each
// caller key gets its own bounded queue, so a full queue under one key never costs another key a
// slot.
//
// The key is never the caller's own claim. `policy.ToolCall.TraceID` rides the request body, and
// a holder of this gateway's standing bearer can assert any trace no capability was minted for,
// so keying by it would let a flood mint a fresh trace per call and never share a queue with
// itself. The server derives the key from how the call was authenticated: a hash of the root
// trace of a live capability's lineage (one queue per original task, so a hijacked agent that
// spawns children shares its root's queue), or one of the reserved keys below.
const (
	// CallerAnonymous is the key for a row this gateway could not attribute to an authenticated
	// caller: a refusal written before the bearer check passes (bad method, no bearer, an expired
	// capability). Reserved, so it always has a slot a churn of capability keys cannot take.
	CallerAnonymous = "anon"

	// CallerTrustedBearer is a holder of the standing bearer that arrived with no named caller
	// (over TCP, where nothing says which service dialled). They share a secret this gateway
	// cannot see behind, so they share a queue; a holder on the hop socket gets
	// CallerForBearer's.
	CallerTrustedBearer = "bearer:trusted"

	// CallerInternal is the key for rows this process writes on its own behalf, with no request
	// to attribute them to: Record and RecordOutcome's plain forms.
	CallerInternal = "internal"

	// callerKeyHashLen is how much of a root trace's SHA-256 names its queue: long enough that
	// two live roots colliding is not a case worth coding for.
	callerKeyHashLen = 16

	// fairnessPollInterval is the dispatcher's fallback wait: signal wakes it the moment a row is
	// queued or Close shuts the queues, so this only guards against a missed wake.
	fairnessPollInterval = 200 * time.Millisecond
)

// CallerKeyForRoot is a live capability's queue key: the root trace of the lineage the gateway
// recorded when it minted the capability (capability.Store.Root), never the trace the request
// claims. Hashed so a trace id is not written to a log raw.
func CallerKeyForRoot(rootTraceID string) string {
	sum := sha256.Sum256([]byte(rootTraceID))
	return "cap:" + hex.EncodeToString(sum[:])[:callerKeyHashLen]
}

// CallerForBearer is the queue key for a holder of the standing bearer: "bearer:<service>" for a
// caller the hop socket named (SO_PEERCRED through the hop table, never the request),
// CallerTrustedBearer for one it did not (TCP).
func CallerForBearer(service string) string {
	if service == "" {
		return CallerTrustedBearer
	}
	return "bearer:" + service
}

// BaseReservedKeys is the queues that always exist whatever the hop table says
// (CallerAnonymous, CallerTrustedBearer, CallerInternal). Each named socket caller adds one.
const BaseReservedKeys = policy.BaseReservedKeys

// Limits are the two fairness bounds, read from config/policy.json (the owner's file, a security
// bound no runtime lever raises) and handed in by the process that loads it. There is no default:
// a zero Limits is invalid, so an auditor never runs on a number nobody set.
//
// MaxLiveCallerKeys bounds how many distinct queues may exist at once: the reserved keys plus the
// live original tasks. A dynamic key arriving at the ceiling is refused
// (ErrAuditCallersExhausted) rather than pooled, because a shared bucket would let one flood
// starve the rest. PerCallerQueueDepth is how many rows may be in flight for one key. Callers are
// the services the hop table (not the policy file) lets onto the gateway's socket; each gets a
// reserved "bearer:<service>" queue that counts against MaxLiveCallerKeys.
type Limits struct {
	MaxLiveCallerKeys   int
	PerCallerQueueDepth int
	Callers             []string
}

// Reserved is how many queues always exist under these limits.
func (l Limits) Reserved() int { return BaseReservedKeys + len(l.Callers) }

// Validate refuses a Limits the fair queues cannot run on, naming the policy key at fault.
func (l Limits) Validate() error {
	seen := map[string]bool{}
	fixed := map[string]bool{CallerAnonymous: true, CallerTrustedBearer: true, CallerInternal: true}
	for _, name := range l.Callers {
		if name == "" || seen[name] {
			return fmt.Errorf("the hop table's caller names must be non-empty and distinct, got %q twice or empty in %v",
				name, l.Callers)
		}
		if fixed[CallerForBearer(name)] {
			return fmt.Errorf("the hop table names a caller %q whose queue key %q is one of the fixed "+
				"reserved keys, so its rows would share the TCP queue", name, CallerForBearer(name))
		}
		seen[name] = true
	}
	return policy.ValidateFairness(l.MaxLiveCallerKeys, l.PerCallerQueueDepth, l.Reserved())
}

// ErrAuditCallersExhausted is what a brand-new caller key gets when the live-key table is full. A
// denial, on the same terms as a backlog: pooling it into a shared bucket would let one flood
// starve the rest.
var ErrAuditCallersExhausted = fmt.Errorf("the live-caller table is full; the decision is " +
	"refused rather than taken without a record")

// callerQueue is one caller key's bounded FIFO. refs counts senders between acquiring it and
// releasing it (enqueue's defer), so the dispatcher can tell whether it is safe to forget; key is
// carried here so releaseQueue can evict it under a.mu.
type callerQueue struct {
	key      string
	queue    chan *pending
	refs     int
	reserved bool
}

// initCallers seeds the reserved queues, their place in the round-robin order and the wake
// channel. Called once, from start, before any row can reach enqueue.
func (a *Auditor) initCallers() {
	a.callers = make(map[string]*callerQueue, a.limits.MaxLiveCallerKeys)
	keys := []string{CallerAnonymous, CallerTrustedBearer, CallerInternal}
	for _, name := range a.limits.Callers {
		keys = append(keys, CallerForBearer(name))
	}
	for _, key := range keys {
		a.callers[key] = &callerQueue{key: key, queue: make(chan *pending, a.limits.PerCallerQueueDepth), reserved: true}
		a.order = append(a.order, key)
	}
	a.dropped = make(map[string]*droppedRows)
	a.wake = make(chan struct{}, 1)
}

// droppedTool is the tool of the row that counts a caller's dropped fact rows: a row this process
// writes about itself, attributed to the caller it is about.
const droppedTool = "audit-dropped"

// droppedRows is what one caller has lost and not yet reported. ahead is how many of that caller's
// rows were queued when the first was dropped and have not been taken since; the first and last
// drop's times are unix milliseconds.
type droppedRows struct {
	count, ahead    int
	firstMs, lastMs int64
	// principal is who the dropped rows were written for (the first one named), so the analyst can
	// say whose rows were lost; the caller key alone is a queue name.
	principal string
}

// noteDropped counts one fact row that caller's queue had no room for. principal is who the row was
// written for. queued is how many of that caller's rows are in the queue now. A caller that floods its own queue past the deadline loses
// its fact rows (refusals and outcomes, whose callers carry on past the error), and without this
// count the hash chain cannot show the gap: the rows were never written.
func (a *Auditor) noteDropped(caller, principal string, queued int) {
	now := time.Now().UnixMilli()
	a.mu.Lock()
	d := a.dropped[caller]
	if d == nil {
		d = &droppedRows{ahead: queued, firstMs: now}
		a.dropped[caller] = d
	}
	d.count++
	d.lastMs = now
	if d.principal == "" {
		d.principal = principal
	}
	a.mu.Unlock()
	a.signal()
}

// refusedNoteEvery is how soon one note of the refused fact rows may follow another. The refusal is
// free for the caller, so a loop of them is cheap to run: without a floor it would keep the one
// writer on notes, and a note costs a synced row of the chain. The count coalesces, so waiting loses
// nothing, and a shutdown writes what is counted whatever the interval.
const refusedNoteEvery = time.Second

// noteRefusedFull counts one fact row whose caller was refused a queue because the live-caller
// table was full (ErrAuditCallersExhausted). The count is one for all such callers: each is new,
// the table is full of others, and a count per key would grow with the churn the ceiling exists to
// bound. Only the first of a run wakes the dispatcher: the rest wait for the note's turn.
func (a *Auditor) noteRefusedFull() {
	now := time.Now().UnixMilli()
	a.mu.Lock()
	if a.refused.count == 0 {
		a.refused.firstMs = now
	}
	a.refused.count++
	a.refused.lastMs = now
	first := a.refused.count == 1
	a.mu.Unlock()
	if first {
		a.signal()
	}
}

// droppedNote is the audit-dropped row standing for count fact rows of caller.
func droppedNote(count int, caller, principal, reason string) *pending {
	return &pending{dropped: count, done: make(chan error, 1), record: auditRecord{
		TsMs:      time.Now().UnixMilli(),
		Ns:        "audit",
		Tool:      droppedTool,
		Decision:  policy.DecisionAllow,
		Rule:      policy.RuleAllowed,
		Reason:    reason,
		Caller:    caller,
		Principal: principal,
	}}
}

// droppedNoteLocked is the audit-dropped row for rows that were lost, or nil: the one count of rows
// refused for want of a caller slot, which is due once refusedNoteEvery has passed since the last
// (at once the first time, and at shutdown), or a caller's own count of rows its full queue turned
// away. A caller's is due once the rows queued when the first was dropped have been taken, or sooner if the queue has
// emptied. It is never held for the queue to empty: a caller that always has a sender waiting
// keeps its queue full, and a reserved key never ends. The row sits after those queued rows and
// ahead of whatever the caller queued since, and its ts_ms is when it was written; `reason` carries
// the time of the first and last drop. a.mu must be held.
func (a *Auditor) droppedNoteLocked() *pending {
	if d := a.refused; d.count > 0 && (a.closed || time.Since(a.refusedAt) >= a.refusedEvery) {
		a.refused, a.refusedAt = droppedRows{}, time.Now()
		return droppedNote(d.count, CallerInternal, "", fmt.Sprintf("%d row(s) were refused between "+
			"ts_ms %d and %d: the live-caller table was full, so their callers got no queue, and each "+
			"was a record of something already decided or done", d.count, d.firstMs, d.lastMs))
	}
	for caller, d := range a.dropped {
		if cq, queued := a.callers[caller]; d.ahead > 0 && queued && len(cq.queue) > 0 {
			continue
		}
		delete(a.dropped, caller)
		return droppedNote(d.count, caller, d.principal, fmt.Sprintf("%d row(s) from this caller were "+
			"not written between ts_ms %d and %d: its audit queue stayed full past the record deadline, "+
			"and each was a record of something already decided or done", d.count, d.firstMs, d.lastMs))
	}
	return nil
}

// acquireQueueLocked returns caller's queue, minting one on its first row, or an error if caller
// is new and the table is already at MaxLiveCallerKeys (the reserved keys count against that
// ceiling). It marks the queue referenced, which stops next and releaseQueue evicting it until
// the caller releases it. a.mu must be held.
func (a *Auditor) acquireQueueLocked(caller string) (*callerQueue, error) {
	cq, ok := a.callers[caller]
	if !ok {
		if len(a.callers) >= a.limits.MaxLiveCallerKeys {
			return nil, ErrAuditCallersExhausted
		}
		cq = &callerQueue{key: caller, queue: make(chan *pending, a.limits.PerCallerQueueDepth)}
		a.callers[caller] = cq
		a.order = append(a.order, caller)
	}
	cq.refs++
	return cq, nil
}

// releaseQueue drops the reference acquireQueueLocked took and evicts cq's entry once that was
// the last reference and its queue is empty. Eviction has to happen here as well as in next: a
// row's own sender holds its reference while it waits on item.done, so next always sees refs > 0
// on the ordinary path and this is the only place that sees refs reach zero. The
// `a.callers[cq.key] == cq` check covers a queue evicted and re-minted under the same key before
// this call got the lock: a release must never delete a different queue than it was handed.
func (a *Auditor) releaseQueue(cq *callerQueue) {
	a.mu.Lock()
	cq.refs--
	if !cq.reserved && cq.refs == 0 && len(cq.queue) == 0 && a.callers[cq.key] == cq {
		delete(a.callers, cq.key)
		a.removeFromOrderLocked(cq.key)
	}
	a.mu.Unlock()
}

// removeFromOrderLocked drops key from the round-robin rotation, shifting the cursor down
// with it so the scan resumes at the key that is now where the removed one was rather than
// skipping it or repeating the one before it. a.mu must be held.
func (a *Auditor) removeFromOrderLocked(key string) {
	for i, k := range a.order {
		if k != key {
			continue
		}
		a.order = append(a.order[:i], a.order[i+1:]...)
		if a.cursor > i {
			a.cursor--
		}
		return
	}
}

// signal wakes the dispatcher. The channel is buffered at 1 and the send non-blocking: a
// dispatcher already awake needs no second wake, since next rescans every key on each pass.
func (a *Auditor) signal() {
	select {
	case a.wake <- struct{}{}:
	default:
	}
}

// next returns the next row to write, taking live callers in round-robin turn, or ok=false once
// Close has shut every queue and the last one has drained. A due audit-dropped row (see
// droppedNoteLocked) comes ahead of the turn, and is written before the writer stops on Close.
//
// a.order and a.cursor are the schedule, not Go's map iteration order, which the language leaves
// unspecified and which could drain one key to its full depth before reaching another. Each drain
// advances a.cursor past the slot just serviced, so a key passed over is tried next.
func (a *Auditor) next() (*pending, bool) {
outer:
	for {
		a.mu.Lock()
		if note := a.droppedNoteLocked(); note != nil {
			a.mu.Unlock()
			return note, true
		}
		n := len(a.order)
		for i := 0; i < n; i++ {
			idx := (a.cursor + i) % n
			key := a.order[idx]
			cq := a.callers[key]
			select {
			case item, ok := <-cq.queue:
				if !ok {
					// Closed by Close and now drained: forget it. Only Close closes a queue, and
					// only after every sender has left, so this cannot race a send. The order
					// changed, so rescan.
					delete(a.callers, key)
					a.removeFromOrderLocked(key)
					a.mu.Unlock()
					continue outer
				}
				a.cursor = idx + 1
				if d := a.dropped[key]; d != nil && d.ahead > 0 {
					d.ahead--
				}
				if !cq.reserved && cq.refs == 0 && len(cq.queue) == 0 {
					// Idle (nothing queued, nobody attached): forget it, so a churn of
					// capabilities does not grow the table forever.
					delete(a.callers, key)
					a.removeFromOrderLocked(key)
				}
				a.mu.Unlock()
				return item, true
			default:
			}
		}
		drained := a.closed && n == 0
		a.mu.Unlock()
		if drained {
			return nil, false
		}
		select {
		case <-a.wake:
		case <-time.After(fairnessPollInterval):
		}
	}
}
