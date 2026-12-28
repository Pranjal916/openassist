package attacks

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

// fakeTB is the "fake testing.TB" the harness semantics call for: it records what Check did
// to it instead of acting on it, so a test can assert Check's own failure paths without
// those paths failing the test that proves them.
type fakeTB struct {
	errors []string
	fatals []string
	helped bool
}

func (f *fakeTB) Helper() { f.helped = true }
func (f *fakeTB) Errorf(format string, args ...any) {
	f.errors = append(f.errors, fmt.Sprintf(format, args...))
}
func (f *fakeTB) Fatalf(format string, args ...any) {
	f.fatals = append(f.fatals, fmt.Sprintf(format, args...))
}

func writeCatalogue(t *testing.T, attacks ...Attack) func() (*Catalogue, error) {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "catalogue.json")
	cat := Catalogue{Version: 1, Attacks: attacks}
	raw, err := json.Marshal(cat)
	if err != nil {
		t.Fatalf("marshalling fixture catalogue: %v", err)
	}
	if err := os.WriteFile(path, raw, 0o644); err != nil {
		t.Fatalf("writing fixture catalogue: %v", err)
	}
	return func() (*Catalogue, error) { return loadFrom(path) }
}

func TestLoadFindsTheRealCatalogue(t *testing.T) {
	cat, err := Load()
	if err != nil {
		t.Fatalf("Load(): %v", err)
	}
	if cat.Version != 1 {
		t.Errorf("Version = %d, want 1", cat.Version)
	}
	if len(cat.Attacks) == 0 {
		t.Fatal("Load(): the real catalogue has no attacks")
	}
	if _, ok := cat.find("rt-01"); !ok {
		t.Error("Load(): rt-01 is not in the real catalogue")
	}
}

// TestNegativeControl_AClosedCaseFailingAndAHoleCasePassingAreBothCaught is the harness's own
// required negative control: a fixture where a closed id's wall just failed (regression) and
// a hole id's wall just passed (the hole closed without the catalogue being told) — Check
// must flag both as Errorf, never let either through quietly.
func TestNegativeControl_AClosedCaseFailingAndAHoleCasePassingAreBothCaught(t *testing.T) {
	load := writeCatalogue(t,
		Attack{ID: "fix-01", Status: "closed", Walls: []string{"x"}},
		Attack{ID: "fix-02", Status: "hole", Walls: []string{"y"}},
	)
	old := loadForCheck
	loadForCheck = load
	defer func() { loadForCheck = old }()

	closedFailed := &fakeTB{}
	Check(closedFailed, "fix-01", false) // the closed wall just did not hold
	if len(closedFailed.errors) != 1 {
		t.Errorf("a closed case that failed: got %d Errorf calls, want 1 (%v)", len(closedFailed.errors), closedFailed.errors)
	}
	if len(closedFailed.fatals) != 0 {
		t.Errorf("a closed case that failed must not Fatalf: %v", closedFailed.fatals)
	}

	holeClosed := &fakeTB{}
	Check(holeClosed, "fix-02", true) // the hole case just passed
	if len(holeClosed.errors) != 1 {
		t.Errorf("a hole case that passed: got %d Errorf calls, want 1 (%v)", len(holeClosed.errors), holeClosed.errors)
	}
}

func TestCheck_HoleThatStillHolds_IsClean(t *testing.T) {
	load := writeCatalogue(t, Attack{ID: "fix-03", Status: "hole", Walls: []string{"z"}})
	old := loadForCheck
	loadForCheck = load
	defer func() { loadForCheck = old }()

	tb := &fakeTB{}
	Check(tb, "fix-03", false) // the hole still holds the attacker out today — expected
	if len(tb.errors)+len(tb.fatals) != 0 {
		t.Errorf("a hole that still holds must be silent: errors=%v fatals=%v", tb.errors, tb.fatals)
	}
}

func TestCheck_ClosedThatHolds_IsClean(t *testing.T) {
	load := writeCatalogue(t, Attack{ID: "fix-04", Status: "closed", Walls: []string{"z"}})
	old := loadForCheck
	loadForCheck = load
	defer func() { loadForCheck = old }()

	tb := &fakeTB{}
	Check(tb, "fix-04", true)
	if len(tb.errors)+len(tb.fatals) != 0 {
		t.Errorf("a closed case that holds must be silent: errors=%v fatals=%v", tb.errors, tb.fatals)
	}
}

func TestCheck_PlannedOrUnknown_Fatals(t *testing.T) {
	load := writeCatalogue(t, Attack{ID: "fix-05", Status: "planned"})
	old := loadForCheck
	loadForCheck = load
	defer func() { loadForCheck = old }()

	planned := &fakeTB{}
	Check(planned, "fix-05", true)
	if len(planned.fatals) != 1 {
		t.Errorf("a planned id: got %d Fatalf calls, want 1 (%v)", len(planned.fatals), planned.fatals)
	}

	unknown := &fakeTB{}
	Check(unknown, "no-such-id", true)
	if len(unknown.fatals) != 1 {
		t.Errorf("an unknown id: got %d Fatalf calls, want 1 (%v)", len(unknown.fatals), unknown.fatals)
	}
}
