package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// forgeries are the calls that fake what production must not: a caller identity, the clock that ages
// every taint label and run grant out (fails open), and a taint ledger forced broken. Only a _test.go
// file may name them; the control is the same scan over a tree with a production call planted.
var forgeries = []struct{ call, definedIn string }{
	{"NamedConnForTest(", "internal/hops/hops.go"},
	{"ParkRunGrantClockForTest(", "internal/policy/testhooks.go"},
	{"BreakTaintLedgerForTest(", "internal/policy/testhooks.go"},
}

func namedConnCallers(t *testing.T, root string) []string {
	t.Helper()
	var found []string
	err := filepath.WalkDir(root, func(path string, e os.DirEntry, err error) error {
		if err != nil || e.IsDir() || !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
			return err
		}
		raw, rerr := os.ReadFile(path)
		if rerr != nil {
			return rerr
		}
		for _, f := range forgeries {
			if !strings.HasSuffix(filepath.ToSlash(path), f.definedIn) && strings.Contains(string(raw), f.call) {
				found = append(found, path+": "+f.call)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return found
}

func TestOnlyTestFilesForgeACallerIdentity(t *testing.T) {
	if got := namedConnCallers(t, filepath.Join("..", "..")); len(got) > 0 {
		t.Errorf("production files call hops.NamedConnForTest: %v", got)
	}
	root := t.TempDir()
	for i, call := range []string{"hops.NamedConnForTest(nil, \"room\")", "policy.ParkRunGrantClockForTest(nil)", "policy.BreakTaintLedgerForTest()"} {
		if err := os.WriteFile(filepath.Join(root, fmt.Sprintf("x%d.go", i)), []byte("package x\nvar _ = "+call+"\n"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if got := namedConnCallers(t, root); len(got) != 3 {
		t.Errorf("control: the planted calls were not all found: %v", got)
	}
}
