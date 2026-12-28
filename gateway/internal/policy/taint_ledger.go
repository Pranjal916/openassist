package policy

import (
	"bytes"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"openassist/gateway/internal/ledgerfile"
)

// The append-only ledger doctrine rule 8's store (taint.go) is backed by: taint.go holds what a
// trace's taint is, this file how it outlives the process. Every function runs with taintMu
// held by its caller, except SetTaintLedgerDir, LoadTaintLedger and brokenTaintLedger, which
// take the lock themselves.

// taintLedgerDir is where taint outlives the process, set once at startup beside the
// spent-approval ledger and the holds file (SetSpentLedgerDir, SetHoldsDir). It is explicit,
// never derived: a relative default moves with the working directory. An empty dir is
// in-memory only, which the unit suite uses.
var (
	taintLedgerDir    string
	taintLedgerLoaded bool
	// taintLedgerBroken fails every trace closed once the ledger cannot be trusted: a line this
	// process could not read back at load, or a write that never reached disk. Consulted by
	// decideTaintedTurnAsks and taintNarrowedGrant, so a grant minted before the break cannot
	// cover a taintable call; other readers of the store are unaffected, since only the ask must
	// never regress.
	taintLedgerBroken bool
	// appendTaintHook, when set, is consulted before any real append and can force one to fail. A
	// test seam only, never set in production: chmod wedges a whole file, never one row, and a
	// wall needs exactly one of RecordRead's two appends to fail. ForgetTaint clears it.
	appendTaintHook func(rows []taintLedgerRow) error
)

// tornTaintRow matches the start of a taint row or a tainted mark, whole op included: `op` is the first
// field of a row (taintLedgerRow), so a fragment that opens with it can be told from a session or
// release row. A mark is written in the same append as the read it comes with, so one a cut tore
// belonged to a read nobody was answered, as a taint row's does.
var tornTaintRow = regexp.MustCompile(`^\{"op":"taint(ed)?"`)

// SetTaintLedgerDir names that directory. Called from main before the server starts, beside
// SetSpentLedgerDir.
func SetTaintLedgerDir(dir string) {
	taintMu.Lock()
	defer taintMu.Unlock()
	taintLedgerDir = dir
	taintLedgerLoaded = false
	taintLedgerBroken = false
	setHandlesLedgerDir(dir)
	setBackfillLatchDir(dir)
	setRunGrantsDir(dir)
}

func taintLedgerPath() string {
	if taintLedgerDir == "" {
		return ""
	}
	return filepath.Join(taintLedgerDir, "taint-ledger")
}

// taintLedgerRow is one line of the ledger: a recorded read, a trace's mark that it has been
// tainted, a session's posture (`Trace` holds its SessionKey), or a release naming the keys it
// forgot. JSON lines, so a human or a script can read it.
type taintLedgerRow struct {
	Op       string   `json:"op"`                 // "taint", "tainted", "session", "steered" or "release"
	Memory   bool     `json:"memory,omitempty"`   // "session" only
	Internet bool     `json:"internet,omitempty"` // "session" only
	Counted  bool     `json:"counted,omitempty"`  // "session" only: the session read something the read-print check counts
	Recalled bool     `json:"recalled,omitempty"` // "session" only: a turn was handed notes the memory search found (RecordRecall)
	Plugins  []string `json:"plugins,omitempty"`  // "session" only: every plugin the session has read so far
	Exfil    []string `json:"exfil,omitempty"`    // "session" only: those whose room reaches a host
	Sources  []string `json:"sources,omitempty"`  // "session" only: what fetch_source brought into the chat
	Trace    string   `json:"trace,omitempty"`
	Tool     string   `json:"tool,omitempty"`
	What     string   `json:"what,omitempty"`
	Domain   string   `json:"domain,omitempty"`
	At       int64    `json:"at,omitempty"`
	Traces   []string `json:"traces,omitempty"` // "release" only
	Seq      int64    `json:"seq,omitempty"`    // "steered" only: the message of the run's inbox that verified (steer_once.go)
}

// failTaintClosedLocked flips the flag decideTaintedTurnAsks and taintNarrowedGrant read, and
// logs loudly: a taint lost for want of a working ledger is the bug this ledger exists to
// close. A corrupt file keeps failing on every restart until repaired, so the log line says so
// rather than promising a restart fixes it. Caller holds taintMu.
func failTaintClosedLocked(err error) {
	taintLedgerBroken = true
	log.Printf("openassist-gateway: the taint ledger cannot be trusted (%v) — every trace is "+
		"treated as tainted; a broken ledger may add an ask, never remove one. If the ledger "+
		"file itself is corrupt or unreadable, this repeats on every restart until it is "+
		"repaired or removed by hand (removing it drops whatever live taint it held)", err)
}

// brokenTaintLedger reports whether this process has ever failed to trust its taint ledger. It
// loads first, like brokenSpentLedger, because only a load sets the flag.
func brokenTaintLedger() bool {
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
	return taintLedgerBroken
}

// loadTaintLedgerLocked reads and replays the ledger once per process, merging into `taint`,
// dropping entries past TaintTTL and compacting the file to what survived, so it stays bounded
// by what is live and by one small mark per tainted trace (the marks never expire, and a replayed
// one keeps its trace out of cleanRuns). Any read error other than "no file yet" fails closed, as
// the spent-approval loader does: an unreadable ledger must not read as empty. Caller holds
// taintMu.
func loadTaintLedgerLocked() {
	if taintLedgerLoaded {
		return
	}
	taintLedgerLoaded = true
	path := taintLedgerPath()
	if path == "" {
		return
	}
	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return // no ledger yet is the ordinary first-run case
		}
		failTaintClosedLocked(fmt.Errorf("reading the taint ledger (%s): %w", path, err))
		return
	}

	replay := map[string][]taintEntry{}
	replayTainted := map[string]bool{}
	replaySessions := map[string]sessionFlags{}
	var replaySteered []steerKey
	var order []string
	lines := strings.Split(string(data), "\n")
	for i, line := range lines {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		var row taintLedgerRow
		if err := json.Unmarshal([]byte(line), &row); err != nil {
			// THE LAST ELEMENT IS THE ONLY ONE NO NEWLINE FOLLOWS, and that is the one shape a power
			// cut mid-append leaves. A taint row is written ahead of the read it records (a read
			// stands only once its row is on disk), so one a cut tore belonged to a read nobody was
			// answered: skipping it removes no ask that was owed, and the compaction below rewrites
			// the file without it. ONLY A ROW WHOSE OP READS AS "taint" IS SKIPPED. A session row holds
			// a posture (the counted bit among it) and a release one clears it, and a fragment cut
			// before its op is readable could be either, so dropping them would let a restart come back
			// with less taint than it had; they fail closed with every other unreadable line (the
			// cost is an ask, until the operator repairs the file). A session's key comes after its
			// flags in the row, so the posture cannot be restored for a key that cannot be read, and
			// marking every session at once would invent postures: failing closed is the stricter
			// choice that still starts. A bad line a newline follows was not left by an interrupted
			// append at all.
			if i == len(lines)-1 && tornTaintRow.MatchString(line) {
				log.Printf("openassist-gateway: the last line of the taint ledger (%s) was torn, "+
					"which is what a power cut leaves; its read was never allowed, so it is dropped "+
					"and the file rewritten: %q", path, line)
				continue
			}
			failTaintClosedLocked(fmt.Errorf("the taint ledger (%s) line %d is unreadable: %w",
				path, i+1, err))
			return
		}
		switch row.Op {
		case "taint":
			// A structurally valid row that is semantically broken fails closed too, never skipped or
			// replayed. `What` is left out of the check on purpose: it is legitimately blank for bash,
			// recall_output and memory_search reads. An empty `Trace` or `Tool`, or an `At` that is not a
			// believable timestamp, cannot come from a row this package wrote (insertTaintEntryLocked
			// sets all three), and skipping or pruning one would remove an ask the ledger owed.
			if row.Trace == "" || row.Tool == "" || row.At <= 0 {
				failTaintClosedLocked(fmt.Errorf("the taint ledger (%s) line %d is a "+
					"structurally invalid taint row (trace=%q tool=%q at=%d): every taint row "+
					"needs a trace, a tool and a positive timestamp", path, i+1, row.Trace,
					row.Tool, row.At))
				return
			}
			if _, exists := replay[row.Trace]; !exists {
				order = append(order, row.Trace)
			}
			replay[row.Trace] = append(replay[row.Trace],
				taintEntry{tool: row.Tool, what: row.What, domain: row.Domain, at: row.At})
			replayTainted[row.Trace] = true // a row written before marks existed still says the trace was tainted
		case "tainted":
			// Never expires and no release takes it back: it is the sentinel's memory that this trace
			// has had something recorded against it, for NoteRunBegun after a restart (thread_origin.go).
			if row.Trace == "" {
				failTaintClosedLocked(fmt.Errorf("the taint ledger (%s) line %d is a "+
					"tainted mark naming no trace", path, i+1))
				return
			}
			replayTainted[row.Trace] = true
		case "session":
			if row.Trace == "" {
				failTaintClosedLocked(fmt.Errorf("the taint ledger (%s) line %d is a session "+
					"row naming no session", path, i+1))
				return
			}
			replaySessions[row.Trace] = replaySessions[row.Trace].union(
				sessionFlags{memory: row.Memory, internet: row.Internet, counted: row.Counted, recalled: row.Recalled, plugins: row.Plugins,
					exfil: row.Exfil, sources: row.Sources})
		case "steered":
			// Never released: it is the once-only of a live message, which no run's end or Start clean takes back.
			if row.Trace == "" {
				failTaintClosedLocked(fmt.Errorf("the taint ledger (%s) line %d is a "+
					"steered row naming no trace", path, i+1))
				return
			}
			replaySteered = append(replaySteered, steerKey{row.Trace, row.Seq})
		case "release":
			for _, trace := range row.Traces {
				delete(replay, trace)
				delete(replaySessions, trace)
			}
		default:
			failTaintClosedLocked(fmt.Errorf("the taint ledger (%s) line %d has an "+
				"unrecognised op %q", path, i+1, row.Op))
			return
		}
	}

	// Merged into whatever memory already holds, never replacing it: SetTaintLedgerDir resets only
	// `taintLedgerLoaded`, so a second load must not discard taint recorded in memory since the
	// first, which would be the fail-open direction.
	cutoff := runGrantClock().Add(-TaintTTL()).UnixMilli()
	for _, trace := range order {
		entries, ok := replay[trace]
		if !ok {
			continue // released before this load
		}
		live := pruneExpired(entries, cutoff)
		if len(live) == 0 {
			continue
		}
		if _, exists := taint[trace]; !exists {
			taintOrder = append(taintOrder, trace)
		}
		taint[trace] = append(taint[trace], live...)
	}
	for key, flags := range replaySessions {
		sessionPosture[key] = sessionPosture[key].union(flags)
	}
	// A trace the ledger ever marked is not clean, whatever has aged out of its entries.
	for trace := range replayTainted {
		cleanRuns[trace] = false
		recordedRuns[trace] = true
	}
	for _, key := range replaySteered {
		rememberSteerLocked(key)
	}
	compactTaintLedgerLocked()
}

// LoadTaintLedger reads and replays the ledger now, called from main beside PruneHolds, so a
// corrupt ledger shows in the startup log.
func LoadTaintLedger() {
	handlesMu.Lock()
	loadHandlesLedgerLocked()
	handlesMu.Unlock()
	taintMu.Lock()
	defer taintMu.Unlock()
	loadTaintLedgerLocked()
}

// compactTaintLedgerLocked rewrites the ledger to hold exactly the live entries `taint` holds
// right now and a mark for every trace `cleanRuns` knows is not clean, atomically
// (ledgerfile.WriteFile: synced temp file, rename, synced directory) so a reader never sees a
// half-written file. Caller holds taintMu.
func compactTaintLedgerLocked() {
	path := taintLedgerPath()
	if path == "" {
		return
	}
	var buf bytes.Buffer
	for trace, entries := range taint {
		for _, e := range entries {
			line, err := json.Marshal(taintLedgerRow{Op: "taint", Trace: trace, Tool: e.tool,
				What: e.what, Domain: e.domain, At: e.at})
			if err != nil {
				failTaintClosedLocked(fmt.Errorf("encoding the taint ledger during "+
					"compaction: %w", err))
				return
			}
			buf.Write(append(line, '\n'))
		}
	}
	for trace, clean := range cleanRuns {
		if clean {
			continue
		}
		line, err := json.Marshal(taintLedgerRow{Op: "tainted", Trace: trace})
		if err != nil {
			failTaintClosedLocked(fmt.Errorf("encoding a tainted mark during compaction: %w", err))
			return
		}
		buf.Write(append(line, '\n'))
	}
	for key, flags := range sessionPosture {
		line, err := json.Marshal(sessionRow(key, flags))
		if err != nil {
			failTaintClosedLocked(fmt.Errorf("encoding a session row during compaction: %w", err))
			return
		}
		buf.Write(append(line, '\n'))
	}
	for _, key := range steeredOrder {
		line, err := json.Marshal(taintLedgerRow{Op: "steered", Trace: key.trace, Seq: key.seq})
		if err != nil {
			failTaintClosedLocked(fmt.Errorf("encoding a steered row during compaction: %w", err))
			return
		}
		buf.Write(append(line, '\n'))
	}
	if err := ledgerfile.WriteFile(path+".compact", path, buf.Bytes(), 0o640); err != nil {
		failTaintClosedLocked(fmt.Errorf("compacting the taint ledger: %w", err))
	}
}

// appendTaintRowsLocked appends every row in one write and one fsync, synced before it returns
// (a buffered append does not outlive a power cut, as in recordSpentLocked). The batch lets
// InheritTaint cost one fsync for a parent's whole set. Caller holds taintMu.
func appendTaintRowsLocked(rows []taintLedgerRow) error {
	if len(rows) == 0 {
		return nil
	}
	if appendTaintHook != nil {
		if err := appendTaintHook(rows); err != nil {
			return err
		}
	}
	path := taintLedgerPath()
	if path == "" {
		return nil // no ledger configured: in-memory-only, as before (the unit suite's own case)
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
		return fmt.Errorf("creating the taint ledger dir: %w", err)
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return fmt.Errorf("opening the taint ledger: %w", err)
	}
	defer f.Close()
	// A failed append can leave part of a row, and rows written after it would join it into one
	// unreadable line. That read was refused, so the fragment is dropped; if it cannot be, this
	// append fails and the caller refuses its read too.
	if err := ledgerfile.TrimFragment(f); err != nil {
		return fmt.Errorf("repairing the end of the taint ledger: %w", err)
	}
	var buf bytes.Buffer
	for _, row := range rows {
		line, err := json.Marshal(row)
		if err != nil {
			return fmt.Errorf("encoding a taint ledger row: %w", err)
		}
		buf.Write(line)
		buf.WriteByte('\n')
	}
	if _, err := f.Write(buf.Bytes()); err != nil {
		return fmt.Errorf("writing %d taint ledger row(s): %w", len(rows), err)
	}
	if err := f.Sync(); err != nil {
		return fmt.Errorf("flushing the taint ledger: %w", err)
	}
	return nil
}

// appendTaintRowLocked is appendTaintRowsLocked for the ordinary case: one read taints at
// most one trace at a time (recordTaint), and separately its parent. Caller holds taintMu.
func appendTaintRowLocked(row taintLedgerRow) error {
	return appendTaintRowsLocked([]taintLedgerRow{row})
}

// insertTaintEntryLocked persists and remembers a single taint entry. It reports whether the
// append reached disk: `RecordRead`'s callers refuse the read when it is false (write-ahead or
// deny). The entry stays in memory even when the append fails, and the failure flips
// taintLedgerBroken: the safe direction is to add the ask, never lose it for want of a working
// disk. Caller holds taintMu.
func insertTaintEntryLocked(trace, tool, what, domain string, at int64) bool {
	ok := true
	rows := append(markNotCleanLocked(trace), taintLedgerRow{Op: "taint", Trace: trace, Tool: tool,
		What: what, Domain: domain, At: at})
	if err := appendTaintRowsLocked(rows); err != nil {
		failTaintClosedLocked(err)
		ok = false
	}
	if _, exists := taint[trace]; !exists {
		taintOrder = append(taintOrder, trace)
	}
	taint[trace] = append(taint[trace], taintEntry{tool: tool, what: what, domain: domain, at: at})
	return ok
}

// markNotCleanLocked takes `trace` out of the clean runs for good and returns the row that keeps it out
// across a restart: a `tainted` mark, which no TTL expires and no release takes back, since an entry
// ages out at TaintTTL and the words it recorded do not leave the conversation. The caller appends the
// row with the entry or entries it comes with, in one write. It returns none when the ledger
// already holds the mark, except while the ledger is broken: a write that failed may have taken the
// mark with it, so every append tries it again.
func markNotCleanLocked(trace string) []taintLedgerRow {
	if clean, seen := cleanRuns[trace]; seen && !clean && recordedRuns[trace] && !taintLedgerBroken {
		return nil
	}
	cleanRuns[trace] = false
	recordedRuns[trace] = true
	return []taintLedgerRow{{Op: "tainted", Trace: trace}}
}
