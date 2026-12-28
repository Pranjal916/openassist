package shell

import (
	"bufio"
	"os"
	"strings"
	"testing"
)

// fixtureLines reads a fixture file: one case a line, `#` opens a comment.
func fixtureLines(t *testing.T, name string) []string {
	t.Helper()
	f, err := os.Open("testdata/strict/" + name)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var out []string
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1<<20), 1<<20)
	for sc.Scan() {
		if line := sc.Text(); line != "" && !strings.HasPrefix(line, "#") {
			out = append(out, line)
		}
	}
	return out
}

func TestEveryLineOfPassTxtIsReadToTheEnd(t *testing.T) {
	for _, line := range fixtureLines(t, "pass.txt") {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q paused with %s", line, v.ID())
		}
	}
}

// A line of the pause files pauses, and for the reason the file names: a reason that moved is a change someone should read.
func TestEveryLineOfThePauseFilesPausesForItsReason(t *testing.T) {
	for _, file := range []string{"pause.txt", "pause_legacy.txt"} {
		for _, entry := range fixtureLines(t, file) {
			reason, line, ok := strings.Cut(entry, "\t")
			if !ok {
				t.Fatalf("%s: %q has no reason", file, entry)
			}
			v := readsStrict(line)
			if !v.Paused {
				t.Errorf("%s: %q was read to the end", file, line)
			} else if v.Reason != reason {
				t.Errorf("%s: %q paused with %s, the file says %s", file, line, v.ID(), reason)
			}
		}
	}
}
