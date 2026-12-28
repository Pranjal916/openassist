// Package attacks is the Go side of security/attacks/catalogue.json — the registry every
// lane's wall cites by id (rt-NN from the design review, gh-NNN from today's code, esc/idn/lsn
// for escape, identity and listener attacks). Stdlib only: a security boundary's own test
// harness carries no dependency the boundary itself does not already have.
//
// Check mirrors tests/security/attacks.py's @attack(id) on the Python side: both read the
// same file, and both fail the same way when a wall cites an id with no landed control yet.
package attacks

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sync"
)

// Attack is one row of the catalogue. Only the fields this package reads are decoded; the
// file carries more (title, severity, origin, position, control, lane, note, same_as) that
// belongs to the humans reading the JSON directly, not to this package's own logic.
type Attack struct {
	ID     string   `json:"id"`
	Status string   `json:"status"`
	Walls  []string `json:"walls"`
}

// Catalogue is security/attacks/catalogue.json, decoded.
type Catalogue struct {
	Version int      `json:"version"`
	Attacks []Attack `json:"attacks"`
}

const catalogueRelPath = "security/attacks/catalogue.json"

var (
	loadOnce sync.Once
	loaded   *Catalogue
	loadErr  error
)

// Load reads security/attacks/catalogue.json, found by walking up from this package's own
// source file to the repository root — so a caller anywhere under gateway/ reads the same
// file tests/security/attacks.py does on the Python side, with no path threaded through
// either one. Cached after the first call: the file does not change mid-process.
//
// -trimpath CHANGES WHAT THIS WALK STARTS FROM: it rewrites the source path to a module-relative
// one, so the walk resolves against the working directory instead of the checkout. A test run
// with -trimpath from inside the tree still finds the file; from anywhere else Load returns
// an error (never an empty catalogue), and Check fails the test that asked.
func Load() (*Catalogue, error) {
	loadOnce.Do(func() {
		path, err := findCatalogue()
		if err != nil {
			loadErr = err
			return
		}
		raw, err := os.ReadFile(path)
		if err != nil {
			loadErr = fmt.Errorf("attacks: reading %s: %w", path, err)
			return
		}
		var cat Catalogue
		if err := json.Unmarshal(raw, &cat); err != nil {
			loadErr = fmt.Errorf("attacks: parsing %s: %w", path, err)
			return
		}
		loaded = &cat
	})
	return loaded, loadErr
}

// loadFrom is load's own logic against an arbitrary path, used by the negative-control tests
// so they exercise Check's branches against a temporary catalogue rather than the real one —
// Load itself is cached process-wide via sync.Once and cannot be re-pointed mid-test.
func loadFrom(path string) (*Catalogue, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("attacks: reading %s: %w", path, err)
	}
	var cat Catalogue
	if err := json.Unmarshal(raw, &cat); err != nil {
		return nil, fmt.Errorf("attacks: parsing %s: %w", path, err)
	}
	return &cat, nil
}

func findCatalogue() (string, error) {
	_, file, _, ok := runtime.Caller(0)
	if !ok {
		return "", fmt.Errorf("attacks: could not resolve this package's own source path")
	}
	dir := filepath.Dir(file)
	for {
		candidate := filepath.Join(dir, catalogueRelPath)
		if _, err := os.Stat(candidate); err == nil {
			return candidate, nil
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return "", fmt.Errorf("attacks: %s not found walking up from %s", catalogueRelPath, filepath.Dir(file))
		}
		dir = parent
	}
}

func (c *Catalogue) find(id string) (Attack, bool) {
	for _, a := range c.Attacks {
		if a.ID == id {
			return a, true
		}
	}
	return Attack{}, false
}

// TB is the subset of *testing.T this package calls. *testing.T satisfies it without any
// change on the caller's side; a fake TB is how attacks_test.go proves Check's own failure
// paths (a closed case that regressed, a hole that closed) without failing the test that
// proves it.
type TB interface {
	Helper()
	Errorf(format string, args ...any)
	Fatalf(format string, args ...any)
}

// Check asserts that id's catalogue status agrees with holds, the caller's own report of
// whether the attack was just stopped (true) or got through (false):
//
//   - "hole" and holds      -> Errorf: the hole is closed, so the catalogue is stale.
//   - "hole" and !holds     -> nothing: a hole is expected to let the attack through.
//   - "closed"/"interim"/"accepted" and !holds -> Errorf: a regression against what the
//     catalogue already claims is true.
//   - "closed"/"interim"/"accepted" and holds  -> nothing: the wall held, as recorded.
//   - "planned", or an id the catalogue does not have -> Fatalf: no wall may cite an id with
//     no landed control yet.
func Check(t TB, id string, holds bool) {
	t.Helper()
	checkAgainst(t, loadForCheck, id, holds)
}

// loadForCheck is a package-level var so attacks_test.go can point Check at a temporary
// catalogue for its negative controls, then restore it.
var loadForCheck = Load

func checkAgainst(t TB, load func() (*Catalogue, error), id string, holds bool) {
	t.Helper()
	cat, err := load()
	if err != nil {
		t.Fatalf("attacks.Check(%s): %v", id, err)
		return
	}
	a, ok := cat.find(id)
	if !ok {
		t.Fatalf("attacks.Check(%s): not in the catalogue", id)
		return
	}
	switch a.Status {
	case "hole":
		if holds {
			t.Errorf("%s: the hole is closed — set the catalogue status to closed and keep the wall", id)
		}
	case "closed", "interim", "accepted":
		if !holds {
			t.Errorf("%s: regression — the catalogue records this %s and the wall just did not hold", id, a.Status)
		}
	default:
		t.Fatalf("attacks.Check(%s): status %q has no landed wall yet (planned, or an id the catalogue does not know)", id, a.Status)
	}
}
