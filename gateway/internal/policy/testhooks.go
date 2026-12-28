package policy

import (
	"errors"
	"time"
)

var errTaintForced = errors.New("a taint append forced to fail for a test")

// ParkRunGrantClockForTest makes "now" for taint and run-grant expiry the given function and returns
// the restore. Only for tests of other packages, which cannot reach the unexported clock.
func ParkRunGrantClockForTest(now func() time.Time) (restore func()) {
	taintMu.Lock()
	was := runGrantClock
	runGrantClock = now
	taintMu.Unlock()
	return func() {
		taintMu.Lock()
		defer taintMu.Unlock()
		runGrantClock = was
	}
}

// BreakTaintLedgerForTest makes every taint append fail, so the ledger reads as broken, and returns the
// restore. Only for tests of other packages.
func BreakTaintLedgerForTest() (restore func()) {
	taintMu.Lock()
	defer taintMu.Unlock()
	was := appendTaintHook
	appendTaintHook = func([]taintLedgerRow) error { return errTaintForced }
	return func() {
		taintMu.Lock()
		defer taintMu.Unlock()
		appendTaintHook = was
	}
}

// RaiseSessionForTest raises a session's posture as a read of `tool` naming `what` would, for tests
// outside this package that cannot reach the recording of a read.
func RaiseSessionForTest(session, tool, what string) {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	raiseSessionLocked(SessionKey(session), tool, what, false)
}

// ParkClockForTest makes "now" for a park's lifetime the given function and returns the restore. Only for tests of other packages.
func ParkClockForTest(now func() time.Time) (restore func()) {
	parksMu.Lock()
	was := parkClock
	parkClock = now
	parksMu.Unlock()
	return func() {
		parksMu.Lock()
		defer parksMu.Unlock()
		parkClock = was
	}
}

// RecordTaintForTest notes that `trace` read `tool` naming `what`, as a tainting read would, for tests outside this package that cannot reach
// the recording of a read.
func RecordTaintForTest(trace, tool, what string) { recordTaint(trace, tool, what, "") }
