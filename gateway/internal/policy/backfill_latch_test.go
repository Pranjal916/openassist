package policy

import (
	"os"
	"path/filepath"
	"testing"
)

// THE ONE-TIME VOUCHING FOR OLD ROWS IS LATCHED IN THE SENTINEL'S OWN STATE, never in a table the agent can write. These hold the latch itself: open at first, closed for good
// by the first call that closes it, durable across a restart, and shut where it cannot be looked at.

func TestTheBackfillLatchIsOpenOnceAndClosedForGood(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	t.Setenv(approvalKeyEnv, "a-key-for-the-latch")
	dir := t.TempDir()
	SetTaintLedgerDir(dir)

	if !BackfillOpen() {
		t.Fatal("a sentinel that has not vouched for old rows and has begun no turn refuses to")
	}
	if err := CloseBackfill(); err != nil {
		t.Fatalf("closing the latch: %v", err)
	}
	if BackfillOpen() {
		t.Fatal("the latch is still open after it was closed")
	}

	// A restart: the in-memory state is gone, the file is not.
	SetTaintLedgerDir(dir)
	if BackfillOpen() {
		t.Fatal("a restart reopened the latch: the agent could write a row while the sentinel was down and have it vouched for when the console came back")
	}
}

// The volume initializer holds the audit volume to one mode on every run (`deploy/volume-init.py`): a latch file made with another changes on its second run, which the journey's
// "a second run of the volume initializer changes no owner or mode" wall caught.
func TestTheBackfillLatchFileIsMadeWithTheModeOfTheLedgersBesideIt(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	t.Setenv(approvalKeyEnv, "a-key-for-the-latch")
	dir := t.TempDir()
	SetTaintLedgerDir(dir)
	if err := CloseBackfill(); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(filepath.Join(dir, "backfill-closed"))
	if err != nil {
		t.Fatal(err)
	}
	if got := info.Mode().Perm(); got != 0o640 {
		t.Errorf("the latch file is mode %o, want 640 as the taint ledger's", got)
	}
	if _, err := os.Stat(filepath.Join(dir, "backfill-closed.tmp")); !os.IsNotExist(err) {
		t.Errorf("the latch left its temporary file behind (%v)", err)
	}
}

func TestTheBackfillLatchIsShutWhereItsFileCannotBeLookedAt(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	t.Setenv(approvalKeyEnv, "a-key-for-the-latch")
	dir := t.TempDir()
	SetTaintLedgerDir(dir)
	// A directory where the file should be: Stat finds it, and what is there is not a thing this process wrote. Strict: closed.
	if err := os.Mkdir(filepath.Join(dir, "backfill-closed"), 0o700); err != nil {
		t.Fatal(err)
	}
	SetTaintLedgerDir(dir)
	if BackfillOpen() {
		t.Fatal("the latch read as open though something sits where its file does")
	}
}

func TestWithNoKeyNothingLatches(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	t.Setenv(approvalKeyEnv, "")
	SetTaintLedgerDir(t.TempDir())
	if err := CloseBackfill(); err != nil {
		t.Fatal(err)
	}
	if !BackfillOpen() {
		t.Fatal("a deployment with no key closed the latch: adding a key later would find old rows never vouched for")
	}
}

// A write that fails once must not be the last try: the latch is closed in memory so the process refuses, but a restart before the file lands reads it open. Every later close (each turn begun makes one)
// writes it again until it is there.
func TestTheBackfillLatchFileIsWrittenAgainAfterAFailedWriteAndThenSurvivesARestart(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("a root process writes into a directory it was told not to")
	}
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	t.Setenv(approvalKeyEnv, "a-key-for-the-latch")
	dir := t.TempDir()
	SetTaintLedgerDir(dir)
	if err := os.Chmod(dir, 0o500); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(dir, 0o700) })

	if err := CloseBackfill(); err == nil {
		t.Fatal("the write into a directory that cannot be written said it worked")
	}
	if BackfillOpen() {
		t.Fatal("a failed write reopened the latch in this process")
	}
	if _, err := os.Stat(filepath.Join(dir, "backfill-closed")); !os.IsNotExist(err) {
		t.Fatalf("the file exists though nothing could be written (%v)", err)
	}

	if err := os.Chmod(dir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := CloseBackfill(); err != nil {
		t.Fatalf("the next close did not write the file once the disk allowed it: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dir, "backfill-closed")); err != nil {
		t.Fatalf("the latch file is not there after the retry: %v", err)
	}
	SetTaintLedgerDir(dir)
	if BackfillOpen() {
		t.Fatal("a restart after the retry reopened the latch")
	}
}
