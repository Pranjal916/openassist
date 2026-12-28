package ledgerfile

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func fileWith(t *testing.T, body string) *os.File {
	t.Helper()
	path := filepath.Join(t.TempDir(), "ledger")
	if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	f, err := os.OpenFile(path, os.O_RDWR|os.O_APPEND, 0)
	if err != nil {
		t.Fatalf("opening: %v", err)
	}
	t.Cleanup(func() { f.Close() })
	return f
}

// A FRAGMENT IS WHATEVER FOLLOWS THE LAST NEWLINE, however long, and nothing else is one.
func TestFragmentIsWhatFollowsTheLastNewline(t *testing.T) {
	long := strings.Repeat("x", 3*4096+17) // more than one read's worth, so the scan walks back
	for name, c := range map[string]struct{ body, want string }{
		"an empty file":                  {"", ""},
		"a file ending in a newline":     {"one\ntwo\n", ""},
		"a file that is only a newline":  {"\n", ""},
		"a fragment after whole rows":    {"one\ntwo\nthr", "thr"},
		"a fragment and no whole row":    {"thr", "thr"},
		"a fragment longer than a block": {"one\n" + long, long},
	} {
		t.Run(name, func(t *testing.T) {
			got, err := Fragment(fileWith(t, c.body))
			if err != nil || string(got) != c.want {
				t.Errorf("Fragment = %q, %v; want %q", got, err, c.want)
			}
		})
	}
}

// A FILE WITH NO NEWLINE IN ITS LAST MEGABYTE IS REFUSED rather than read whole: no row is that long.
func TestFragmentRefusesATailWithNoNewlineInReach(t *testing.T) {
	if _, err := Fragment(fileWith(t, strings.Repeat("x", maxFragment+1))); err == nil {
		t.Error("a tail with no newline in reach was returned as a fragment")
	}
}

// TRIMMING CUTS THE FRAGMENT AND NOTHING WHOLE, and the next append starts a line of its own.
func TestTrimFragmentKeepsEveryWholeRow(t *testing.T) {
	f := fileWith(t, "one\ntwo\nthr")
	if err := TrimFragment(f); err != nil {
		t.Fatalf("TrimFragment: %v", err)
	}
	if _, err := f.WriteString("four\n"); err != nil {
		t.Fatalf("appending: %v", err)
	}
	if body, _ := os.ReadFile(f.Name()); string(body) != "one\ntwo\nfour\n" {
		t.Errorf("the file reads %q, want %q", body, "one\ntwo\nfour\n")
	}

	clean := fileWith(t, "one\n")
	if err := TrimFragment(clean); err != nil {
		t.Fatalf("TrimFragment on a clean file: %v", err)
	}
	if body, _ := os.ReadFile(clean.Name()); string(body) != "one\n" {
		t.Errorf("a file with no fragment was changed: %q", body)
	}
}

// A REPLACEMENT IS SYNCED BEFORE THE RENAME AND THE DIRECTORY AFTER, the order a power cut cannot
// undo, and the old file is intact until the rename.
func TestWriteFileSyncsTheFileThenRenamesThenSyncsTheDirectory(t *testing.T) {
	dir := t.TempDir()
	path, tmp := filepath.Join(dir, "ledger"), filepath.Join(dir, "ledger.tmp")
	if err := os.WriteFile(path, []byte("old\n"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	var steps []string
	Observe = func(event, at string) {
		body, _ := os.ReadFile(path)
		steps = append(steps, event+" "+filepath.Base(at)+" (target holds "+strings.TrimSpace(string(body))+")")
	}
	t.Cleanup(func() { Observe = nil })

	if err := WriteFile(tmp, path, []byte("new\n"), 0o600); err != nil {
		t.Fatalf("WriteFile: %v", err)
	}
	want := "sync ledger.tmp (target holds old), rename ledger.tmp (target holds new), syncdir " +
		filepath.Base(dir) + " (target holds new)"
	if got := strings.Join(steps, ", "); got != want {
		t.Errorf("steps = %q, want %q", got, want)
	}
	if _, err := os.Stat(tmp); !os.IsNotExist(err) {
		t.Errorf("the temporary file is still there: %v", err)
	}
}
