package shell

import (
	"strings"
	"testing"
)

// THE LINES THAT MAKE GIT RUN AN OPTION OF THE LINE'S OWN MAKING. The spelling reader passed each while a real shell or git ran the bare line. The git ones are held by the backstop (strict_backstop.go), which asks the strict reader;
// the shell ones by the spelling reader itself (computedCommandTakesALine steps over the shell's own options, flagGlobs reads `o` and `O`). Classify is where the spelling reader says what it could
// not read, so every line is Uncertain there while `shell_reader` is still `shadow`.
//
// The lines are the issues' own strings. None is run: the tests only hand the text to the reader.
var bypassLines = []string{
	// a name the line builds, spelled in ways the spelling reader does not follow
	`c=-c; git clone "$c"'' core.hooksPath=./h src d`,
	`c=-c; git clone ''"$c" core.hooksPath=./h src d`,
	`a=(-c core.hooksPath=./h); git clone "${a[@]}" src d`,
	`for c in -c; do git clone "$c" core.hooksPath=./h src d; done`,
	`set -- -c core.hooksPath=./h; git clone "$@" src d`,
	`set -- -c; git clone "$1" core.hooksPath=./h src d`,
	`bash -c 'c=-c; git clone "$c" core.hooksPath=./h src d'`,
	`o=(--upload-pack); git fetch "$o" x`,
	// a flag between the computed shell and -c
	`chroot / $SHELL -l -c reboot`,
	`chroot / $SHELL -x -c reboot`,
	`chroot / $SHELL -o pipefail -c reboot`,
	`chroot / $SHELL --login -c reboot`,
	// o and O globs for the flag
	`chroot / $SHELL -c[o] pipefail 'rm -rf x'`,
	`chroot / $SHELL -[c][o] pipefail 'rm -rf x'`,
	`chroot / $SHELL -[o]c pipefail 'rm -rf x'`,
	// names the line builds, glued
	`c=-c; git clone "$c$d" core.hooksPath=./h src d`,
	`c=-; git clone "${c}c" core.hooksPath=./h src d`,
}

func TestClassifyHoldsTheBypassLinesOfIssues2915And2926(t *testing.T) {
	for _, line := range bypassLines {
		if c := Classify(line, "/work"); !c.Uncertain {
			t.Errorf("%q: Classify read it to the end", line)
		}
	}
}

// The backstop is narrow. A line the spelling reader passes and the strict reader also pauses, but not for a name the line builds or a program it computes, is what the
// shadow rows measure: it keeps reaching `allow` until the key says otherwise.
func TestClassifyStillPassesWhatItPassedBeforeTheBackstop(t *testing.T) {
	for _, line := range []string{
		`ls -la`, `cat README.md`, `git status`, `git log --oneline -3`, `git clone https://example.test/r.git d`,
		`git pull origin "$b"`, `git clone "$url" "$dir"`, `git fetch "$remote"`, `find "$d" -type f`, `sort $f`, `timeout "$t" ls`,
		`b=main; git pull origin "$b"`, `c=-c; echo "$c"`, `x=1; git status`, `bash -c 'ls -la'`, `bash -lc 'ls -la'`,
		"git commit -m \"$(cat <<'EOF'\na message\nEOF\n)\"",
		`wget -qO- https://example.test/x`, `curl -sS https://example.test/x`,
	} {
		if c := Classify(line, "/work"); c.Uncertain {
			t.Errorf("%q: held, %s", line, c.Why)
		}
	}
}

// The held lines say why in words a person can act on, and carry no word of the line.
func TestTheBackstopsReasonCarriesNoWordOfTheLine(t *testing.T) {
	for _, line := range []string{`c=-c; git clone "$c$d" core.hooksPath=./h src d`, `a=(-c core.hooksPath=./h); git clone "${a[@]}" src d`} {
		c := Classify(line, "/work")
		if !c.Uncertain || c.Why != backstopGitWord {
			t.Fatalf("%q: held with %q", line, c.Why)
		}
		for _, word := range []string{"hooksPath", "clone", "${a", "$c"} {
			if strings.Contains(c.Why, word) {
				t.Errorf("%q: the reason %q carries %q", line, c.Why, word)
			}
		}
	}
}

// Only a git pause of the kind named is held: a name the line binds that no word of the git command expands, and the pauses of every other program, are what they were.
func TestTheBackstopNamesOnlyAGitWordTheLineBuilds(t *testing.T) {
	for _, line := range []string{`git clone "$url" "$dir"`, `git pull origin "$b"`, `find "$d" -type f`, `sort $f`, `timeout "$t" ls`, `x=1; find "$d" -type f`, `x=1; git clone "$url" "$dir"`, `gh issue view 12`, `find . -delete`} {
		if why, held := StrictBackstop(line); held {
			t.Errorf("%q: held, %s", line, why)
		}
	}
	for _, line := range []string{`c=-c; git clone "$c$d" x`, `git clone "$(echo -c)" core.hooksPath=./h src d`, `git clone ${c:--c} core.hooksPath=./h src d`, `f() { git clone "$@" src d; }; f -c core.hooksPath=./h`} {
		if _, held := StrictBackstop(line); !held {
			t.Errorf("%q: not held", line)
		}
	}
}

// The strict reader keeps only the first pause of a line, so a command it pauses on and the spelling reader passes, written ahead of one of the issues'
// git lines, hid the git line from a backstop that read the verdict's own reason. The backstop asks whether ANY git word of the line paused, wherever it stands.
var maskedBypassLines = []string{
	`npm test; c=-c; git clone "$c"'' core.hooksPath=./h src d`,
	`gh issue view 12; c=-c; git clone "$c$d" core.hooksPath=./h src d`,
	`make; set -- -c core.hooksPath=./h; git clone "$@" src d`,
	`go version && for c in -c; do git clone "$c" core.hooksPath=./h src d; done`,
	`sort "$f"; a=(-c core.hooksPath=./h); git clone "${a[@]}" src d`,
	`docker ps; o=(--upload-pack); git fetch "$o" x`,
	`bash -c 'gh issue view 12; c=-c; git clone "$c$d" core.hooksPath=./h src d'`,
	`find "$d" -type f; c=-; git clone "${c}c" core.hooksPath=./h src d`,
	`gh issue view 12 && c=-c && git clone "$c$d" core.hooksPath=./h src d`,
	`(gh issue view 12; c=-c; git clone "$c$d" core.hooksPath=./h src d)`,
}

func TestAPauseAheadOfAGitLineDoesNotHideIt(t *testing.T) {
	for _, line := range maskedBypassLines {
		if c := Classify(line, "/work"); !c.Uncertain {
			t.Errorf("%q: Classify read it to the end", line)
		}
		if v := ReadStrictInChild(line); !v.GitWord {
			t.Errorf("%q: the verdict does not say a git word paused (first pause %s)", line, v.ID())
		}
	}
	// The same lines with the command after the git line asked already, and a git line that builds nothing stays as it was behind the same commands.
	for _, line := range []string{`npm test; git clone "$url" "$dir"`, `gh issue view 12; git pull origin "$b"`, `make; git fetch "$remote"`, `go version && git status`} {
		if why, held := StrictBackstop(line); held {
			t.Errorf("%q: held, %s", line, why)
		}
	}
}

// Blocker 2: a reader that could not read a line is not a reader that read nothing wrong. `${c//x/}` with an empty replacement made the strict reader panic, which it reports as `unreadable`,
// and the backstop let those lines through to the spelling reader's pass.
var unreadableGitLines = []string{
	`c=-c; git clone "${c//x/}" core.hooksPath=./h src d`,
	`c=-c; git clone "${c/#x}" core.hooksPath=./h src d`,
	`a=(-c core.hooksPath=./h); git clone "${a[@]//x/}" src d`,
	`c=-c; r=c; git clone "${!r}" core.hooksPath=./h src d`,
	`c=-c; git clone "${c%x}" core.hooksPath=./h src d`,
	`c=-c; git clone "${c/x}" core.hooksPath=./h src d`,
}

func TestAnEmptyReplacementIsReadAndABuiltGitWordWithOneIsHeld(t *testing.T) {
	for _, line := range []string{`f=a.txt; cat "${f/.txt/}"`, `echo "${c//x/}"`, `git log "${b//x/}"`, `f=a.txt; echo "${f/#a}" "${f//./}"`} {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q paused with %s", line, v.ID())
		}
		if c := Classify(line, "/work"); c.Uncertain {
			t.Errorf("%q: held, %s", line, c.Why)
		}
	}
	for _, line := range unreadableGitLines {
		if c := Classify(line, "/work"); !c.Uncertain {
			t.Errorf("%q: Classify read it to the end", line)
		}
	}
}

// A strict read that fails (a panic anywhere in it, or more passes than it has) holds a line that runs git, and only that line: the failure is the reader's and the spelling reader's pass is no
// answer to it. The Env function is the one hook a test has to make the reader panic.
func TestAStrictReadThatFailsHoldsALineThatRunsGit(t *testing.T) {
	panics := StrictOptions{Env: func(string) (string, bool) { panic("a reader that fails") }}
	for _, line := range []string{`git clone "$c" x d`, `git pull origin "$b"`, `echo hi; /usr/bin/git clone "$c" x d`, `g''it clone "$c" x d`, `GIT=x; \git fetch "$o"`} {
		v := ReadStrict(line, panics)
		if !v.Paused || v.Reason != ReasonUnreadable || !v.Unreadable {
			t.Fatalf("%q: the reader did not fail: %s", line, v.ID())
		}
		if _, held := strictBackstopWith(line, panics); !held {
			t.Errorf("%q: a failed read of a line that runs git was not held", line)
		}
	}
	// The same failed read of a line that runs no git, or only a program named like it, is decided as it is today.
	for _, line := range []string{`echo "$c"`, `ls "$d"`, `cat "$f"`, `git-lfs ls-files "$c"`, `gitk "$c"`, `cat github.txt "$c"`, `curl https://x.test/y.git "$c"`} {
		if _, held := strictBackstopWith(line, panics); held {
			t.Errorf("%q: held though it runs no git", line)
		}
	}
}
