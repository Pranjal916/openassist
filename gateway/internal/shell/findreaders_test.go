package shell

import (
	"strings"
	"testing"
	"time"
)

// a find whose actions are all pure readers (findReaders) is no shell call because a directory it searches has a dot in its name; any other find keeps master's reading.
func TestAFindThatRunsOnlyAPureReaderOverADottedDirectoryDoesNotAsk(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`find a.d -exec ls {} \;`, `find a.d -exec wc -l {} +`, `find . -exec ls {} \;`, `find . -exec wc -l {} +`, `find x.git -type f -exec sha256sum {} +`,
		`find a.d -execdir cat {} \;`, `find v1.2 -name '*.go' -exec grep -n TODO {} +`, `find a.d b.e -exec stat -c %s {} ';'`, `find a.d -exec grep -rn -e TODO {} +`,
		`find a.d -exec head -n 3 {} \; -exec tail -n 1 {} \;`,
	} {
		if paused(line, patterns) {
			t.Errorf("%q: a find that only reads asks (%s)", line, Classify(line, "/workspace").Why)
		}
		if v := readsStrict(line); v.Paused && strings.HasPrefix(line, "find a.d -exec ls") {
			t.Errorf("%q: the strict reader asks (%v)", line, v)
		}
	}
	for _, line := range []string{
		// the review's three
		`find a.d -exec cp + /etc/x \;`, `find a.d -exec python3 x.py \;`, `find a.d -exec evil.sh + -c 'cp a /etc/x' \;`,
		// a reader by path, behind a wrapper, given a computed word, or a reader option that writes
		`find a.d -exec ./ls {} \;`, `find a.d -exec /tmp/ls {} \;`, `find a.d -exec env ls {} \;`, `find a.d -exec ls "$X" {} \;`, "find a.d -exec ls `x` {} \\;",
		`find a.d -exec file -C {} \;`, `find a.d -exec file --compile -m m {} \;`, `find a.d -exec "ls" {} \;`, `find /etc/x.d -execdir file --comp {} \;`,
		`find a.d -exec file {} \;`, `find a.d -exec ls --color=never {} \;`, `find a.d -exec cat -Z {} \;`, `find a.d -exec sort -o /etc/x {} +`,
		// a find whose words a feeder extends from its input, or one behind a wrapper or an assignment
		`echo -delete | xargs find a.d -exec ls {} \;`, `cat args.txt | xargs find a.d -exec ls {} \;`, `xargs find a.d -exec ls {} \; < args.txt`,
		`parallel find a.d -exec ls {} \; ::: -delete`, `env find a.d -exec ls {} \;`, `FIND a.d -exec ls {} \;`,
		// an action that is no reader, or a primary that writes or runs
		`find a.d -exec rm {} \;`, `find a.d -exec ls {} \; -exec evil.sh -c 'cp a /etc/x' \;`, `find a.d -exec sh -c 'ls' \;`,
		`find a.d -exec ls {} \; -delete`, `find a.d -ok rm {} \;`, `find a.d -fprint /etc/x -exec ls {} \;`, `find a.d -exec ls {} \; -fls /etc/x`,
	} {
		if !paused(line, patterns) && !outsideOrUnsure(line) {
			t.Errorf("%q: a find that is not a pure read is clear (%v, %s)", line, Classify(line, "/workspace").Writes, Classify(line, "/workspace").Why)
		}
	}
}

// outsideOrUnsure is a line the write rail holds: it names a destination outside the workspace, or one it cannot place.
func outsideOrUnsure(line string) bool {
	c := Classify(line, "/workspace")
	if c.Why != "" || c.Uncertain {
		return true
	}
	for _, w := range c.Writes {
		if !strings.HasPrefix(w, "/workspace") {
			return true
		}
	}
	return false
}

// A find of many reader actions, or of many words, is read in time linear in the line.
func TestAFindOfManyReaderActionsIsReadQuickly(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		"find a.d " + strings.Repeat(`-exec ls {} \; `, 2000), "find a.d " + strings.Repeat(`-name x.y `, 4000) + `-exec wc -l {} +`,
		"find " + strings.Repeat("a.d ", 4000) + `-exec cat {} \;`, "find a.d -exec ls " + strings.Repeat("{} ", 4000) + `\;`,
	} {
		if took := decideTime(line, patterns); took > wall(500*time.Millisecond) {
			t.Errorf("%.40q...: %v", line, took)
		}
	}
}
