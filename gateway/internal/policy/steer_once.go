package policy

// A STEERED MESSAGE IS THE OWNER'S ONCE, AT THE RUN IT WAS SENT TO. A message the owner sends while a run works goes through the agent's inbox, a table the agent can write, and the loop
// presents what it takes from it as `live` spans (ThreadSpan.Live). The inbox's own guard, a unique index on (trace, message), is in that same database and can be dropped, and a genuine
// message written into the inbox twice would restart the run's budgets twice. So the guard is kept here, in the sentinel's own state: a live span verifies once per (trace, seq), and a
// copy of it, in the same take or a later one, reads as a message nothing vouches for (an ask, never a budget).
//
// ONLY A SPAN THAT VERIFIED TAKES THE PLACE, so a forged span cannot use up the genuine message's. The record is a ledger row written ahead of the verdict (write-ahead or deny, as for a
// read): a row that cannot be written is a message that is not the owner's, and the ledger fails closed. A ledger that could not be read back (taintLedgerBroken) gives no place at all: the same fail-closed rule as the rest of the taint ledger, at the cost of every steered message of the run reading as one nothing vouches for until the file is repaired. It is durable, because a once-only that a restart forgets is one the agent waits out,
// and it is not released with the run's taint (a run that is resumed days later reads the same inbox).
//
// BOUNDED: the newest maxSteersKept places are kept (a row is a trace and a number, so the file stays small); a place older than that can be presented again. The thread's own replay of a
// message (a span that is not live) is never counted: the same row is presented on every turn.

// maxSteersKept is how many (trace, seq) places the sentinel remembers; a var so a test can make it small.
var maxSteersKept = 1 << 16

type steerKey struct {
	trace string
	seq   int64
}

// Both guarded by taintMu, with the ledger that holds them.
var (
	steered      = map[steerKey]struct{}{}
	steeredOrder []steerKey
)

// firstSteer takes the place (trace, seq) for a live span that has verified, and says whether it was free. False for a place already taken, for one whose row could not be written, and for
// every place while the ledger cannot be trusted: a load that failed closed stops at the unreadable line and replays nothing after it, so the set is empty and says nothing of what was used.
func firstSteer(trace string, seq int64) bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	if taintLedgerBroken {
		return false
	}
	key := steerKey{trace, seq}
	if _, taken := steered[key]; taken {
		return false
	}
	if err := appendTaintRowLocked(taintLedgerRow{Op: "steered", Trace: trace, Seq: seq}); err != nil {
		failTaintClosedLocked(err)
		return false
	}
	rememberSteerLocked(key)
	return true
}

// rememberSteerLocked adds a place in memory and drops the oldest beyond the bound. Caller holds taintMu.
func rememberSteerLocked(key steerKey) {
	if _, taken := steered[key]; taken {
		return
	}
	steered[key] = struct{}{}
	steeredOrder = append(steeredOrder, key)
	for len(steeredOrder) > maxSteersKept {
		delete(steered, steeredOrder[0])
		steeredOrder = steeredOrder[1:]
	}
}
