package shell

import "testing"

// Obfuscation: the ways a command word stops being the word this parser compares.
//
// `shell_test.go` holds the nine bypasses that walked past the old SUBSTRING check. This
// file holds the ones that walked past the PARSER that replaced it — the same lesson a third
// time, and worth its own file because the two classes fail differently. A substring list
// misses spellings; a command-word comparison misses words that are not spelled at all until
// the shell assembles them, and misses programs that are not in the line.
//
// Every case below was verified against the previous implementation before this file
// existed. Seven of them returned false there: `X=rm; $X`, base64 into `sh`, `r""m`, `c\url`,
// `${HOME:0:0}rm`, a herestring, and `bash deploy.sh`. Each reached `allowed` with no pause,
// no approval and no digest shown to anybody — which is the sentence the package header
// opens with, and it was true of this file's own subject.

// obfuscationPatterns is the real policy's shape, trimmed to what these cases need. Kept
// local so a change to config/policy.json cannot quietly empty this test out.
var obfuscationPatterns = []string{"curl", "wget", "ssh", "rm", "rmdir", "shred", "dd", "git push"}

func TestAComputedCommandWordPauses(t *testing.T) {
	// The command word is not a name — it is an expression the shell will turn into one.
	// A checker that compares command words cannot compare these, so it stops instead.
	for _, cmd := range []string{
		`X=rm; $X -rf ~/notes`,      // the assignment is peeled, and `$X` is left
		`X=rm && $X -rf ~/notes`,    // the same across a different separator
		`r""m -rf ~/notes`,          // quotes INSIDE the word; `"rm"` around it was handled
		`r''m -rf ~/notes`,          // and the other quote
		`c\url https://elsewhere`,   // a backslash inside the word; a leading one was handled
		`${HOME:0:0}rm -rf ~/notes`, // parameter expansion that yields nothing
		`$(echo rm) -rf ~/notes`,    // the command word IS a substitution
		"`echo rm` -rf ~/notes",     // and in backticks
		`p=/bin; ${p}/rm -rf ~/x`,   // assembled with a path
	} {
		if !IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("did NOT pause for approval: %q", cmd)
		}
	}
}

func TestAShellHandedAProgramThisParserCannotReadPauses(t *testing.T) {
	// The other half of the rule that was already written for `sh -c`: read the argument
	// when it is there, and pause when the program is somewhere this file cannot look.
	for _, cmd := range []string{
		`echo cm0gLXJmIH4vbm90ZXM= | base64 -d | sh`, // the classic
		`echo cm0gLXJmIH4vbm90ZXM= | base64 --decode | bash`,
		`sh <<< 'rm -rf ~/notes'`, // a herestring
		`bash < script.sh`,        // stdin by redirect
		`cat script.sh | sh`,      // stdin by pipe
		`bash deploy.sh`,          // a file — the old stated residual
		`zsh ./install`,
		`. ./setup.sh`, // sourcing runs it in THIS shell
		`source ./setup.sh`,
	} {
		if !IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("did NOT pause for approval: %q", cmd)
		}
	}
}

func TestAReadableInnerCommandLineIsStillReadRatherThanPaused(t *testing.T) {
	// The property the closure above must not cost. `sh -c '…'` carries its program in the
	// line, so it is examined — pausing on every `sh -c 'ls'` was named as the thing NOT to
	// do when nested shells were first handled, and that reasoning is untouched.
	for _, cmd := range []string{
		`sh -c 'ls'`,
		`sh -c "git status"`,
		`bash -lc 'echo hi'`,
	} {
		if IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("paused on a readable inner command line that does nothing: %q", cmd)
		}
	}
	// And it is READ, not merely tolerated.
	if !IsIrreversible(`sh -c 'rm -rf ~/notes'`, obfuscationPatterns) {
		t.Error("a readable inner command line stopped being examined")
	}
}

func TestTheOrdinaryCommandsARunMakesStillFlow(t *testing.T) {
	// THE HALF THAT REGRESSES SILENTLY. Both closures above only ever ADD pauses, so the
	// way they go wrong is by adding them everywhere — and a chokepoint that stops on
	// `ls` is one the owner learns to tap through, which is the failure the whole approval
	// design is built against. `$` in an ARGUMENT is the specific trap: it is everywhere in
	// real commands and must not be confused with `$` in the command word.
	for _, cmd := range []string{
		`ls -la`, `git status`, `cat notes.md`, `grep -rn "$PATTERN" .`,
		`echo "$HOME"`, `python3 --version`, `npm test`, `jq '.a' f.json`,
		`git log --oneline -5`, `pytest -q`, `go build ./...`, `git diff --stat`,
		`head -20 "$FILE"`, `echo $(date)`, `make test`, `uv run pytest`,
		`FOO=bar ls`, `sudo -u me ls`,
	} {
		if IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("paused on an ordinary command: %q", cmd)
		}
	}
}

func TestTheDetectorsHaveNotGoneVacuous(t *testing.T) {
	// A guard whose population goes to zero reads as a guard with nothing to complain
	// about. Both new arms are asserted to FIRE on their own subject and to be silent on
	// its nearest legitimate neighbour, so neither can quietly narrow onto nothing.
	if !IsIrreversible(`$X hello`, nil) {
		t.Error("the computed-command-word arm no longer fires (and with no patterns at all, " +
			"which is the point: it does not depend on the denylist)")
	}
	if !IsIrreversible(`sh script.sh`, nil) {
		t.Error("the unreadable-program arm no longer fires")
	}
	if IsIrreversible(`echo hello`, nil) {
		t.Error("something now pauses on everything")
	}
}

// TestACapitalisedCommandWordPauses is the eighth bypass, and the cheapest one yet found.
//
// `CommandOf` returns the command word verbatim — it peels wrappers, quotes, a leading
// backslash and the path, and never touches case — while the comparisons below it are `==`.
// So the whole pattern list is case-sensitive, and macOS ships a case-INSENSITIVE filesystem
// by default: `/usr/bin/Curl` opens `/usr/bin/curl` and runs it. Verified on the machine this
// was written on: `command -v Curl` resolves, `/usr/bin/Curl --version` prints `curl 8.7.1`,
// and `RM`, `SSH` and `Python3` all resolve the same way.
//
// One shifted key therefore turned every irreversible-command pause into a no-op. That is a
// smaller trick than any case in this file above it and it defeated the same list, which is
// the argument for normalising the word rather than lengthening the patterns.
func TestACapitalisedCommandWordPauses(t *testing.T) {
	for _, cmd := range []string{
		`Curl http://example.com/x -o /tmp/x`, // one shifted letter
		`CURL http://example.com/x -o /tmp/x`, // shouting
		`cUrL http://example.com/x -o /tmp/x`, // alternating, to show it is not a prefix test
		`Wget http://example.com/x`,           // not specific to curl
		`SSH host rm -rf /`,                   // nor to fetchers
		`RM -rf ~/notes`,                      // the destructive one this list exists for
		`/usr/bin/Curl http://example.com/x`,  // with a path, since the path is stripped first
		`\Curl http://example.com/x`,          // and with the alias-suppressing backslash
		`Git Push origin main`,                // the two-word arm needs folding as well
		`git Push origin main`,                // including when only the subcommand shifts
	} {
		if !IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("case alone walked past the pattern list: %q", cmd)
		}
	}
}

// TestAClusteredInterpreterFlagPauses is the same failure one layer down.
//
// The inline-source arm asks whether any argument EQUALS `-c`, `-e`, `--eval` or
// `--command`. POSIX short flags cluster, so `python3 -Ic 'code'` passes source on the
// command line while carrying no argument equal to `-c`. Verified executing:
// `/usr/bin/python3 -Ic 'print("x")'` runs. `-u`, `-S`, `-B` and `-E` cluster the same way,
// and `node -p` is simply a spelling the set never listed.
//
// This is the arm the exfiltration vector goes through, so a bypass here is the difference
// between a pause and a silent dial-out.
func TestAClusteredInterpreterFlagPauses(t *testing.T) {
	patterns := []string{"curl", "rm"}
	for _, cmd := range []string{
		`python3 -Ic "import urllib.request; urllib.request.urlopen('http://x/')"`,
		`python3 -uc "import os; os.system('rm -rf /')"`,
		`python3 -Sc "print(1)"`,
		`python3 -Bc "print(1)"`,
		`python3 -Ec "print(1)"`,
		`node -p "require('fs').readFileSync('/etc/passwd')"`,
		`node --print "1"`,
		`perl -ne "print"`,
		`perl -pe "s/a/b/"`,
		`ruby -ne "puts 1"`,
	} {
		if !IsIrreversible(cmd, patterns) {
			t.Errorf("an interpreter took source on the command line without pausing: %q", cmd)
		}
	}
}

// TestTheListedInterpretersHaveTheirRealSpellings guards a subtler emptiness.
//
// `php` and `deno` sit in inlineInterpreters, which reads as coverage. Their actual inline
// spellings are `php -r` and `deno eval`, and neither `-r` nor `eval` was in the flag set —
// so both entries matched nothing that anybody would type. An entry that cannot fire is
// worse than an absent one, because it answers the question "is php handled?" with a yes.
func TestTheListedInterpretersHaveTheirRealSpellings(t *testing.T) {
	patterns := []string{"curl"}
	for _, cmd := range []string{
		`php -r "readfile('http://x/');"`,
		`deno eval "fetch('http://x/')"`,
		`bun -e "fetch('http://x/')"`,
		`osascript -e "do shell script \"rm -rf /\""`,
	} {
		if !IsIrreversible(cmd, patterns) {
			t.Errorf("a listed interpreter's real inline spelling did not pause: %q", cmd)
		}
	}
}

// TestGroupingAndKeywordsDoNotHideACommand pins the first of two families
// by probing the checker rather than reading it.
//
// Every one of these ran an irreversible command with NO PAUSE. The reason is the same in all
// of them: the word sitting in the command-word position was not a command. `(` and `{rm` are
// punctuation the splitter used to keep inside a word; `then`, `do`, `else` and the `if` /
// `for` / `while` / `case` heads are keywords that introduce one. None is on any pattern list
// and none ever will be, so the command behind it was never read.
//
// These are not exotic. `( rm -rf x )` is what a shell user types to avoid a `cd` leaking,
// and `for f in *; do rm $f; done` is the first loop anybody writes.
func TestGroupingAndKeywordsDoNotHideACommand(t *testing.T) {
	for _, cmd := range []string{
		"( rm y )",
		"(rm y)",
		"( ( rm y ) )",
		"{ rm y; }",
		"{rm y;}",
		"if true; then rm y; fi",
		"if true\nthen rm y\nfi",
		"for f in a; do rm $f; done",
		"while true; do rm y; done",
		"until false; do rm y; done",
		"case x in a) rm y;; esac",
		"! rm y",
		"then rm y",
		"do rm y",
	} {
		if !IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("a grouping or keyword hid the command: %q", cmd)
		}
	}

	// The same family against the MACHINE-level entries of the shipped list, which is where
	// this mattered most: the OS profile denies the network and the home tree, so a hidden
	// `curl` or a hidden write was already contained by something else. Nothing contains a
	// hidden `pkill` or `shutdown`.
	machine := []string{"pkill", "killall", "shutdown", "reboot", "launchctl", "crontab"}
	for _, cmd := range []string{
		"( pkill -9 openassist )",
		"{ shutdown -h now; }",
		"for f in a; do launchctl unload x; done",
		"if true; then crontab -r; fi",
	} {
		if !IsIrreversible(cmd, machine) {
			t.Errorf("a grouping or keyword hid a machine-level command: %q", cmd)
		}
	}
}

// TestAWrapperCarryingItsOwnOptionsStillSeesTheCommand pins the second family.
//
// `nice rm -rf x` peeled cleanly because the next word WAS the command. Put one flag in
// between — `nice -n 10 rm -rf x` — and the command word became `-n`, which matches nothing.
// The same shape defeats `env -i`, `xargs -n1`, `stdbuf -o0`, and `timeout`, which was not in
// the wrapper set at all so its duration argument stood in the same place. `sudo`'s own flags
// are known well enough to be peeled properly instead (see `peelSudo`), so `sudo -u me rm x`
// below reaches the pattern list the ordinary way; it is pinned here anyway, alongside the
// ones still caught by scanning, because the END RESULT is the property this test guards.
//
// How many words an option consumes is per-tool knowledge this package does not carry, so
// where the command word cannot be identified the pattern list is matched against every word
// of the segment instead. The test below this one is the other half of that trade.
func TestAWrapperCarryingItsOwnOptionsStillSeesTheCommand(t *testing.T) {
	for _, cmd := range []string{
		"timeout 5 rm -rf x",
		"timeout --signal=9 5 rm x",
		"nice -n 10 rm -rf x",
		"env -i rm -rf x",
		"xargs -n1 rm",
		"stdbuf -o0 rm x",
		"sudo -u me rm x",
		"sudo -u me git push",
	} {
		if !IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("a wrapper option hid the command: %q", cmd)
		}
	}
}

// TestScanningAWrappedSegmentDoesNotPauseOrdinaryWork is the cost side of the rule above, and
// the reason the first attempt at this fix was wrong.
//
// Refusing outright whenever a wrapper carried options paused `sudo -u me ls`, which
// TestTheOrdinaryCommandsARunMakesStillFlow pins as ordinary. A rail that pauses ordinary work
// is one somebody turns off, so it scans instead. `${HOME}` is here because the brace-group
// split that closed the family above also had to learn not to cut a variable expansion in two.
func TestScanningAWrappedSegmentDoesNotPauseOrdinaryWork(t *testing.T) {
	for _, cmd := range []string{
		"sudo -u me ls",
		"sudo -u me cat x",
		"nice -n 10 ls",
		"timeout 5 ls",
		"nice ls",
		"env ls",
		"echo ${HOME}/x",
		"for f in a; do echo $f; done",
		"if true; then echo y; fi",
		"echo 'a (b) c'",
		"grep '{' file",
		"awk '{print $1}' f",
	} {
		if IsIrreversible(cmd, obfuscationPatterns) {
			t.Errorf("paused ordinary work: %q", cmd)
		}
	}
}
