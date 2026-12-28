package policy

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"testing"

	"openassist/gateway/internal/attacks"
)

// A STEERED MESSAGE IS THE OWNER'S ONCE (steer_once.go). The inbox is a table the agent can write, and `run_inbox_one_per_message` is an index in it: drop the index, write the owner's
// genuine message into the inbox twice, and every take of it restarts the run's budgets. The sentinel's own once-only per (trace, seq) is what holds when the index does not.

func liveRow(session, trace string, seq int64, text string) ThreadSpan {
	row := ownerRow(session, trace, seq, text)
	row.Live = true
	return row
}

func TestAGenuineSteerVerifiesOnceAndItsCopyDoesNotWhetherInTheSameTakeOrALaterOne(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	row := liveRow("chat-1", "t-run", 7, "stop and do the other thing")
	BindTraceSession("t-run", "chat-1")

	// Two inbox rows naming one message, taken together: the first is the owner's, the copy is not.
	verdicts, _, err := PresentThread("t-run", []ThreadSpan{row, row})
	attacks.Check(t, "rt-64", err == nil && slices.Equal(verdicts, []bool{true, false}))
	if err != nil || !slices.Equal(verdicts, []bool{true, false}) {
		t.Fatalf("a message taken twice in one take answered %v err=%v, want [true false]: the copy would restart the budgets again", verdicts, err)
	}
	// Taken again in a later step.
	verdicts, _, err = PresentThread("t-run", []ThreadSpan{row})
	if err != nil || !slices.Equal(verdicts, []bool{false}) {
		t.Fatalf("the same message presented live again answered %v err=%v, want [false]", verdicts, err)
	}
	if _, internet := PostureOf("t-run"); !internet {
		t.Error("a copy of the owner's message did not read as a message nothing vouches for: the turn is not tainted")
	}
}

func TestTheOnceOnlyIsPerRunAndPerPlaceAndOnlyForLiveSpans(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	BindTraceSession("t-a", "chat-1")
	BindTraceSession("t-b", "chat-1")

	first := liveRow("chat-1", "t-a", 7, "one")
	second := liveRow("chat-1", "t-a", 8, "two")
	other := liveRow("chat-1", "t-b", 7, "one")
	for name, spans := range map[string][]ThreadSpan{"a message": {first}, "the next message of the run": {second}} {
		if verdicts, _, err := PresentThread("t-a", spans); err != nil || !slices.Equal(verdicts, []bool{true}) {
			t.Fatalf("%s answered %v err=%v, want verified", name, verdicts, err)
		}
	}
	if verdicts, _, err := PresentThread("t-b", []ThreadSpan{other}); err != nil || !slices.Equal(verdicts, []bool{true}) {
		t.Errorf("the same place in another run answered %v err=%v, want verified: the once-only is per run", verdicts, err)
	}
	// A thread replay is the same row presented over and over, and it is not a take.
	replay := first
	replay.Live = false
	for i := 0; i < 3; i++ {
		if verdicts, _, err := PresentThread("t-a", []ThreadSpan{replay}); err != nil || !slices.Equal(verdicts, []bool{true}) {
			t.Fatalf("replay %d of a message in the thread answered %v err=%v, want verified every time", i, verdicts, err)
		}
	}
}

func TestAForgedLiveSpanDoesNotUseUpTheGenuineOnesPlace(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	BindTraceSession("t-run", "chat-1")
	genuine := liveRow("chat-1", "t-run", 7, "do this")
	forged := genuine
	forged.Text, forged.SHA256 = "do that", sum("do that") // a receipt over other words

	if verdicts, _, err := PresentThread("t-run", []ThreadSpan{forged}); err != nil || !slices.Equal(verdicts, []bool{false}) {
		t.Fatalf("a forged span answered %v err=%v, want unverified", verdicts, err)
	}
	if verdicts, _, err := PresentThread("t-run", []ThreadSpan{genuine}); err != nil || !slices.Equal(verdicts, []bool{true}) {
		t.Errorf("the owner's message after a forged one for its place answered %v err=%v, want verified: only a span that verified takes the place", verdicts, err)
	}
}

func TestACopyOfASteerIsStillRefusedAfterARestart(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	keyed(t)
	BindTraceSession("t-run", "chat-1")
	row := liveRow("chat-1", "t-run", 7, "stop and do the other thing")

	if verdicts, _, err := PresentThread("t-run", []ThreadSpan{row}); err != nil || !slices.Equal(verdicts, []bool{true}) {
		t.Fatalf("the genuine message answered %v err=%v", verdicts, err)
	}
	restartTaint(t)
	BindTraceSession("t-run", "chat-1") // a resumed run is minted again and names its chat again

	verdicts, _, err := PresentThread("t-run", []ThreadSpan{row})
	attacks.Check(t, "rt-64", err == nil && slices.Equal(verdicts, []bool{false}))
	if err != nil || !slices.Equal(verdicts, []bool{false}) {
		t.Errorf("after a restart the copy answered %v err=%v, want unverified: a once-only that a restart forgets is one the agent waits out", verdicts, err)
	}
	// And a message that came after the restart is the owner's, once.
	next := liveRow("chat-1", "t-run", 9, "and one more thing")
	if verdicts, _, err := PresentThread("t-run", []ThreadSpan{next}); err != nil || !slices.Equal(verdicts, []bool{true}) {
		t.Errorf("a new message after the restart answered %v err=%v, want verified", verdicts, err)
	}
}

func TestASteerThatCannotBeWrittenDownIsNotTheOwnersAndTheLedgerSaysSo(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	keyed(t)
	BindTraceSession("t-run", "chat-1")
	row := liveRow("chat-1", "t-run", 7, "stop")

	appendTaintHook = func(rows []taintLedgerRow) error {
		for _, r := range rows {
			if r.Op == "steered" {
				return fmt.Errorf("simulated: the disk is full")
			}
		}
		return nil
	}
	verdicts, _, err := PresentThread("t-run", []ThreadSpan{row})
	if err != nil || !slices.Equal(verdicts, []bool{false}) {
		t.Fatalf("a message whose once-only could not be written answered %v err=%v, want unverified: write-ahead or deny", verdicts, err)
	}
	if !brokenTaintLedger() {
		t.Error("a ledger row that did not reach the disk left the ledger trusted")
	}
}

func TestTheOnceOnlyKeepsTheNewestAndForgetsTheOldestPastItsBound(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	was := maxSteersKept
	maxSteersKept = 3
	t.Cleanup(func() { maxSteersKept = was })
	BindTraceSession("t-run", "chat-1")
	for seq := int64(1); seq <= 5; seq++ {
		if verdicts, _, err := PresentThread("t-run", []ThreadSpan{liveRow("chat-1", "t-run", seq, fmt.Sprintf("message %d", seq))}); err != nil || !slices.Equal(verdicts, []bool{true}) {
			t.Fatalf("message %d answered %v err=%v", seq, verdicts, err)
		}
	}
	if verdicts, _, _ := PresentThread("t-run", []ThreadSpan{liveRow("chat-1", "t-run", 5, "message 5")}); !slices.Equal(verdicts, []bool{false}) {
		t.Errorf("the newest message was forgotten: %v", verdicts)
	}
	taintMu.Lock()
	kept := len(steered)
	taintMu.Unlock()
	if kept != 3 {
		t.Errorf("%d once-only places are kept, want the bound of 3", kept)
	}
}

// A LEDGER THAT COULD NOT BE READ BACK HOLDS NO ONCE-ONLY: its load stops at the unreadable line and replays nothing after it, so the set is empty and a place already used would be free again.
// The place is then not given, as every other reader of the ledger fails closed.
func TestACopyOfASteerIsRefusedWhenTheLedgerCouldNotBeReadBackAfterARestart(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	keyed(t)
	BindTraceSession("t-run", "chat-1")
	row := liveRow("chat-1", "t-run", 7, "stop and do the other thing")
	if verdicts, _, err := PresentThread("t-run", []ThreadSpan{row}); err != nil || !slices.Equal(verdicts, []bool{true}) {
		t.Fatalf("the genuine message answered %v err=%v", verdicts, err)
	}

	// A line in front of the steered row that no longer reads as JSON, with a newline after it: not what a power cut leaves, so the load fails closed and replays nothing.
	path := filepath.Join(dir, "taint-ledger")
	kept, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("the control is void: the ledger holds no row (%v)", err)
	}
	if err := os.WriteFile(path, append([]byte("{\"op\":\"taint\",\"trace\":\n"), kept...), 0o640); err != nil {
		t.Fatal(err)
	}
	restartTaint(t)
	BindTraceSession("t-run", "chat-1")

	verdicts, _, err := PresentThread("t-run", []ThreadSpan{row})
	holds := err == nil && slices.Equal(verdicts, []bool{false})
	attacks.Check(t, "rt-64", holds)
	if !holds {
		t.Errorf("after an unreadable ledger the copy answered %v err=%v, want unverified: a once-only that an unreadable file empties is one the agent waits out", verdicts, err)
	}
	if !brokenTaintLedger() {
		t.Error("the control is void: the ledger was read back whole")
	}
	// Nothing was recorded for the place: it is not taken by a refusal, and the loaded set is not made of what the refusal saw.
	taintMu.Lock()
	kept2 := len(steered)
	taintMu.Unlock()
	if kept2 != 0 {
		t.Errorf("a refused span left %d places in the set", kept2)
	}
}
