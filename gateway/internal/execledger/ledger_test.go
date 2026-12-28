package execledger

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

func openLedger(t *testing.T, dir string) *Ledger {
	t.Helper()
	l, err := OpenLedger(dir)
	if err != nil {
		t.Fatalf("opening the ledger: %v", err)
	}
	t.Cleanup(func() { l.Close() })
	return l
}

// A CALL THAT HAS RUN DOES NOT RUN AGAIN.
//
// The plainest case, and the reason the file exists: a caller whose connection dropped
// retries, and the command must not happen twice. `rm -rf` twice is survivable; a push, a
// send or a payment is not.
func TestACallThatHasRunDoesNotRunAgain(t *testing.T) {
	l := openLedger(t, t.TempDir())

	if verdict, _, err := l.Begin("call-1"); err != nil || verdict != Proceed {
		t.Fatalf("a fresh call got %v (%v)", verdict, err)
	}
	if err := l.Finish("call-1", 0, false, false); err != nil {
		t.Fatalf("finishing: %v", err)
	}

	verdict, prior, err := l.Begin("call-1")
	if err != nil {
		t.Fatalf("asking again: %v", err)
	}
	if verdict != Already {
		t.Errorf("a completed call got %v, and running it twice is what this prevents", verdict)
	}
	if prior.ExitCode != 0 || prior.State != stateCompleted {
		t.Errorf("the ledger remembers %+v, which is not how the call ended", prior)
	}
}

// THE RECORD IS ON DISK, SYNCED, BEFORE THE CALL IS DISPATCHED.
//
// Written afterwards, a crash between the fork and the record leaves a call that RAN and is
// not remembered — and the retry that follows runs it a second time. This asserts the file
// itself, not the in-memory map, because the map is the thing that does not survive.
func TestTheRecordIsOnDiskBeforeTheCallIsDispatched(t *testing.T) {
	dir := t.TempDir()
	l := openLedger(t, dir)

	if _, _, err := l.Begin("call-1"); err != nil {
		t.Fatalf("beginning: %v", err)
	}

	body, err := os.ReadFile(filepath.Join(dir, "executions"))
	if err != nil {
		t.Fatalf("the ledger file does not exist after Begin returned: %v", err)
	}
	var row struct {
		ID    string `json:"id"`
		State string `json:"state"`
	}
	first := strings.SplitN(strings.TrimSpace(string(body)), "\n", 2)[0]
	if err := json.Unmarshal([]byte(first), &row); err != nil {
		t.Fatalf("the row on disk does not parse: %v (%q)", err, first)
	}
	if row.ID != "call-1" || row.State != statePending {
		t.Errorf("on disk before dispatch: %+v, and it must say this call is in flight", row)
	}
}

// A CALL IN FLIGHT WHEN THE PROCESS DIED IS NEVER RETRIED.
//
// Nothing on disk can say which side of the fork the process died on, so "it may already
// have happened" is read as "it did". The cost is a call that has to be asked for again by
// a person; the alternative cost is an irreversible act performed twice by a machine.
func TestACallInFlightWhenTheProcessDiedIsNeverRetried(t *testing.T) {
	dir := t.TempDir()

	first := openLedger(t, dir)
	if _, _, err := first.Begin("call-1"); err != nil {
		t.Fatalf("beginning: %v", err)
	}
	// No Finish: this is the process dying between writing the row and coming back.
	if err := first.Close(); err != nil {
		t.Fatalf("closing: %v", err)
	}

	second := openLedger(t, dir)
	verdict, _, err := second.Begin("call-1")
	if err != nil {
		t.Fatalf("asking after the restart: %v", err)
	}
	if verdict != Unknown {
		t.Errorf("a call that was in flight across a restart got %v. It may have run, and "+
			"nothing here can find out.", verdict)
	}

	// And the refusal is durable rather than something this process happens to remember.
	if err := second.Close(); err != nil {
		t.Fatalf("closing: %v", err)
	}
	third := openLedger(t, dir)
	if verdict, _, _ := third.Begin("call-1"); verdict != Unknown {
		t.Errorf("after a second restart the same call got %v — the refusal was only in "+
			"memory, so it is one reboot from being retried", verdict)
	}
}

// THE SAME CALL ARRIVING TWICE AT ONCE IS DISPATCHED ONCE.
//
// Two requests racing is the ordinary shape of a retry: the client gave up on the first,
// and the first had not finished. Run under -race, which is where a map guarded by nothing
// would show.
func TestTheSameCallArrivingTwiceAtOnceIsDispatchedOnce(t *testing.T) {
	l := openLedger(t, t.TempDir())

	const racers = 16
	var wg sync.WaitGroup
	verdicts := make([]Verdict, racers)
	start := make(chan struct{})
	for i := range racers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			<-start
			verdict, _, err := l.Begin("call-1")
			if err != nil {
				t.Errorf("racer %d: %v", i, err)
			}
			verdicts[i] = verdict
		}()
	}
	close(start)
	wg.Wait()

	proceeds := 0
	for _, verdict := range verdicts {
		switch verdict {
		case Proceed:
			proceeds++
		case InFlight:
		default:
			t.Errorf("a racer got %v, which is neither dispatch nor a duplicate", verdict)
		}
	}
	if proceeds != 1 {
		t.Errorf("%d of %d racers were told to dispatch, and exactly one may be",
			proceeds, racers)
	}
}

// ONLY ONE PROCESS IS THE EXECUTOR.
//
// Two gateways over one data directory would each hold their own idea of what is in flight,
// and a duplicate would be invisible to both — the file would be there and would answer
// nothing. The second one refuses to start rather than starting blind.
func TestOnlyOneProcessIsTheExecutor(t *testing.T) {
	dir := t.TempDir()
	openLedger(t, dir)

	second, err := OpenLedger(dir)
	if err == nil {
		second.Close()
		t.Fatal("a second executor opened the same ledger; neither can see the other's " +
			"calls in flight, so a duplicate passes both")
	}
	if !errors.Is(err, ErrLedgerHeld) {
		t.Errorf("the second executor was refused with %v rather than the reason", err)
	}
}

// A FINISHED CALL IS FORGOTTEN; AN UNFINISHED ONE IS NOT, WHATEVER ITS AGE.
//
// The retention window keeps the file a working record rather than a history. It must never
// reach a pending row: forgetting one turns a call that crashed mid-dispatch back into a
// call that may be retried, a week later and silently.
func TestTheRetentionWindowNeverForgetsACallThatWasInFlight(t *testing.T) {
	dir := t.TempDir()
	old := time.Now().Add(-30 * 24 * time.Hour).UnixMilli()

	rows := strings.Join([]string{
		`{"id":"finished-long-ago","state":"completed","exit_code":0,"at":` +
			itoa64(old) + `}`,
		`{"id":"in-flight-long-ago","state":"pending","at":` + itoa64(old) + `}`,
	}, "\n") + "\n"
	if err := os.WriteFile(filepath.Join(dir, "executions"), []byte(rows), 0o600); err != nil {
		t.Fatalf("seeding the ledger: %v", err)
	}

	l := openLedger(t, dir)

	if verdict, _, _ := l.Begin("finished-long-ago"); verdict != Proceed {
		t.Errorf("a call that completed a month ago got %v; the window is meant to let it "+
			"go so the file stays a working record", verdict)
	}
	if verdict, _, _ := l.Begin("in-flight-long-ago"); verdict != Unknown {
		t.Errorf("a call that was in flight a month ago got %v. Age does not make an "+
			"unrecoverable dispatch safe to repeat.", verdict)
	}
}

// A TORN LAST LINE IS A POWER CUT, AND THE GATEWAY COMES UP.
//
// `append` writes one line and syncs it. A machine losing power mid-write therefore leaves a
// partial line at the END of the file and nowhere else, which is the one shape a crash can
// produce. Refusing to start on it makes a power cut a permanent outage repaired only by
// hand-editing the file, and there is no flag or tool that does it.
//
// The two other append-only records in this binary already skip a torn line for this reason
// — the audit chain seeds from raw bytes so a torn final line still hashes, and the holds
// file skips one and costs a refusal on that call. A third store reasoning about the same
// power cut and reaching the opposite answer is the disagreement, not the policy.
//
// What is lost is the knowledge that one call was outstanding, so it is reported rather than
// swallowed: the caller logs it, and `replay` rewrites the file without the torn tail so the
// next start is clean.
func TestATornLastLineIsRecoveredRatherThanFatal(t *testing.T) {
	dir := t.TempDir()
	// Recent, so the retention window keeps it: this test is about the tear, not about age.
	now := time.Now().UnixMilli()
	torn := fmt.Sprintf(`{"id":"call-1","state":"completed","at":%d}`, now) +
		"\n" + `{"id":"call-2","sta`
	if err := os.WriteFile(filepath.Join(dir, "executions"), []byte(torn), 0o600); err != nil {
		t.Fatalf("seeding the ledger: %v", err)
	}

	l, err := OpenLedger(dir)
	if err != nil {
		t.Fatalf("a power cut left a torn last line and the gateway refused to start: %v", err)
	}
	if l.Recovered() == "" {
		t.Error("the torn line was dropped silently; a call that was outstanding is exactly " +
			"the thing an operator has to be told about")
	}
	// The readable row survived the recovery.
	if verdict, _, _ := l.Begin("call-1"); verdict != Already {
		t.Errorf("the line before the tear was lost too: call-1 got %v, so a completed call "+
			"is no longer recognised and would run a second time", verdict)
	}
	l.Close()

	// replay rewrites the file, so the tear is gone and a restart has nothing to report.
	again, err := OpenLedger(dir)
	if err != nil {
		t.Fatalf("reopening a ledger that had already recovered: %v", err)
	}
	defer again.Close()
	if again.Recovered() != "" {
		t.Errorf("the tear survived the rewrite and is reported on every start: %q",
			again.Recovered())
	}
}

// A TORN LINE IN THE MIDDLE STILL STOPS IT.
//
// Only the last line can be torn by a crash. Damage anywhere else means the file was edited,
// truncated or corrupted by something other than an interrupted append, and the ledger can no
// longer say which calls are outstanding. That is the case the hard error was written for, and
// it keeps it.
func TestATornLineInTheMiddleStillStopsIt(t *testing.T) {
	dir := t.TempDir()
	torn := `{"id":"call-1","state":"pending","at":1}` + "\n" +
		`{"id":"call-2","sta` + "\n" +
		`{"id":"call-3","state":"completed","at":2}` + "\n"
	if err := os.WriteFile(filepath.Join(dir, "executions"), []byte(torn), 0o600); err != nil {
		t.Fatalf("seeding the ledger: %v", err)
	}

	l, err := OpenLedger(dir)
	if err == nil {
		l.Close()
		t.Fatal("a ledger damaged in the middle opened anyway, so the gateway is acting on " +
			"a record it could not finish reading")
	}
}

// A FRAGMENT LEFT BY A FAILED APPEND DOES NOT TURN THE NEXT RESTART INTO A CRASH LOOP.
//
// A write cut short by a full disk fails its append but leaves part of a line behind. The next
// append used to land on that fragment, so the bad line was no longer the last one, `replay`
// refused it as damage by something other than a crash, and every start after that failed until
// someone hand-edited the file (or, with only one row after it, skipped the glued line as a torn
// tail and forgot that call). Nothing the ledger acknowledged may be lost on the way: the
// fragment belonged to a call that was refused, so it is dropped, and every whole row stays.
func TestARowAppendedAfterAFailedWriteLandsOnItsOwnLine(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "executions")
	l := openLedger(t, dir)
	if verdict, _, err := l.Begin("call-1"); verdict != Proceed || err != nil {
		t.Fatalf("call-1: %v, %v", verdict, err)
	}
	if err := l.Finish("call-1", 0, false, false); err != nil {
		t.Fatalf("finishing call-1: %v", err)
	}

	// What an append cut short by ENOSPC leaves: the start of a row and no newline.
	f, err := os.OpenFile(path, os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening the ledger to stage the fragment: %v", err)
	}
	if _, err := f.WriteString(`{"id":"call-2","state":"pen`); err != nil {
		t.Fatalf("staging the fragment: %v", err)
	}
	f.Close()

	if verdict, _, err := l.Begin("call-3"); verdict != Proceed || err != nil {
		t.Fatalf("an append after a fragment: %v, %v", verdict, err)
	}
	if err := l.Finish("call-3", 0, false, false); err != nil {
		t.Fatalf("finishing call-3: %v", err)
	}
	l.Close()

	again, err := OpenLedger(dir)
	if err != nil {
		t.Fatalf("the gateway cannot start after a failed append and a later good one: %v", err)
	}
	defer again.Close()
	if verdict, _, _ := again.Begin("call-1"); verdict != Already {
		t.Errorf("call-1 completed before the fragment and is now %v, so it would run twice", verdict)
	}
	if verdict, _, _ := again.Begin("call-3"); verdict != Already {
		t.Errorf("call-3 completed after the fragment and is now %v, so it would run twice", verdict)
	}
}

// AFTER A POWER CUT THE NEXT APPEND STARTS ON ITS OWN LINE. The restart rewrites the file without
// the torn tail, so the first row written after it cannot join it; the rows before it stay.
func TestTheFirstAppendAfterATornRestartLandsOnItsOwnLine(t *testing.T) {
	dir := t.TempDir()
	torn := fmt.Sprintf(`{"id":"call-1","state":"completed","at":%d}`, time.Now().UnixMilli()) +
		"\n" + `{"id":"call-2","sta`
	if err := os.WriteFile(filepath.Join(dir, "executions"), []byte(torn), 0o600); err != nil {
		t.Fatalf("seeding the ledger: %v", err)
	}
	l := openLedger(t, dir)
	if verdict, _, err := l.Begin("call-3"); verdict != Proceed || err != nil {
		t.Fatalf("an append after the restart: %v, %v", verdict, err)
	}
	l.Close()

	again, err := OpenLedger(dir)
	if err != nil {
		t.Fatalf("the ledger does not reopen: %v", err)
	}
	defer again.Close()
	if again.Recovered() != "" {
		t.Errorf("the second start still reports damage: %q", again.Recovered())
	}
	if verdict, _, _ := again.Begin("call-1"); verdict != Already {
		t.Errorf("call-1 was lost across the restart: %v", verdict)
	}
	if verdict, _, _ := again.Begin("call-3"); verdict != Unknown {
		t.Errorf("call-3 was in flight when the process stopped and is now %v, want %v", verdict, Unknown)
	}
}

// A COMPACTION IS ON DISK BEFORE IT REPLACES THE RECORD.
//
// `os.WriteFile` then `os.Rename` leaves the new file's data in the page cache. A power cut after
// the rename can then leave the directory pointing at an empty `executions`, which erases the
// record that a call was never to be retried. The file is synced before it is renamed into place
// and the directory after, so the swap itself outlives the cut.
func TestACompactionIsSyncedBeforeAndAfterTheRename(t *testing.T) {
	dir := t.TempDir()
	l := openLedger(t, dir)
	if _, _, err := l.Begin("call-1"); err != nil {
		t.Fatalf("call-1: %v", err)
	}
	l.Close()

	var steps []string
	ledgerfile.Observe = func(event, path string) { steps = append(steps, event+" "+filepath.Base(path)) }
	t.Cleanup(func() { ledgerfile.Observe = nil })

	openLedger(t, dir) // replay compacts
	want := "sync executions.compacting, rename executions.compacting, syncdir " + filepath.Base(dir)
	if got := strings.Join(steps, ", "); got != want {
		t.Errorf("the compaction did %q, want %q", got, want)
	}
}

// A CALL WITH NO ID IS REFUSED RATHER THAN RUN UNRECOGNISABLY.
func TestACallWithNoIdIsRefused(t *testing.T) {
	l := openLedger(t, t.TempDir())
	for _, id := range []string{"", "   ", "\t\n"} {
		if _, _, err := l.Begin(id); err == nil {
			t.Errorf("a call identified by %q was accepted; nothing could recognise its "+
				"retry", id)
		}
	}
}

func itoa64(n int64) string {
	if n == 0 {
		return "0"
	}
	negative := n < 0
	if negative {
		n = -n
	}
	var digits []byte
	for n > 0 {
		digits = append([]byte{byte('0' + n%10)}, digits...)
		n /= 10
	}
	if negative {
		return "-" + string(digits)
	}
	return string(digits)
}
