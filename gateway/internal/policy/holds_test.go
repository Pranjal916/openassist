package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/ledgerfile"
)

// holdsIn points the package's process-global holds file at a directory of this test's own,
// and puts it back afterwards. The file and the map behind it are per-process, so a test
// that skipped this would read whatever the machine's gateway has recorded.
func holdsIn(t *testing.T, dir string) {
	t.Helper()
	SetHoldsDir(dir)
	t.Cleanup(func() {
		holdsMu.Lock()
		held, heldLoaded = map[string]Hold{}, false
		holdsMu.Unlock()
		SetHoldsDir("")
	})
	holdsMu.Lock()
	held, heldLoaded = map[string]Hold{}, false
	holdsMu.Unlock()
}

// THE HOLDS FILE DOES NOT GROW FOREVER.
//
// One synced line is appended every time this gateway answers `need_approval`, and the whole
// file is read into memory at startup. Nothing swept it, so the file was append-only for the
// life of the install and the read got slower every pause.
//
// A hold is only useful while the approval it belongs to can still be spent. An approval
// nobody taps expires, and a hold outliving it binds nothing — so the sweep is safe, and it
// is safe in the one direction that matters: dropping a hold can only ever REFUSE a later
// call, where dropping a spent approval id would refund a burned tap.
func TestAStaleHoldIsSweptAndALiveOneIsKept(t *testing.T) {
	dir := t.TempDir()
	holdsIn(t, dir)

	now := time.Now()
	stale := Hold{Tool: "Bash", InputSHA256: strings.Repeat("a", 64), Ns: "work",
		TsMs: now.Add(-90 * time.Hour).UnixMilli()}
	fresh := Hold{Tool: "Bash", InputSHA256: strings.Repeat("b", 64), Ns: "work",
		TsMs: now.Add(-1 * time.Hour).UnixMilli()}
	for _, h := range []Hold{stale, fresh} {
		if err := RecordHold(h); err != nil {
			t.Fatalf("recording a hold: %v", err)
		}
	}

	if err := PruneHolds(HoldRetention); err != nil {
		t.Fatalf("sweeping the holds file: %v", err)
	}

	if _, ok := HeldNow(stale.InputSHA256); ok {
		t.Error("a hold older than the retention survived the sweep, so the file still " +
			"grows for the life of the install")
	}
	if _, ok := HeldNow(fresh.InputSHA256); !ok {
		t.Error("a hold inside the retention was swept, so an approval the owner taps " +
			"after a restart is refused for having no pause behind it")
	}

	// The file itself, not only the map: the next process reads the file.
	body, err := os.ReadFile(filepath.Join(dir, "holds"))
	if err != nil {
		t.Fatalf("reading the swept file: %v", err)
	}
	if strings.Contains(string(body), stale.InputSHA256) {
		t.Error("the stale hold is gone from memory and still on disk, so a restart " +
			"brings it back")
	}
	if !strings.Contains(string(body), fresh.InputSHA256) {
		t.Error("the sweep rewrote the file without a hold that is still live")
	}
}

// A FRAGMENT FROM A FAILED APPEND IS NOT GLUED ONTO THE NEXT HOLD. A write cut short by a full disk
// leaves part of a row; the next hold used to join it into one unreadable line, which the load
// skips, so a pause the owner was really shown became a refusal after the next restart. The
// fragment is cut off and every whole hold stays.
func TestAHoldAppendedAfterAFragmentSurvivesARestart(t *testing.T) {
	dir := t.TempDir()
	holdsIn(t, dir)
	now := time.Now().UnixMilli()
	hold := func(c string) Hold {
		return Hold{Tool: "Bash", InputSHA256: strings.Repeat(c, 64), Ns: "work", TsMs: now}
	}

	if err := RecordHold(hold("1")); err != nil {
		t.Fatalf("recording a hold: %v", err)
	}
	f, err := os.OpenFile(filepath.Join(dir, "holds"), os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening the holds file to stage the fragment: %v", err)
	}
	if _, err := f.WriteString(`{"span_id":"s","tool":"Ba`); err != nil {
		t.Fatalf("staging the fragment: %v", err)
	}
	f.Close()
	for _, c := range []string{"2", "3"} {
		if err := RecordHold(hold(c)); err != nil {
			t.Fatalf("recording a hold after the fragment: %v", err)
		}
	}

	holdsMu.Lock()
	held, heldLoaded = nil, false
	holdsMu.Unlock()
	for _, c := range []string{"1", "2", "3"} {
		if _, ok := HeldNow(strings.Repeat(c, 64)); !ok {
			t.Errorf("hold %s was lost across a restart, so the tap the owner gives on it is refused", c)
		}
	}
	body, _ := os.ReadFile(filepath.Join(dir, "holds"))
	if strings.Contains(string(body), `"tool":"Ba{`) {
		t.Errorf("a hold was glued onto the fragment:\n%s", body)
	}
}

// A SWEEP IS ON DISK BEFORE IT REPLACES THE FILE. The rewritten file is synced before the rename
// and the directory after, so a power cut after boot cannot leave an empty `holds` behind (which
// would refuse every approval still waiting to be tapped).
func TestTheSweptHoldsFileIsSyncedBeforeAndAfterTheRename(t *testing.T) {
	dir := t.TempDir()
	holdsIn(t, dir)
	if err := RecordHold(Hold{Tool: "Bash", InputSHA256: strings.Repeat("c", 64), Ns: "work",
		TsMs: time.Now().UnixMilli()}); err != nil {
		t.Fatalf("recording a hold: %v", err)
	}

	var steps []string
	ledgerfile.Observe = func(event, path string) { steps = append(steps, event+" "+filepath.Base(path)) }
	t.Cleanup(func() { ledgerfile.Observe = nil })

	if err := PruneHolds(HoldRetention); err != nil {
		t.Fatalf("sweeping the holds file: %v", err)
	}
	want := "sync holds.rewriting, rename holds.rewriting, syncdir " + filepath.Base(dir)
	if got := strings.Join(steps, ", "); got != want {
		t.Errorf("the sweep did %q, want %q", got, want)
	}
}

// THE RETENTION OUTLASTS THE APPROVAL IT BELONGS TO.
//
// A hold pruned while its approval can still be spent turns a tap the owner really gave into
// a refusal. Core expires an unanswered approval after a day, so the margin here is the thing
// that keeps the sweep from ever being the reason a call stops.
func TestTheHoldRetentionOutlastsAnApproval(t *testing.T) {
	const approvalExpiry = 24 * time.Hour
	if HoldRetention <= approvalExpiry {
		t.Errorf("holds are kept %v and an approval can be spent for %v, so a hold can be "+
			"swept out from under a live tap", HoldRetention, approvalExpiry)
	}
}
