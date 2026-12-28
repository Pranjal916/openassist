package policy

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

// A hold is what this gateway asked a person about. `acceptTap` can check that the resumed
// call's fingerprint matches the approval, but not that this gateway ever asked: the id is
// core's rowid and the fingerprint is recomputed, so a caller holding the bearer could mint
// both. So a hold is appended when a `need_approval` is written, and `/execute` spends only an
// approval whose fingerprint matches a hold this process made. A hold grants nothing.
// `/authorize` keeps the trusting arm: the cloud lane relays core's rowid for a call the
// vendor CLI performs, with no dispatch here to bind; the check is on the door that forks.

// Hold is one call this gateway asked a person about.
type Hold struct {
	// SpanID is the model's own id for the call, which is what the answer carries back.
	SpanID string `json:"span_id"`
	Tool   string `json:"tool"`
	// InputSHA256 is the fingerprint of the arguments as they were when the question was
	// asked. It is the field that makes this a binding rather than a note.
	InputSHA256 string `json:"input_sha256"`
	Ns          string `json:"ns"`
	Cwd         string `json:"cwd"`
	TsMs        int64  `json:"ts_ms"`
	// Rule is the rule that asked. The console's `rule` column on an approval is data the room can write, so what a tap on this call may do
	// beyond once (the grant on a private mark) is decided by this record, which only the guard writes.
	Rule string `json:"rule,omitempty"`
}

var (
	holdsMu  sync.Mutex
	holdsDir string
	// held is every hold this process knows, keyed by fingerprint: the question is whether this
	// exact call was ever shown to somebody, and a resumed call may arrive under a span this
	// process never saw after a restart.
	held       map[string]Hold
	heldLoaded bool
)

// HoldRetention is how long a pause is remembered: longer than an approval can be spent (core
// expires an unanswered one after a day), so a hold swept early never turns a real tap into a
// refusal.
const HoldRetention = 48 * time.Hour

// SetHoldsDir names the directory the holds file lives in, beside the spent-approval ledger.
// Empty keeps holds in memory only, which is what a test runs with.
func SetHoldsDir(dir string) {
	holdsMu.Lock()
	defer holdsMu.Unlock()
	holdsDir = dir
	heldLoaded = false
	held = nil
}

func holdsPath() string {
	if holdsDir == "" {
		return ""
	}
	return filepath.Join(holdsDir, "holds")
}

// RecordHold writes down that this gateway asked about one call, appended and synced because
// the pause and the tap are minutes or hours apart and a restart in between is ordinary. A
// failed write is logged by the caller and not fatal: a missing hold costs a refusal later,
// the safe direction, whereas refusing to ask would be the unsafe one.
func RecordHold(h Hold) error {
	holdsMu.Lock()
	defer holdsMu.Unlock()
	loadHoldsLocked()
	if h.InputSHA256 == "" {
		return fmt.Errorf("a hold with no fingerprint binds nothing and is not recorded")
	}
	held[h.InputSHA256] = h

	path := holdsPath()
	if path == "" {
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
		return fmt.Errorf("creating the holds dir: %w", err)
	}
	line, err := json.Marshal(h)
	if err != nil {
		return fmt.Errorf("rendering a hold: %w", err)
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return fmt.Errorf("opening the holds file: %w", err)
	}
	defer f.Close()
	// A failed append can leave part of a row, and this one would join it into a line the load
	// skips: a pause the owner was shown would turn into a refusal. That append was reported as
	// failed, so its fragment goes.
	if err := ledgerfile.TrimFragment(f); err != nil {
		return fmt.Errorf("repairing the end of the holds file: %w", err)
	}
	if _, err := f.Write(append(line, '\n')); err != nil {
		return fmt.Errorf("appending a hold: %w", err)
	}
	return f.Sync()
}

// HeldNow reports the hold this gateway recorded for a call with this fingerprint.
func HeldNow(inputSHA256 string) (Hold, bool) {
	if inputSHA256 == "" {
		return Hold{}, false
	}
	holdsMu.Lock()
	defer holdsMu.Unlock()
	loadHoldsLocked()
	h, ok := held[inputSHA256]
	return h, ok
}

// loadHoldsLocked reads the file once per process. Caller holds holdsMu.
func loadHoldsLocked() {
	if held == nil {
		held = map[string]Hold{}
	}
	if heldLoaded {
		return
	}
	heldLoaded = true
	path := holdsPath()
	if path == "" {
		return
	}
	f, err := os.Open(path)
	if err != nil {
		// No file yet is the ordinary first-run case.
		return
	}
	defer f.Close()
	scanner := bufio.NewScanner(f)
	// A hold is one JSON object with six short fields; a line longer than this is not one,
	// and the default scanner buffer would stop the whole read on it.
	scanner.Buffer(make([]byte, 0, 64*1024), 64*1024)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" {
			continue
		}
		var h Hold
		if err := json.Unmarshal([]byte(line), &h); err != nil || h.InputSHA256 == "" {
			// A line this build cannot read is skipped rather than fatal: the file is
			// append-only and a truncated last line is what a power cut leaves. Skipping
			// costs a refusal on that one call, which is the safe direction.
			continue
		}
		held[h.InputSHA256] = h
	}
}

// PruneHolds drops holds older than the retention and rewrites the file. A hold is only useful
// while its approval can be spent. Rewriting is safe here, unlike the spent ledger: dropping a
// hold can only refuse a later call, while dropping a spent id would refund a burned approval.
func PruneHolds(olderThan time.Duration) error {
	holdsMu.Lock()
	defer holdsMu.Unlock()
	loadHoldsLocked()
	cutoff := time.Now().Add(-olderThan).UnixMilli()
	for sha, h := range held {
		if h.TsMs < cutoff {
			delete(held, sha)
		}
	}
	path := holdsPath()
	if path == "" {
		return nil
	}
	var b strings.Builder
	for _, h := range held {
		line, err := json.Marshal(h)
		if err != nil {
			continue
		}
		b.Write(line)
		b.WriteByte('\n')
	}
	// Written beside, synced and renamed, so a crash mid-prune leaves the old file rather than half
	// of a new one, and a power cut after it cannot leave an empty one.
	if err := ledgerfile.WriteFile(path+".rewriting", path, []byte(b.String()), 0o640); err != nil {
		return fmt.Errorf("rewriting the holds file: %w", err)
	}
	return nil
}
