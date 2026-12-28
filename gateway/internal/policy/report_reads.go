package policy

// A TASK'S REPORT CARRIES WHAT THE TASK READ, NOT MORE. A task that read nothing wrote its report from its brief and its model, and
// its brief is the parent's own words: the report is no more outside text than the parent's answer, so it raises no label and no posture. A task
// that read anything (a page, a note, a shell, a plugin, a steer nothing vouched for, a parent's taint copied at the spawn) is outside text, and its
// report taints the turn that replays it, with its reads brought up beside it (PresentThread). The question is asked of the sentinel's own record
// and never of the report or the run row: a live taint entry, or the never-expiring `tainted` mark the ledger keeps for every trace anything was
// recorded against. A ledger that cannot be trusted answers "read", the direction that adds a card.

// spawnParents is which turn each task was minted under (`/turns/child`, a spawn at `/turns/begin`): a turn's own `join` presents its tasks'
// reports with no receipt (the console has not delivered them yet), and only a task of that very turn may be read as one, below. Memory only,
// as a trace's session binding is: a restart forgets it, and a report presented after one is a report nothing vouches for. Guarded by taintMu.
var spawnParents = map[string]traceBinding{}

// NoteSpawn records that `child` was minted under `parent`. A note nothing has asked about for TaskGrantTTL is dropped, so the map is bounded by
// the tasks spawned in that window.
func NoteSpawn(parent, child string) {
	if parent == "" || child == "" || parent == child {
		return
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	now := runGrantClock()
	cutoff := now.Add(-TaskGrantTTL).UnixMilli()
	for c, b := range spawnParents {
		if b.at < cutoff {
			delete(spawnParents, c)
		}
	}
	spawnParents[child] = traceBinding{session: parent, at: now.UnixMilli()}
}

// ownTaskLocked says `child` is a task this sentinel minted under `trace`. Caller holds taintMu.
func ownTaskLocked(trace, child string) bool {
	b, ok := spawnParents[child]
	return ok && trace != "" && b.session == trace && b.at >= runGrantClock().Add(-TaskGrantTTL).UnixMilli()
}

// recordedRuns is every trace something has been recorded against (markNotCleanLocked: a read, a copy of a parent's taint, a report or a row
// nothing vouched for), and every trace the ledger replays a `tainted` mark for. Unlike cleanRuns it is never set by a run merely beginning in a
// chat that had read, so it answers "did THIS run read?". The marks never expire, so a restart keeps the answer. Guarded by taintMu.
var recordedRuns = map[string]bool{}

// readNothingLocked says nothing has been recorded against `trace`: no live taint entry, no mark, and a ledger this process trusts. Caller holds
// taintMu and has loaded the ledger.
func readNothingLocked(trace string, cutoff int64) bool {
	return !taintLedgerBroken && !recordedRuns[trace] && len(liveEntriesLocked(trace, cutoff)) == 0
}

// TaskReadNothing is whether the task `trace`'s report is its model's words on its brief and nothing more.
func TaskReadNothing(trace string) bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	return trace != "" && readNothingLocked(trace, runGrantClock().Add(-TaintTTL()).UnixMilli())
}

// knownCleanParentLocked says a spawn under `parent` inherits nothing rule 8 counts: the sentinel saw the parent begin (NoteRunBegun), nothing
// has been recorded against it, and its chat has read no outside text (a note, a page, a shell, a plugin). Notes a search handed the chat are
// private and not outside text (RecordRecall): the task still holds the chat's private posture through its session binding. A parent the sentinel
// did not see begin may have read before a restart, so its task is marked, as every spawn was before. Caller holds taintMu.
func knownCleanParentLocked(parent string, cutoff int64) bool {
	if _, begun := cleanRuns[parent]; !begun || !readNothingLocked(parent, cutoff) {
		return false
	}
	f := sessionPosture[SessionKey(boundSessionLocked(parent))]
	return !f.memory && !f.internet && len(f.plugins) == 0
}

// ownTask is ownTaskLocked under the lock.
func ownTask(trace, child string) bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	return ownTaskLocked(trace, child)
}
