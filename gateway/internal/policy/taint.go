package policy

import (
	"fmt"
	"os"
	"strings"
	"sync"

	v1 "openassist/gateway/api/v1"
)

// Doctrine rule 8: taint raises the ask. A per-trace store beside run grants (rungrants.go is
// the pattern), `taint[trace] = [{tool, what, domain, at}]`, backed by an append-only ledger
// (SetTaintLedgerDir, wired in main next to SetSpentLedgerDir).
//
// It is persisted because forgetting taint on restart would remove an ask rule 8 already
// owed; forgetting a run grant only costs a tap. The append and fsync complete before the
// in-memory insert returns, and start-up replays the ledger, drops entries past TaintTTL and
// compacts it. A write that cannot reach disk, or a ledger line this process cannot read
// back, fails every trace closed (`taintLedgerBroken`): a broken ledger may add an ask, never
// remove one. The store is bound by the turn's own capability (`/turns/begin`,
// `/turns/child`); the trusted standing bearer may still name a trace no capability was
// minted for. `/turns/child` copies the parent's live entries into the child (`InheritTaint`).
// Entries expire with TaintTTL, are swept on insert, and are cleared by
// /grants/release (ReleaseTaint), never by /turns/end, which must not launder what the turn
// read.
var (
	taintMu sync.Mutex
	taint   = map[string][]taintEntry{}
	// taintOrder is a FIFO of trace ids due a sweep look: sweepLocked pops a batch and pushes a
	// still-live trace to the back, so every id is inspected again within a bounded number of
	// inserts (see taintSweepBatch).
	taintOrder []string
)

type taintEntry struct {
	tool, what string
	domain     string // whose private data the read touched; "" for the open web and a shell (label.go)
	at         int64  // unix millis, runGrantClock() — shared with rungrants.go's own clock
}

// recordTaint notes that `trace` read `tool` (naming `what`: a host, query, slug, path, skill
// name, or nothing) at the gateway's own clock. An empty trace or tool records nothing. It
// reports whether the row reached disk (write-ahead-or-deny, see insertTaintEntryLocked).
func recordTaint(trace, tool, what, domain string) bool {
	return recordTaintLegs(trace, tool, what, domain, false)
}

// recordTaintLegs is recordTaint for a read whose tool's plugin reaches a host (exfil): the session's row says so.
func recordTaintLegs(trace, tool, what, domain string, exfil bool) bool {
	if trace == "" || tool == "" {
		return true
	}
	taintMu.Lock()
	loadTaintLedgerLocked()
	ok := insertTaintEntryLocked(trace, tool, what, domain, runGrantClock().UnixMilli())
	noteRunReadLocked(trace, tool, what)
	if session := boundSessionLocked(trace); session != "" {
		ok = raiseSessionLocked(SessionKey(session), tool, what, exfil) && ok
	}
	sweepLocked()
	taintMu.Unlock()
	return ok
}

// InheritTaint copies `parent`'s live taint entries into `child`, each `at` kept so expiry
// still runs from when it was read. It is called once, when `/turns/child` mints a new trace,
// so there is nothing to merge. The copy stops rule 8's taint being laundered through a spawn.
// It reports whether the copy reached disk; turns.go refuses the spawn when it is false.
//
// It is one critical section with one append and fsync for the whole batch: per-entry fsyncs
// under taintMu would stall every concurrent Authorize behind N disk round trips.
func InheritTaint(parent, child string) bool {
	if parent == "" || child == "" || parent == child {
		return true
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	// A spawn under a parent the sentinel does not know began clean is no clean run, whatever the parent's entries have come to, and the ledger
	// remembers it past a restart. One under a parent it saw begin clean, with nothing recorded since, carries only the parent's own words: it is
	// left unmarked, so a task that then reads nothing reports as one that read nothing (report_reads.go).
	cutoff := runGrantClock().Add(-TaintTTL()).UnixMilli()
	var rows []taintLedgerRow
	if !knownCleanParentLocked(parent, cutoff) {
		rows = markNotCleanLocked(child)
	}
	entries := liveEntriesLocked(parent, cutoff)
	for _, e := range entries {
		rows = append(rows, taintLedgerRow{Op: "taint", Trace: child, Tool: e.tool, What: e.what, Domain: e.domain, At: e.at})
	}
	ok := true
	if err := appendTaintRowsLocked(rows); err != nil {
		failTaintClosedLocked(err)
		ok = false
	}
	if len(entries) == 0 {
		return ok
	}
	if _, exists := taint[child]; !exists {
		taintOrder = append(taintOrder, child)
	}
	taint[child] = append(taint[child], entries...)
	sweepLocked()
	return ok
}

// taintSweepBatch bounds how many traces one insert's sweep inspects, so a trace nobody
// queries again does not outlive TaintTTL until restart. The bound is exact: taintOrder is a
// FIFO, so every trace is inspected again within ceil(len(taintOrder)/taintSweepBatch)
// recordTaint calls.
const taintSweepBatch = 8

// sweepLocked pops up to taintSweepBatch trace ids off the front of taintOrder, prunes each,
// and pushes back whatever is still live. Caller holds taintMu.
func sweepLocked() {
	cutoff := runGrantClock().Add(-TaintTTL()).UnixMilli()
	batch := taintSweepBatch
	if batch > len(taintOrder) {
		batch = len(taintOrder)
	}
	for i := 0; i < batch; i++ {
		trace := taintOrder[0]
		taintOrder = taintOrder[1:]
		entries, ok := taint[trace]
		if !ok {
			// Already gone — released, or swept to empty by liveEntries's own read-time
			// prune. The id's turn in the queue is spent either way.
			continue
		}
		if live := pruneExpired(entries, cutoff); len(live) == 0 {
			delete(taint, trace)
		} else {
			taint[trace] = live
			taintOrder = append(taintOrder, trace)
		}
	}
}

// pruneExpired returns the entries at or after cutoff, filtering in place in entries' own
// backing array. Call it only with taintMu held; liveEntries copies the result before it
// leaves the lock.
func pruneExpired(entries []taintEntry, cutoff int64) []taintEntry {
	live := entries[:0]
	for _, e := range entries {
		if e.at >= cutoff {
			live = append(live, e)
		}
	}
	return live
}

// liveEntries is `trace`'s unexpired taint entries, pruning dead ones from the map as it goes.
// It returns a copy, never taint[trace]'s backing array: recordTaint and sweepLocked write
// into that array after the lock is released, which would race with a reader still iterating.
func liveEntries(trace string) []taintEntry {
	if trace == "" {
		return nil
	}
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	cutoff := runGrantClock().Add(-TaintTTL()).UnixMilli()
	live := liveEntriesLocked(trace, cutoff)
	if live == nil {
		return nil
	}
	out := make([]taintEntry, len(live))
	copy(out, live)
	return out
}

// liveEntriesLocked is liveEntries without the lock, the clock read and the copy, so
// InheritTaint reads the parent and seeds the child under one lock hold. The returned slice
// aliases `taint[trace]`'s backing array: callers stay inside the critical section and never
// write into that bucket. Caller holds taintMu.
func liveEntriesLocked(trace string, cutoff int64) []taintEntry {
	entries := taint[trace]
	if len(entries) == 0 {
		return nil
	}
	live := pruneExpired(entries, cutoff)
	if len(live) == 0 {
		delete(taint, trace)
		return nil
	}
	taint[trace] = live
	return live
}

// taintedSources is what `trace` has read that is still live, each rendered "tool" or
// "tool what", de-duplicated and in the order first recorded — empty for an untainted trace.
func taintedSources(trace string) []string {
	entries := liveEntries(trace)
	if len(entries) == 0 {
		return nil
	}
	seen := map[string]bool{}
	var out []string
	for _, e := range entries {
		label := e.tool
		if e.what != "" {
			label = e.tool + " " + e.what
		}
		if !seen[label] {
			seen[label] = true
			out = append(out, label)
		}
	}
	return out
}

// firstTaintAt reports the earliest still-live taint timestamp for this trace — the moment
// doctrine rule 8 considers it to have gone dirty. A run grant minted before this time does
// not cover a send or a write: see alreadyGrantedForRun.
func firstTaintAt(trace string) (at int64, tainted bool) { return firstTaintAtSkipping(trace, "") }

// firstTaintAtSkipping is firstTaintAt without the entries `skipTool` itself recorded: a search
// grant is not narrowed by the search results it approved.
func firstTaintAtSkipping(trace, skipTool string) (at int64, tainted bool) {
	for _, e := range liveEntries(trace) {
		if skipTool != "" && e.tool == skipTool {
			continue
		}
		if !tainted || e.at < at {
			at, tainted = e.at, true
		}
	}
	return at, tainted
}

// taintNarrowedGrant judges a run grant some rule is about to honour: `grantTrace`/`what` name
// the run key the grant lives under (rungrants.go), `taintTrace` is the trace whose taint
// decides whether it covers this call, and `r` carries the call's effects. It is the one
// enforcement point for every grant lookup that can admit a taintable effect, so a grant
// minted before the taint covers neither a write, nor a search, nor a fetch with cargo. A grant
// it finds covering is noted on `r`, never marked used here: Decide marks it when the allow it
// returns stands.
//
// The two traces differ for one caller: a subagent's web grant lives under the parent's spawn
// key (subagents.go) because the task has no trace when the owner taps, but its reads taint
// the child's own trace, so a tainted task's grant never covers its first post-taint search.
// `<=`, not `<`: see alreadyGrantedForRun. A broken ledger un-covers every grant here too.
func taintNarrowedGrant(r *request, grantTrace, what, taintTrace string) bool {
	return taintNarrowedGrantSkipping(r, grantTrace, what, taintTrace, "")
}

// taintNarrowedGrantSkipping: reads made by `skipTool` do not count as the taint that narrows
// this grant. A search grant passes SearchToolName, so its own results do not narrow it while a
// page fetched through another tool still does (rule 8).
func taintNarrowedGrantSkipping(r *request, grantTrace, what, taintTrace, skipTool string) bool {
	grantedAt, ok := grantedAtForRun(grantTrace, what)
	if !ok {
		return false
	}
	if taintableEffect(r.effects) {
		if brokenTaintLedger() {
			return false
		}
		if firstTaint, tainted := firstTaintAtSkipping(taintTrace, skipTool); tainted && grantedAt <= firstTaint {
			return false
		}
	}
	r.used = append(r.used, usedGrant{grantTrace, what})
	return true
}

// ReleaseTaint forgets every entry recorded under each named trace, and a session's posture when
// the key is its SessionKey (Start clean), and says how many. It can only take away, like
// ReleaseRunGrants. The release is itself a ledger row
// (`{"op":"release","traces":[...]}`) appended before the in-memory delete, so a restart
// replays it rather than resurrecting what was forgotten.
func ReleaseTaint(keys []string) int {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	released := 0
	var forgot []string
	for _, key := range keys {
		if key == "" {
			continue
		}
		forgetRunReadsLocked(key)
		n := len(taint[key])
		if _, held := sessionPosture[key]; held {
			n++
		}
		// The read prints are memory only and are not counted among what was released, but they go with the rest.
		_, prints := readStores[key]
		if n > 0 {
			released += n
		}
		if n > 0 || prints {
			forgot = append(forgot, key)
		}
	}
	if len(forgot) > 0 {
		if err := appendTaintRowLocked(taintLedgerRow{Op: "release", Traces: forgot}); err != nil {
			failTaintClosedLocked(err)
		}
	}
	for _, key := range forgot {
		delete(taint, key)
		delete(sessionPosture, key)
		delete(pluginAnswers, key)
		delete(readStores, key)
		delete(recallWords, key)
	}
	return released
}

// ForgetTaint drops every recorded taint, on disk and in memory. Only for tests, which need
// each case to start from a process that has read nothing.
func ForgetTaint() {
	taintMu.Lock()
	defer taintMu.Unlock()
	taint = map[string][]taintEntry{}
	taintOrder = nil
	sessionPosture = map[string]sessionFlags{}
	traceSession = map[string]traceBinding{}
	ownerWords = map[string]*ownerLog{}
	cleanRuns = map[string]bool{}
	recordedRuns, spawnParents = map[string]bool{}, map[string]traceBinding{}
	steered, steeredOrder = map[steerKey]struct{}{}, nil
	summaryMu.Lock()
	summaryPlaces = map[string]map[string]struct{}{}
	summaryMu.Unlock()
	pluginAnswers = map[string]*answerLog{}
	readStores = map[string]*readStore{}
	runReads = map[string]*runReadLog{}
	recallWords, spawnBriefs = map[string]*recallLog{}, map[string]spawnBrief{}
	taintLedgerLoaded = false
	taintLedgerBroken = false
	appendTaintHook = nil
	forgetHandles()
	forgetBackfillLatch()
	if path := taintLedgerPath(); path != "" {
		_ = os.Remove(path)
		_ = os.Remove(path + ".compact")
	}
}

// decideTaintedTurnAsks is doctrine rule 8's decision, called from ruleTaintedTurnAsks.
// `acceptTap` and `alreadyGrantedForRun` are the mechanism ruleHold uses: a `run`-scoped grant
// admits a repeat of this exact call, never a different one.
func decideTaintedTurnAsks(r *request) (Decision, bool) {
	c := r.call
	what, sources, earlier := taintedReads(r)
	if len(sources) == 0 && len(earlier) == 0 {
		return Decision{}, false
	}
	// A WRITE INSIDE THE RUNNER'S WORKSPACE is the one rule-8 ask a mode changes (modes.go): a send, a memory write and a write anywhere else
	// still ask. Its chat grant is not narrowed by the taint, which every turn of a chat that ran a shell carries.
	kase := ""
	writes, workspaceOnly := workspaceWriteOnly(r)
	if workspaceOnly {
		kase = CaseWorkspaceWrite
	}
	if modeWaives(r, kase, writes) {
		return Decision{}, false
	}
	// MANUAL'S OWN ASK SPEAKS FOR A WORKSPACE EDIT IN MANUAL. The mode is what holds it: Accept edits lets the same write through
	// whatever the chat read, so Start clean would not end this ask, and "this chat read something from outside" told the owner of a
	// chat whose only read was `ls` something untrue. Manual's rule, next in the chain, holds the call under the same case, and its
	// chat grant answers both rules (TestATaintedManualChatAsksOnceAndOneGrantAnswersBoth).
	if kase == CaseWorkspaceWrite && manualHolds(r) {
		return Decision{}, false
	}
	r.chatCase = kase
	if alreadyGrantedForRun(r) {
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApprovedForTask,
			Reason: fmt.Sprintf("you allowed this exact %s call for this task earlier in "+
				"this run", c.Tool),
			Mutating: true,
		}, true
	}
	if t, ok := r.acceptTap(); ok {
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApproved,
			Reason:   fmt.Sprintf("approval #%s authorises this exact %s call, once", t.id, c.Tool),
			Mutating: true,
		}, true
	}
	if len(sources) == 0 {
		return Decision{
			Decision: DecisionNeedApproval,
			Rule:     RuleTaintedTurnAsks,
			Reason: fmt.Sprintf("this chat read %s earlier (%s), so this %s asks first, and so does every send or write in this chat until you press Start clean",
				what, strings.Join(earlier, "; "), taintedActionWord(r.effects)),
		}, true
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleTaintedTurnAsks,
		Reason: fmt.Sprintf("this turn read %s (%s), so this %s asks first",
			what, strings.Join(sources, "; "), taintedActionWord(r.effects)),
	}, true
}

// manualHolds reports whether Manual's own ask would hold the call, leaving the request as it found it: the waivers Manual's look records
// are recorded again when its rule runs, and none of them is this rule's.
func manualHolds(r *request) bool {
	waived, contained, cases, used := len(r.waived), len(r.contained), len(r.waivedCases), len(r.used)
	defer func() {
		r.waived, r.contained, r.waivedCases, r.used = r.waived[:waived], r.contained[:contained], r.waivedCases[:cases], r.used[:used]
	}()
	return manualCase(r) != ""
}

// taintedReads is what rule 8 asks about for this call: what the owner reads it as (`what`), what this turn read (`sources`) and what the chat's earlier turns left on the session
// (`earlier`). Both lists are empty for a call that is not a send or a write, for `memory_write`, which is the memory door's to answer, and for a trace that read nothing.
//
// `memory_write` is the memory door's to answer, not a card's: a day note is written with the tainted-derived label, a person or area note is held for the owner, and the head and
// persona are refused under taint (core/memory/adapters/door.py), so a card in front would ask twice. That holds on a broken ledger too: the posture the answer carries
// (SessionPostureOf) reads internet there, so the door labels and holds exactly as for a page.
func taintedReads(r *request) (what string, sources, earlier []string) {
	c := r.call
	if !taintableEffect(r.effects) || c.Tool == memoryWriteToolName {
		return "", nil, nil
	}
	sources = taintedSources(c.TraceID)
	// THE CHAT'S READS ARE THIS TURN'S TOO. A turn is a fresh trace with no entries of its own, so a page read in turn 1 and a send in turn 2 would
	// otherwise meet no ask. The session row (taint_session.go) is what an earlier turn left: it has no TTL and only a release of its key lowers it (Start clean; a chat's delete and a task run's end ask for it too, ending the session).
	earlier = chatReadSources(c.TraceID)
	if brokenTaintLedger() {
		// Fail closed: the ledger could not be trusted at some point in this process's life, so every
		// trace is treated as tainted until a restart (see failTaintClosedLocked). This adds a source;
		// it never removes one.
		sources = append(sources, "the taint ledger could not be trusted, so every trace asks "+
			"until this gateway restarts")
	}
	// The owner's own notes are not "outside content": a run that read only those is told so,
	// in words that say why it still asks.
	what = "outside content"
	if memory, internet := SessionPostureOf(c.TraceID); memory && !internet {
		what = "your notes, which can hold text that came from outside"
	}
	return what, sources, earlier
}

// withTaintedAlso is the sentence the hold wears when rule 8 would have asked about the call too. A tool at Ask is held by `ruleHold`, and a write outside every folder the run may use by
// `outsideWriteHolds`, both before rule 8 is reached, so their cards said only that, and the owner never learned that every send or write in this chat waits until Start clean. Only the
// card's words change: the decision, the rule and the tap stay the hold's, and a card that already says what was read (rule 8's own, the outbound-string and private-data ones) is left alone.
func withTaintedAlso(r *request, d Decision) Decision {
	if d.Decision != DecisionNeedApproval || (d.Rule != RuleNeedsApproval && d.Rule != RuleOutsideNeedsGrant) {
		return d
	}
	what, sources, earlier := taintedReads(r)
	said := strings.TrimSuffix(d.Reason, ".")
	switch {
	case len(sources) > 0:
		d.Reason = said + fmt.Sprintf(". Also, this turn read %s (%s), so every send or write in this chat asks first until you press Start clean.", what, strings.Join(sources, "; "))
	case len(earlier) > 0:
		d.Reason = said + fmt.Sprintf(". Also, this chat read %s earlier (%s), so every send or write in this chat asks first until you press Start clean.", what, strings.Join(earlier, "; "))
	}
	return d
}

// taintableEffect reports whether the call's effects are the family rule 8 asks about once a
// trace is tainted: a write, or a send. A plain read is unaffected. A shell is a taint source
// (taintSourceFor) and never a target: the hands run nothing unticketed and touch only
// their own tmpfs.
func taintableEffect(fx []v1.Effect) bool {
	for _, e := range fx {
		switch e.Kind {
		case v1.KindFsWrite:
			return true
		case v1.KindNet:
			if e.Sends {
				return true
			}
		}
	}
	return false
}

// taintedActionWord names the family taintableEffect matched, for the card's own sentence.
func taintedActionWord(fx []v1.Effect) string {
	for _, e := range fx {
		switch e.Kind {
		case v1.KindFsWrite:
			return "write"
		case v1.KindNet:
			if e.Sends {
				return "send"
			}
		}
	}
	return "action" // unreachable: ruleTaintedTurnAsks already matched taintableEffect
}

// RecordRead marks this trace, and its parent when the call names one, as having read
// untrusted content, when the call is one of rule 8's reads and the gateway allowed it. It
// reports whether every row owed reached disk, the parent's included.
//
// Write-ahead or deny: `/authorize` (server.go) and `/execute` (execute.go) must refuse the
// call when this returns false, rather than let an allow stand on a read a restart would
// forget. Both rows are written regardless, so a refused call still leaves the trace tainted
// in this process. Call it from the server layer, never from Decide or Authorize, which also
// preview decisions (a redirect's re-check, `-print-policy`) that must not taint a trace.
func (p *Policy) RecordRead(c ToolCall, d Decision) bool {
	if d.Decision != DecisionAllow {
		return true
	}
	noteSpawnBrief(c)
	what, ok := taintSourceFor(c, p)
	if !ok {
		return true
	}
	domain := domainOf(c, p, what)
	view, _ := p.plugins.view(c.Tool)
	exfil := view.exfil
	// The read-print store hears of a counted read first: whether its key had counted one already is what the rows below change.
	words, shown := p.runWords(), p.shownAnyway(c)
	noteCountedRead(c.TraceID, c.SpanID, c.Tool, words, shown)
	noteWebRead(c.TraceID, c.SpanID, c.Tool, words)
	ok = recordTaintLegs(c.TraceID, c.Tool, what, domain, exfil)
	if c.Tool == localFetchToolName {
		link, _ := c.ToolInput["url"].(string)
		ok = noteFollowedLink(c.TraceID, link) && ok
	}
	if c.ParentTraceID != "" {
		noteCountedRead(c.ParentTraceID, c.SpanID, c.Tool, words, shown)
		noteWebRead(c.ParentTraceID, c.SpanID, c.Tool, words)
		ok = recordTaintLegs(c.ParentTraceID, c.Tool, what, domain, exfil) && ok
	}
	return ok
}

// taintSourceFor reports whether this call is one of rule 8's reads and what to show as its
// source; the tool name alone is the whole word for a call with nothing more specific (bash,
// recall_output, an MCP tool). Both memory reads taint wherever the note lives: an own note is
// not clean text, since a claim written after reading a page or mail sits in `notes/` and
// `MEMORY.md` as ordinary words. The ledger records the path (capped), so the card names the
// note opened.
func taintSourceFor(c ToolCall, p *Policy) (what string, ok bool) {
	switch c.Tool {
	case localFetchToolName, cloudFetchToolName, SourceToolName:
		url, _ := c.ToolInput["url"].(string)
		return capForLedger(url), true
	case SearchToolName, cloudSearchToolName:
		query, _ := c.ToolInput["query"].(string)
		return capForLedger(strings.TrimSpace(query)), true
	case "recall_output":
		return "", true
	case "bash", "Bash":
		return "", true
	case "load_skill":
		name, _ := c.ToolInput["name"].(string)
		if p.isSystemSkill(name) {
			return "", false
		}
		return name, true
	case "memory_read":
		path, _ := c.ToolInput["path"].(string)
		return capForLedger(strings.TrimSpace(path)), true
	case "memory_search":
		return "", true
	}
	if isPluginTool(c.Tool) {
		return "", true
	}
	return "", false
}

// isPluginTool reports whether `tool` is a plugin's (`mcp__<plugin>__<tool>`, effects.WireName).
// A plugin's answer is data, never instruction, so every plugin call is a taint source and its
// ledger row names the wire name, which holds the plugin and the tool. THERE IS NO EXCEPTION FOR A
// BUNDLED PLUGIN: the time server's answer is data like any other.
func isPluginTool(tool string) bool { return strings.HasPrefix(tool, "mcp__") }

// cloudSearchToolName is the cloud harness's search tool, beside SearchToolName (classify.go)
// for the owned lane's: rule 8 taints on the call itself, not on which lane performs it.
const cloudSearchToolName = "WebSearch"

// isSystemSkill reports whether `name` is in the policy's system skills list
// (config/policy.json's `skills`) — the box's own instructions, trusted the way the system
// prompt is, never a reason for a linked skill from anywhere else to taint nothing.
func (p *Policy) isSystemSkill(name string) bool {
	for _, s := range p.Skills {
		if s == "*" || s == name {
			return true
		}
	}
	return false
}
