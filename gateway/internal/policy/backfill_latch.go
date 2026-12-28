package policy

import (
	"log"
	"os"
	"path/filepath"
	"sync"

	"openassist/gateway/internal/ledgerfile"
	"openassist/gateway/internal/provenance"
)

// THE ONE-TIME VOUCHING FOR OLD ROWS IS LATCHED HERE, in the sentinel's own state (`<audit-dir>/backfill-closed`, beside the taint ledger, on a volume the agent does not mount).
// Nothing the agent can write (its tables, its columns, `schema_version`) may decide who is trusted, so the console does not decide when "once" is: it asks at every start and the
// sentinel says no after the first of two things, the console's last batch (`done`) or the first turn begun under this key (the agent is live and writing from then on). The latch
// is durable, because a sentinel that forgot it on a restart would vouch, at the console's next start, for whatever the agent wrote while it was down.
var (
	backfillMu     sync.Mutex
	backfillDir    string
	backfillClosed bool
	backfillLoaded bool
	// backfillWritten is whether the file is on disk, apart from backfillClosed (which is true the moment the latch shuts in memory): a write that failed once is tried again by every later
	// CloseBackfill (each turn begun makes one), so a restart after the disk came back still reads closed.
	backfillWritten bool
)

// setBackfillLatchDir is called by SetTaintLedgerDir: the ledgers and the latch live and move together. An empty dir keeps the latch in memory only (the unit suite).
func setBackfillLatchDir(dir string) {
	backfillMu.Lock()
	defer backfillMu.Unlock()
	backfillDir, backfillClosed, backfillLoaded, backfillWritten = dir, false, false, false
}

func backfillLatchPath() string {
	if backfillDir == "" {
		return ""
	}
	return filepath.Join(backfillDir, "backfill-closed")
}

// loadBackfillLatchLocked reads the latch once per process. ANYTHING AT THE PATH, or a path that cannot be looked at, reads as closed: the only way to a wrong answer is open.
func loadBackfillLatchLocked() {
	if backfillLoaded {
		return
	}
	backfillLoaded = true
	if path := backfillLatchPath(); path != "" {
		if _, err := os.Stat(path); !os.IsNotExist(err) {
			backfillClosed, backfillWritten = true, true
		}
	}
}

// BackfillOpen reports whether the one-time vouching for old rows may still be asked for.
func BackfillOpen() bool {
	backfillMu.Lock()
	defer backfillMu.Unlock()
	loadBackfillLatchLocked()
	return !backfillClosed
}

// CloseBackfill shuts the latch for good, in memory first (a write that fails cannot reopen it for this process) and then on disk, and says why the disk refused. THE WRITE IS TRIED AGAIN BY EVERY
// LATER CALL until it lands (a turn begun calls it), so a disk that refused once and came back is not a restart that reopens the door. With no key there is nothing to vouch with and nothing is
// latched: a key added later finds the door open for the one start that follows.
func CloseBackfill() error {
	if provenance.New(approvalKey()) == nil {
		return nil
	}
	backfillMu.Lock()
	defer backfillMu.Unlock()
	loadBackfillLatchLocked()
	backfillClosed = true
	path := backfillLatchPath()
	if path == "" || backfillWritten {
		return nil
	}
	// 0640 and a directory made 0750, as every ledger beside it: the volume initializer holds the audit volume to one mode (`deploy/volume-init.py`), and a file made otherwise changes on its second run.
	err := os.MkdirAll(filepath.Dir(path), 0o750)
	if err == nil {
		err = ledgerfile.WriteFile(path+".tmp", path, []byte("closed\n"), 0o640)
	}
	if err != nil {
		log.Printf("openassist-gateway: the one-time vouching for old rows is closed in memory but could not be written (%v); a restart before it is written reopens it", err)
		return err
	}
	backfillWritten = true
	return nil
}

// forgetBackfillLatch is for tests: each starts from a sentinel that has vouched for nothing and begun nothing.
func forgetBackfillLatch() {
	backfillMu.Lock()
	defer backfillMu.Unlock()
	backfillClosed, backfillLoaded, backfillWritten = false, false, false
	if path := backfillLatchPath(); path != "" {
		_ = os.Remove(path)
		_ = os.Remove(path + ".tmp")
	}
}
