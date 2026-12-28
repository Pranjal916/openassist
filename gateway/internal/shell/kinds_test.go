package shell

import (
	"slices"
	"testing"
)

// each command of a line is one kind, and a program is never an edit because its output is written to a file.
func TestKindsReadsEachCommandNotTheLine(t *testing.T) {
	patterns := []string{"rm", "rmdir", "unlink"}
	for line, want := range map[string][]string{
		"ls -la":                               {KindReads},
		"echo hi > notes/a.md":                 {KindEdits},
		"cat <<EOF > notes/b.md\nx\nEOF":       {KindEdits},
		"mkdir -p out && touch out/a":          {KindEdits},
		"sed -i 's/x/y/g' a.md":                {KindEdits},
		"sed -i.bak -e 's/x/y/' -e 's/a/b/' a": {KindEdits},
		"npm test > log.txt":                   {KindCode},
		"mkdir -p out && make > out/log":       {KindEdits, KindCode},
		"rm -rf build && npm test":             {KindDeletes, KindCode},
		"sleep 1 > x":                          {KindCommands},
		"sed 's/x/y/' a.md":                    {KindCommands}, // prints, and may be given a script that runs
		"sed -i 's/x/y/e' a.md":                {KindCommands},
		"sed -i 's/x/y/w /tmp/o' a.md":         {KindCommands},
		"sed -i -f s.sed a.md":                 {KindCommands},
		"sed -i -n 'p' a.md":                   {KindCommands},
		"printf -v PATH x":                     {KindCommands},
		"mkdir() { curl x; }; mkdir notes":     {KindCommands},
		"PATH=/tmp/x mkdir notes":              {KindCommands},
	} {
		got, ok := Kinds(line, patterns)
		if !ok || !slices.Equal(got, want) {
			t.Errorf("Kinds(%q) = %v, %v; want %v", line, got, ok, want)
		}
	}
}
