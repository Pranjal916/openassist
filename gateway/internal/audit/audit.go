// Package audit writes the durable record every decision leaves behind: what replaces the
// approval tap for actions that stay inside this machine. One JSON line per decision, one file
// per UTC day, hash-chained and synced after every write, because a log that loses its last entry
// is worthless exactly when it matters.
package audit

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

// Auditor is an append-only JSONL audit log, one file per UTC day. It is deliberately not SQLite:
// the Python side is the single SQLite writer, and a second writer on one file is a bug.
type Auditor struct {
	dir    string
	limits Limits
	// recordDeadline is how long a record waits for the writer to take its row; a decision row
	// already taken is waited out unbounded. A test shortens it on its own instance only.
	recordDeadline time.Duration

	// callers, order, cursor, wake and stopped are the fair-queue dispatcher's state
	// (fairness.go); stopped closes when the writer goroutine exits. That goroutine is the only
	// one that writes a row, so the hash chain advances serially without a lock.
	callers map[string]*callerQueue
	order   []string
	cursor  int
	wake    chan struct{}
	stopped chan struct{}
	// dropped is, per caller key, the fact rows refused a place in that caller's full queue and not
	// yet reported. An entry lives only until its audit-dropped row is built (fairness.go), so the
	// map holds at most the callers that flooded since the writer last caught up. a.mu guards it.
	dropped map[string]*droppedRows
	// refused is the fact rows turned away because the live-caller table was full: those callers
	// have no queue to count against, so they are one count for all of them, reported as one
	// audit-dropped row (fairness.go). a.mu guards it.
	refused droppedRows
	// refusedAt is when the last note of those counts was written, and refusedEvery how soon the next
	// may be: the note takes a turn, it never jumps the queues (fairness.go). a.mu guards refusedAt.
	refusedAt    time.Time
	refusedEvery time.Duration

	// mu guards the shutdown handshake and the caller table. `closed` is the gate: once set, no
	// new row enters a queue. `inFlight` tells Close the senders already through the gate have
	// left, because a send on a closed channel panics. The open file is the writer goroutine's
	// once it starts; Close takes it only after the writer has stopped.
	mu       sync.Mutex
	closed   bool
	inFlight sync.WaitGroup
	file     *os.File
	current  string // UTC date stamp (YYYYMMDD) of the currently open file
	// writeNowFn is writeNow, indirected so fairness_test.go can install a sink it controls. Set
	// once, before the writer goroutine starts; production code never reassigns it.
	writeNowFn func(auditRecord) error
	// lastHash chains every record to the one before it: each line's "prev" is the SHA-256 of the
	// previous line's raw bytes (newline excluded), across file rotations and process restarts
	// (the seed on start is the tail of the newest existing file). Deleting or editing any line,
	// or a whole day, breaks the chain from that point on: that is what makes the log
	// tamper-evident, not merely append-only. The Python ingest cursor stores the head it has
	// verified (audit_cursor.head_hash) as the external anchor, so rewriting a file and
	// recomputing every hash forward still disagrees with it.
	lastHash string
}

// ChainGenesis is the `prev` of the first line the chain ever wrote. A constant,
// not "", so an accidentally empty field can never read as a legitimate start.
const ChainGenesis = "genesis"

// ForgetBridgeToken removes the retired `bridge_token` file from the audit directory. This
// process does it because it owns the directory read-write and the door mounts it read-only
// (`docker-compose.yml`), so the door's own forget (`core/api/door.py`) cannot reach it. Absence
// is silent; a failure is logged and never fatal.
func ForgetBridgeToken(dir string) {
	path := filepath.Join(dir, "bridge_token")
	switch err := os.Remove(path); {
	case err == nil:
		log.Printf("openassist-gateway: forgot %s — the doors it opened are gone", path)
	case !os.IsNotExist(err):
		log.Printf("openassist-gateway: %s could not be removed (%v); a credential for a "+
			"door that no longer answers is still on disk", path, err)
	}
}

// newAuditor does everything NewAuditor does except start the writer, so fairness_test.go can
// install its own writeNowFn (see the Auditor field) before any row can reach it.
func newAuditor(dir string, limits Limits) (*Auditor, error) {
	if err := limits.Validate(); err != nil {
		return nil, fmt.Errorf("gateway: audit fairness limits: %w", err)
	}
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return nil, fmt.Errorf("gateway: creating audit dir %q: %w", dir, err)
	}
	a := &Auditor{dir: dir, limits: limits, recordDeadline: defaultRecordDeadline, refusedEvery: refusedNoteEvery}
	a.lastHash = seedHash(dir)
	if err := a.openForDate(utcDateStamp(time.Now())); err != nil {
		return nil, err
	}
	return a, nil
}

// NewAuditor opens (creating if needed) the audit directory and today's log file, seeds the chain
// from the newest line already on disk, and starts the writer.
func NewAuditor(dir string, limits Limits) (*Auditor, error) {
	a, err := newAuditor(dir, limits)
	if err != nil {
		return nil, err
	}
	a.writeNowFn = a.writeNow
	a.start()
	return a, nil
}

// seedHash finds where the chain left off: the hash of the last line of the newest
// non-empty audit file, or ChainGenesis on a virgin directory. Raw bytes, not parsed
// JSON — a torn final line after a crash still seeds deterministically, and the
// verifier hashes the same bytes.
func seedHash(dir string) string {
	entries, err := filepath.Glob(filepath.Join(dir, "gateway-*.jsonl"))
	if err != nil || len(entries) == 0 {
		return ChainGenesis
	}
	sort.Strings(entries)
	for i := len(entries) - 1; i >= 0; i-- {
		if h := lastLineHash(entries[i]); h != "" {
			return h
		}
	}
	return ChainGenesis
}

func lastLineHash(path string) string {
	f, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer f.Close()
	last := ""
	scanner := bufio.NewScanner(f)
	scanner.Buffer(make([]byte, 0, 1024*1024), 1024*1024)
	for scanner.Scan() {
		if line := scanner.Text(); strings.TrimSpace(line) != "" {
			last = line
		}
	}
	if last == "" {
		return ""
	}
	return verifierHash([]byte(last))
}

// verifierHash is lineHash of a line as the Python verifier and ingest read it. They decode the file
// as UTF-8 with errors="replace" and hash what they decoded, so a fragment cut inside a character
// (E2 80 of an em dash) hashes with its truncated tail as one U+FFFD. A row this writer marshals is
// always valid UTF-8 and comes through unchanged. `ToValidUTF8` collapses a run of invalid bytes into
// one replacement, where Python replaces each truncated sequence: the same for the one shape a tear
// leaves, a single cut sequence at the end (`tests/security/test_audit_chain.py` pins the hash).
func verifierHash(line []byte) string {
	return lineHash(bytes.ToValidUTF8(line, []byte("\uFFFD")))
}

func lineHash(line []byte) string {
	sum := sha256.Sum256(line)
	return hex.EncodeToString(sum[:])
}

func utcDateStamp(t time.Time) string {
	return t.UTC().Format("20060102")
}

// openForDate switches to the log file for the given UTC date stamp, closing any previous one.
// Once the writer is running only its goroutine calls it (from writeNow, without a.mu);
// newAuditor calls it before the auditor is shared.
func (a *Auditor) openForDate(stamp string) error {
	path := filepath.Join(a.dir, fmt.Sprintf("gateway-%s.jsonl", stamp))
	// Read-write so writeNow can look at the end of the file before it appends.
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return fmt.Errorf("gateway: opening audit file %q: %w", path, err)
	}
	if a.file != nil {
		_ = a.file.Close()
	}
	a.file = f
	a.current = stamp
	return nil
}

// Close drains every caller's queue, stops the writer and closes the file. It drains rather than
// abandons because a decision allowed on the promise of a record must not lose it to a shutdown.
//
// The order matters: shut the gate, wait for the senders already through it, and only then close
// every queue, so no send meets a closed queue and no accepted row goes unwritten. A caller
// arriving after the gate is shut is refused (ErrAuditClosed), not dropped: a decision with no
// record is not a decision this gateway takes.
func (a *Auditor) Close() error {
	a.mu.Lock()
	if a.closed {
		a.mu.Unlock()
		return nil
	}
	a.closed = true
	stopped := a.stopped
	a.mu.Unlock()

	if stopped != nil {
		// A sender leaves at its deadline, except one whose decision row the writer has already
		// taken: that one waits out its write with no bound, so this wait is as long as the
		// slowest such write. A fact sender leaves at its deadline even with its row taken, and
		// the row is still written. Only then is it safe to close the queues.
		a.inFlight.Wait()
		a.mu.Lock()
		for _, cq := range a.callers {
			close(cq.queue)
		}
		a.mu.Unlock()
		// Wake the dispatcher so it sees the closed queues now, not after fairnessPollInterval.
		a.signal()
		<-stopped
	}

	// The file is the writer's until the writer has stopped: closing it earlier would pull it
	// from under a row still being written.
	a.mu.Lock()
	defer a.mu.Unlock()
	file := a.file
	a.file = nil
	if file == nil {
		return nil
	}
	return file.Close()
}
