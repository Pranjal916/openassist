package shell

import (
	"testing"
)

// The nine bypasses that reached `allowed` under the old substring check, plus the
// commands that must still NOT pause. Every case in the first list was verified against the
// previous implementation before this file existed; each one returned false there.
func TestCommandsThatCannotBeUndoneArePaused(t *testing.T) {
	patterns := []string{
		"rm", "rmdir", "mv", "cp", "dd", "tee", "truncate", "shred",
		"curl", "wget", "ssh", "git push", "git commit", ">",
	}
	irreversible := []string{
		// Walked past the substring list.
		"git -C /repo push",                      // the pattern was the literal "git push"
		"cp secrets.md /elsewhere",               // only "mv " was listed
		"rm\t-rf ./x",                            // the pattern was "rm " with a space
		"/bin/rm -rf ./x",                        // an absolute path defeated it
		"find . -name '*.md' -delete",            // not listed at all
		"truncate -s0 notes.md",                  // not listed
		"dd if=/dev/zero of=notes.md",            // not listed
		"tee notes.md",                           // not listed
		`python3 -c "import os; os.remove('x')"`, // no listed substring appears in it
		"python3 script.py",                      // a script file is a program this parser cannot read
		// And the ones it did catch, which must keep being caught.
		"rm -rf ./data",
		"git push origin main",
		"curl -X POST https://example.com",
		"echo hi > notes.md",
		"sudo rm -rf ./everything",
		"ls && rm -rf ./x",
		"cat a | tee b",
		"sed -i.bak 's/a/b/' notes.md",
		"FOO=bar rm x",
	}
	for _, cmd := range irreversible {
		if !IsIrreversible(cmd, patterns) {
			t.Errorf("did NOT pause for approval: %q", cmd)
		}
	}
}

func TestReadOnlyCommandsAreNotPaused(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", ">"}
	reversible := []string{
		"ls -la",
		"cat notes.md",
		"grep -r pattern .",
		"git status",
		"git log --oneline -5",
		"find . -name '*.md'",     // a search with no -delete/-exec
		"sed 's/a/b/' notes.md",   // prints; -i is what edits
		"python3 --version",       // describes itself; runs no program
		"echo hi 2>&1",            // moves a descriptor, creates nothing
		"wc -l < notes.md",        // reads from a file
		"grep rm notes.md",        // the WORD rm as an argument, not the command
		"echo 'do not rm things'", // and inside a quoted string
	}
	for _, cmd := range reversible {
		if IsIrreversible(cmd, patterns) {
			t.Errorf("paused for approval unnecessarily: %q", cmd)
		}
	}
}
