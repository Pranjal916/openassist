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

// The handles ledger, `<audit-dir>/handles-ledger` beside the taint ledger: JSON lines, each written
// and fsynced before the handle it records is remembered, replayed once per process, dropping what
// is past RunGrantTTL, and compacted to what survived. A row with no `at` is a release.
var (
	handlesLedgerDir    string
	handlesLedgerLoaded bool
	// handlesLedgerDirty: an append failed and the rewrite from memory (ReleaseHandles tries it at once)
	// did not land, so the file may end in a fragment or lack a release this process has acknowledged.
	// The next write rewrites the file from memory before it appends.
	handlesLedgerDirty bool
)

type handleRow struct {
	Trace string `json:"trace"`
	URL   string `json:"url"`
	At    int64  `json:"at,omitempty"`
	// Page says the URL was issued only as a link in a fetched page's text (IssueFetched), which the private posture asks about (pickedLink).
	Page bool `json:"page,omitempty"`
}

// setHandlesLedgerDir is called by SetTaintLedgerDir: the two ledgers live and move together.
func setHandlesLedgerDir(dir string) {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	handlesLedgerDir, handlesLedgerLoaded, handlesLedgerDirty = dir, false, false
}

func handlesLedgerPath() string {
	if handlesLedgerDir == "" {
		return ""
	}
	return filepath.Join(handlesLedgerDir, "handles-ledger")
}

func forgetHandles() {
	handlesMu.Lock()
	defer handlesMu.Unlock()
	handles, handlesLedgerLoaded, handlesLedgerDirty = map[string]map[string]int64{}, false, false
	pageLinks = map[string]map[string]bool{}
	if path := handlesLedgerPath(); path != "" {
		_ = os.Remove(path)
	}
}

// tornTrace picks the trace out of the start of a row a power cut cut short (handleRow writes it first).
var tornTrace = regexp.MustCompile(`^\{"trace":("(?:[^"\\]|\\.)*")`)

// loadHandlesLedgerLocked replays the ledger once. An unreadable one loads NOTHING, which costs asks
// and never grants one; a torn last line alone is skipped. Caller holds handlesMu.
func loadHandlesLedgerLocked() {
	path := handlesLedgerPath()
	if handlesLedgerLoaded || path == "" {
		return
	}
	handlesLedgerLoaded = true
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return
	}
	replay := map[string]handleRow{} // trace NUL url -> the last row naming it
	lines := strings.Split(string(data), "\n")
	for i, line := range lines {
		line = strings.TrimSpace(line)
		if err != nil || line == "" {
			continue
		}
		var row handleRow
		switch jerr := json.Unmarshal([]byte(line), &row); {
		case jerr != nil && i == len(lines)-1:
			// THE LAST ELEMENT IS THE ONLY ONE NO NEWLINE FOLLOWS, the one shape a power cut mid-append
			// leaves: skipped, and the compaction below rewrites the file without it. An issue row's
			// handle was never remembered, so skipping costs at most that ask. A release shares its first
			// fields with an issue and differs only in the `at` that comes last, so a fragment that names
			// a trace may be a release: that trace's handles are dropped with it, an ask in either reading.
			// What this does not do is keep a release the cut interrupted: a fragment cut before the
			// trace's closing quote names nothing, and a batch torn part-way never wrote the releases
			// after the torn one. The ledger then holds the state from before a release nobody was told
			// succeeded, and a restored handle still expires with RunGrantTTL.
			log.Printf("openassist-gateway: the last line of the handles ledger (%s) was torn, which is "+
				"what a power cut leaves; it is dropped, with every handle of the trace it names, and "+
				"the file rewritten", path)
			if m := tornTrace.FindStringSubmatch(line); m != nil {
				var trace string
				if json.Unmarshal([]byte(m[1]), &trace) == nil {
					for key, other := range replay {
						if other.Trace == trace {
							delete(replay, key)
						}
					}
				}
			}
		case jerr != nil:
			err = jerr
		case row.Trace == "" || row.URL == "":
			err = fmt.Errorf("line %d names no trace or no url", i+1)
		default:
			replay[row.Trace+"\x00"+row.URL] = row
		}
	}
	if err != nil {
		log.Printf("openassist-gateway: the handles ledger (%s) could not be read, so no handle "+
			"survives this restart and those URLs ask: %v", path, err)
		replay = nil
	}
	var live []handleRow
	cutoff := runGrantClock().Add(-RunGrantTTL()).UnixMilli()
	for _, row := range replay {
		if row.At >= cutoff { // a release row has no `at`
			live = append(live, row)
			setHandleLocked(row)
		}
	}
	if err := ledgerfile.WriteFile(path+".compact", path, encodeRows(live), 0o640); err != nil {
		log.Printf("openassist-gateway: the handles ledger could not be compacted: %v", err)
	}
}

// appendHandleRows appends the rows in one write and one fsync, after a rewrite from memory if an
// earlier append failed. Caller holds handlesMu.
func appendHandleRows(rows []handleRow) error {
	path := handlesLedgerPath()
	if path == "" || len(rows) == 0 {
		return nil
	}
	err := os.MkdirAll(filepath.Dir(path), 0o750)
	if err == nil && handlesLedgerDirty {
		err = rewriteHandlesLedgerLocked()
	}
	if err == nil {
		err = appendSynced(path, encodeRows(rows))
	}
	if err != nil {
		handlesLedgerDirty = true
	}
	return err
}

// rewriteHandlesLedgerLocked replaces the file with what this process holds, and the file stops being behind it. Caller holds
// handlesMu.
func rewriteHandlesLedgerLocked() error {
	path := handlesLedgerPath()
	if path == "" {
		return nil
	}
	if err := ledgerfile.WriteFile(path+".compact", path, encodeRows(liveHandleRowsLocked()), 0o640); err != nil {
		return err
	}
	handlesLedgerDirty = false
	return nil
}

// liveHandleRowsLocked is every handle this process holds that has not expired, as rows. Caller holds
// handlesMu.
func liveHandleRowsLocked() []handleRow {
	var rows []handleRow
	cutoff := runGrantClock().Add(-RunGrantTTL()).UnixMilli()
	for trace, urls := range handles {
		for url, at := range urls {
			if at >= cutoff {
				rows = append(rows, handleRow{Trace: trace, URL: url, At: at, Page: pageLinks[trace][url]})
			}
		}
	}
	return rows
}

func encodeRows(rows []handleRow) []byte {
	var buf bytes.Buffer
	for _, row := range rows {
		line, _ := json.Marshal(row)
		buf.Write(append(line, '\n'))
	}
	return buf.Bytes()
}

// appendSynced appends data and syncs it, after cutting off the fragment a failed append left: a row
// written after it would join it into one unreadable line, and a single unreadable line makes the
// whole ledger load nothing.
func appendSynced(path string, data []byte) error {
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return err
	}
	if err = ledgerfile.TrimFragment(f); err == nil {
		_, err = f.Write(data)
	}
	if err == nil {
		err = f.Sync()
	}
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	return err
}
