package policy

// TraceTainted reports whether the trace carries a live private label: it has read something
// doctrine rule 8 counts, or the ledger that would say so cannot be trusted. A trace nobody
// named is tainted, because nothing can be said of it.
func TraceTainted(trace string) bool {
	if trace == "" {
		return true
	}
	taintMu.Lock()
	loadTaintLedgerLocked()
	broken := taintLedgerBroken
	taintMu.Unlock()
	return broken || len(liveEntries(trace)) > 0
}
