package execledger

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

// Verdict is what the ledger says about a call that has been asked for.
type Verdict int

const (
	// Proceed: this call has not been seen. It is recorded as in flight before it runs.
	Proceed Verdict = iota
	// InFlight: the same call is running right now, in this process.
	InFlight
	// Already: the same call ran to completion and must not run again.
	Already
	// Unknown: the same call was in flight when a previous process stopped. Whether it
	// ran cannot be recovered, so it is never retried.
	Unknown
)

func (v Verdict) String() string {
	switch v {
	case Proceed:
		return "proceed"
	case InFlight:
		return "in flight"
	case Already:
		return "already ran"
	case Unknown:
		return "dispatched, outcome unrecoverable"
	}
	return "unrecognised"
}

// Outcome is what the ledger remembers about a finished call.
//
// IT DOES NOT HOLD THE OUTPUT, and that is a decision rather than an omission. Storing it
// would make a repeat of a completed call answer identically, which is what idempotency
// ordinarily means. It would also put command output — which is whatever the child read,
// including anything it read out of a file — in a second place on disk, kept for the life of
// the retention window, when the audit log deliberately keeps only a digest. A repeat is
// rare and a leak is permanent, so the repeat is told plainly that its answer went to the
// caller that asked first.
type Outcome struct {
	State    string `json:"state"`
	ExitCode int    `json:"exit_code,omitempty"`
	TimedOut bool   `json:"timed_out,omitempty"`
	At       int64  `json:"at"`
}

const (
	statePending   = "pending"
	stateCompleted = "completed"
	stateFailed    = "failed"
)

// Ledger is the record of which calls have been dispatched, and it is what makes a repeated
// request safe.
//
// THE ORDER IS THE MECHANISM. A call is written down as in flight and the write is SYNCED
// BEFORE the command is dispatched. Written after, a crash between the fork and the record
// leaves a call that ran and is not remembered — and the retry that follows runs it again.
// `rm -rf` twice is survivable; `git push --force` twice, or a payment, is not.
//
// A PENDING ROW FOUND AT STARTUP IS NEVER RETRIED. It means a previous process died between
// writing the row and finishing the call, and nothing on disk can say which side of the fork
// it died on. The safe reading of "it may already have happened" is that it did.
//
// ONE EXECUTOR AT A TIME, held by an exclusive lock on the file for the life of the process.
// Two gateways sharing a data directory would each hold their own idea of what is in flight,
// and a duplicate would be invisible to both.
type Ledger struct {
	mu    sync.Mutex
	path  string
	lock  *os.File
	seen  map[string]Outcome
	keep  time.Duration
	clock func() time.Time
	torn  string
}

// ErrLedgerHeld is returned when another process is already the executor for this directory.
var ErrLedgerHeld = errors.New("another gateway holds the execution ledger for this data " +
	"directory; two executors cannot see each other's calls in flight")

// DefaultRetention is how long a finished call is remembered.
//
// Long enough to cover a resumed run, a restart and a retry storm; short enough that the
// file is a working record rather than a history. Unlike the approval ledger — which is a
// deny-list where forgetting a line REFUNDS a burned tap — forgetting a line here only
// costs a repeat the chance to be recognised, days after anything would retry.
const DefaultRetention = 7 * 24 * time.Hour

// OpenLedger takes the executor lock and replays the record at dir/executions.
func OpenLedger(dir string) (*Ledger, error) {
	if dir == "" {
		return nil, errors.New("the execution ledger needs a directory; without one a " +
			"repeated call cannot be recognised across a restart")
	}
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return nil, fmt.Errorf("creating the execution ledger directory: %w", err)
	}

	path := filepath.Join(dir, "executions")
	lock, err := os.OpenFile(path+".lock", os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return nil, fmt.Errorf("opening the executor lock: %w", err)
	}
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		lock.Close()
		return nil, ErrLedgerHeld
	}

	l := &Ledger{path: path, lock: lock, seen: map[string]Outcome{},
		keep: DefaultRetention, clock: time.Now}
	if err := l.replay(); err != nil {
		l.Close()
		return nil, err
	}
	return l, nil
}

// lastNonEmpty is the index of the final line with anything on it, or -1. A file ending in
// a newline has an empty string after it, so the tear is not always the last element.
func lastNonEmpty(lines []string) int {
	for i := len(lines) - 1; i >= 0; i-- {
		if strings.TrimSpace(lines[i]) != "" {
			return i
		}
	}
	return -1
}

// Recovered describes damage this ledger read past on the way up, or "" when it read cleanly.
//
// Returned rather than logged here so the one sentence reaches the operator's log in the
// caller's voice, and so a test can assert the ledger noticed rather than parsing output.
func (l *Ledger) Recovered() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.torn
}

// Close releases the executor lock.
func (l *Ledger) Close() error {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.lock == nil {
		return nil
	}
	lock := l.lock
	l.lock = nil
	_ = syscall.Flock(int(lock.Fd()), syscall.LOCK_UN)
	return lock.Close()
}

// replay reads the record, keeps the last state of each call, and rewrites the file without
// what the retention window has let go.
//
// A row still pending here belonged to a process that is gone, so it becomes failed on the
// way in: the call is never retried, and the reason it will not be is durable rather than a
// fact this process happens to remember.
func (l *Ledger) replay() error {
	body, err := os.ReadFile(l.path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("reading the execution ledger: %w", err)
	}

	cutoff := l.clock().Add(-l.keep).UnixMilli()
	lines := strings.Split(string(body), "\n")
	last := lastNonEmpty(lines)
	for i, line := range lines {
		if strings.TrimSpace(line) == "" {
			continue
		}
		var row struct {
			ID string `json:"id"`
			Outcome
		}
		if err := json.Unmarshal([]byte(line), &row); err != nil || row.ID == "" {
			// ONLY THE LAST LINE CAN BE TORN BY A CRASH. `append` writes one line and syncs
			// it, so a machine losing power mid-write leaves a partial line at the end and
			// nowhere else. Refusing to start on that shape turns a power cut into an
			// outage repaired only by hand-editing this file, and the two other
			// append-only records here already skip a torn line for the same reason.
			//
			// What it costs is the knowledge that one call was outstanding, which is why it
			// is reported rather than swallowed — and `compact` below rewrites the file
			// without it, so the next start is clean.
			if i == last {
				l.torn = fmt.Sprintf("the last line of the execution ledger was torn, which "+
					"is what a power cut leaves; a call that was in flight cannot be named "+
					"and will not be recognised if it is retried: %q", line)
				continue
			}
			// Damage anywhere else was not an interrupted append: the file was edited,
			// truncated or corrupted, and what it says about outstanding calls cannot be
			// trusted at all.
			return fmt.Errorf("the execution ledger has an unreadable line before its last, "+
				"so it was damaged by something other than a crash and cannot say which "+
				"calls are outstanding: %q", line)
		}
		if row.State != statePending && row.At < cutoff {
			continue
		}
		if row.State == statePending {
			row.State = stateFailed
		}
		l.seen[row.ID] = row.Outcome
	}
	return l.compact()
}

// Begin asks whether this call may run, and records that it is about to.
//
// The record is written and synced before this returns Proceed, so the caller dispatching
// afterwards is always dispatching something already written down.
func (l *Ledger) Begin(id string) (Verdict, Outcome, error) {
	if strings.TrimSpace(id) == "" {
		return Unknown, Outcome{}, errors.New("a call with no id cannot be recognised on a " +
			"second attempt, so it is refused rather than run unrecognisably")
	}

	l.mu.Lock()
	defer l.mu.Unlock()

	if prior, found := l.seen[id]; found {
		switch prior.State {
		case statePending:
			return InFlight, prior, nil
		case stateFailed:
			return Unknown, prior, nil
		default:
			return Already, prior, nil
		}
	}

	row := Outcome{State: statePending, At: l.clock().UnixMilli()}
	if err := l.append(id, row); err != nil {
		// A FAILED WRITE IS A REFUSAL. Proceeding here would run a call this gateway
		// cannot recognise on a second attempt, which is the whole reason the file exists.
		return Unknown, Outcome{}, err
	}
	l.seen[id] = row
	return Proceed, row, nil
}

// Finish records how a call ended. A call that never reached Begin is not recorded.
func (l *Ledger) Finish(id string, exitCode int, timedOut bool, failed bool) error {
	l.mu.Lock()
	defer l.mu.Unlock()

	prior, found := l.seen[id]
	if !found || prior.State != statePending {
		return nil
	}
	row := Outcome{State: stateCompleted, ExitCode: exitCode, TimedOut: timedOut,
		At: l.clock().UnixMilli()}
	if failed {
		row.State = stateFailed
	}
	if err := l.append(id, row); err != nil {
		return err
	}
	l.seen[id] = row
	return nil
}

// append writes one row and flushes it to the disk. Caller holds l.mu.
func (l *Ledger) append(id string, row Outcome) error {
	line, err := json.Marshal(struct {
		ID string `json:"id"`
		Outcome
	}{ID: id, Outcome: row})
	if err != nil {
		return fmt.Errorf("encoding an execution ledger row: %w", err)
	}

	file, err := os.OpenFile(l.path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o640)
	if err != nil {
		return fmt.Errorf("opening the execution ledger: %w", err)
	}
	defer file.Close()
	// A failed append can leave part of a row. Written after it, this row would make one
	// unreadable line of the two, and `replay` refuses damage anywhere but the last line, so the
	// fragment goes. A failed Begin's belonged to a call that was refused. A failed Finish's belonged
	// to a call that ran, and cutting it loses nothing: the synced pending row stays, and replay
	// turns a pending row into failed, which is never retried. A failure to cut refuses this call
	// too.
	if err := ledgerfile.TrimFragment(file); err != nil {
		return fmt.Errorf("repairing the end of the execution ledger: %w", err)
	}
	if _, err := file.Write(append(line, '\n')); err != nil {
		return fmt.Errorf("recording an execution: %w", err)
	}
	// Synced, because the whole point is surviving the process that wrote it. An append the
	// kernel has buffered is not a record that outlives a power cut.
	if err := file.Sync(); err != nil {
		return fmt.Errorf("flushing the execution ledger: %w", err)
	}
	return nil
}

// compact rewrites the file as one row per call. Caller holds l.mu, or is replay.
//
// Written to a neighbour, synced and renamed (ledgerfile.WriteFile), so a crash mid-compaction
// leaves the old file intact and a power cut after it cannot leave an empty one, which would
// erase the record that a call is never to be retried.
func (l *Ledger) compact() error {
	var buffer strings.Builder
	for id, row := range l.seen {
		line, err := json.Marshal(struct {
			ID string `json:"id"`
			Outcome
		}{ID: id, Outcome: row})
		if err != nil {
			return fmt.Errorf("encoding an execution ledger row: %w", err)
		}
		buffer.Write(line)
		buffer.WriteByte('\n')
	}

	if err := ledgerfile.WriteFile(l.path+".compacting", l.path, []byte(buffer.String()), 0o640); err != nil {
		return fmt.Errorf("replacing the execution ledger with its compaction: %w", err)
	}
	return nil
}
