package shell

import "testing"

// THE LINES THAT STAND BETWEEN THE STRICT READER AND `enforce`. While `shell_reader` is `shadow` the spelling reader decides, and each string below is one it lets through; the
// strict reader must pause on every one of them before the key is flipped. The strings are the issues' own. None is run: the tests only hand the text to the reader.

// A built git word behind a program the strict reader stops at. The verdict keeps the first pause only, which is the wrapper, so the line must also say a git word paused (GitWord) for the
// live backstop to hold it while the key is still `shadow`.
var wrappedGitLines = []string{
	// brace expansion and wrappers the table does not list
	`c=-c; {git,clone} "$c$d" core.hooksPath=./h src d`,
	`c=-c; ionice git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; unbuffer git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; watch git clone "$c$d" core.hooksPath=./h src d`,
	// the older gap, an unknown wrapper in front of git
	`c=-c; caffeinate git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; npx git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; uv run git clone "$c$d" core.hooksPath=./h src d`,
}

// The same stop in the other places the reader does not go on: a wrapper that pauses on its own option or operand, a line it cannot build, a trap body, a brace name that is the git word itself.
var wrappedGitVariants = []string{
	`c=-c; timeout -x 5 git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; nice -x git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; timeout "$t" git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; eval "git clone $c$d core.hooksPath=./h src d"`,
	`c=-c; bash -c "git clone $c$d core.hooksPath=./h src d"`,
	`c=-c; flock lk -c "git clone $c$d core.hooksPath=./h src d"`,
	`c=-c; watch -n 5 git clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; trap 'git clone "$c$d" core.hooksPath=./h src d' EXIT`,
	`c=-c; {git,} clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; g{it,} clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; /usr/bin/ionice /usr/bin/git clone "$c$d" core.hooksPath=./h src d`,
	`g=git; c=-c; "$g" clone "$c$d" core.hooksPath=./h src d`,
	`c=-c; caffeinate -i -- git clone "$c"'' core.hooksPath=./h src d`,
	`a=(-c core.hooksPath=./h); uv run git clone "${a[@]}" src d`,
	`set -- -c core.hooksPath=./h; npx git clone "$@" src d`,
}

func TestAWrapperOrABraceInFrontOfAGitLineThatBuildsAWordPauses(t *testing.T) {
	for _, line := range append(append([]string{}, wrappedGitLines...), wrappedGitVariants...) {
		t.Run(line, func(t *testing.T) {
			v := readsStrict(line)
			if !v.Paused {
				t.Fatalf("read to the end")
			}
			if !v.Builds || !v.GitWord {
				t.Errorf("paused with %s, but Builds=%v GitWord=%v: the backstop cannot hold it", v.ID(), v.Builds, v.GitWord)
			}
			if _, held := strictBackstopWith(line, strictTestOptions()); !held {
				t.Errorf("the backstop does not hold it")
			}
			if c := Classify(line, "/work"); !c.Uncertain {
				t.Errorf("Classify read it to the end")
			}
		})
	}
}

// The same wrappers behind a line that builds nothing are what the shadow rows count, as `git clone "$url" "$dir"` is: the strict reader pauses on them, and the backstop does not hold them.
func TestAWrapperInFrontOfAGitLineThatBuildsNothingIsNotHeldByTheBackstop(t *testing.T) {
	for _, line := range []string{
		`ionice git clone "$url" "$dir"`, `unbuffer git status`, `caffeinate git pull origin "$b"`, `npx git log -3`, `uv run git status`, `watch git status`,
		`caffeinate -i git status`, `x=1; npx git status "$x"`, `x=$(date); npx git log "origin/$x"`,
	} {
		if why, held := StrictBackstop(line); held {
			t.Errorf("%q: held, %s", line, why)
		}
	}
}

// a program given in a word, which the spelling reader treats as one data word. A trap body runs later and elsewhere than the line that sets it, and the write rail reads redirections
// of the line only; sed's `w` and `e` and awk's redirection, pipe and `system` write or run from inside a quoted script.
var quotedProgramLines = []struct{ line, reason string }{
	{`trap 'echo p >> /etc/x' EXIT`, ReasonComputedLine},
	{`trap 'echo p >> /etc/x' DEBUG`, ReasonComputedLine},
	{`trap 'echo p >> /etc/x' ERR`, ReasonComputedLine},
	{`trap 'echo p >> /etc/x' CHLD`, ReasonComputedLine},
	{`trap -- 'echo p >> /etc/x' EXIT`, ReasonComputedLine},
	{`trap 'echo p >> /etc/x' EXIT INT TERM`, ReasonComputedLine},
	{`trap "echo p >> $HOME/.zshrc" EXIT`, ReasonComputedLine},
	{`sed -n 'w /etc/x'`, ReasonScriptNotRead},
	{`sed -n 'w /etc/x' f`, ReasonScriptNotRead},
	{`sed -e 'w /etc/x' f`, ReasonScriptNotRead},
	{`sed -n '/a/w /etc/x' f`, ReasonScriptNotRead},
	{`sed 's/a/b/w /etc/x' f`, ReasonScriptNotRead},
	{`sed 'W /etc/x' f`, ReasonScriptNotRead},
	{`sed 'e cmd'`, ReasonScriptNotRead},
	{`sed 's/a/b/e' f`, ReasonScriptNotRead},
	{`awk 'BEGIN{print "p" > "/etc/x"}'`, ReasonScriptNotRead},
	{`awk 'BEGIN{print "p" >> "/etc/x"}'`, ReasonScriptNotRead},
	{`awk '{print $1 > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '{print > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '{printf "%s\n", $1 > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '{printf("%s\n", $1) > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '$1 > 5 {print $1 > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '{if ($1 > 5) print $1 > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '{print $1 > f}' f`, ReasonScriptNotRead},
	{`awk 'BEGIN{print "p" | "sh"}'`, ReasonScriptNotRead},
	{`awk 'BEGIN{"date" | getline x}'`, ReasonScriptNotRead},
	{`sed -s -n 'w /etc/x' f`, ReasonScriptNotRead},
	{`sed --expression='w /etc/x' f`, ReasonScriptNotRead},
	{`sed -n -e p -e 'w /etc/x' f`, ReasonScriptNotRead},
	{`sed 's/a/b/;w /etc/x' f`, ReasonScriptNotRead},
	{`sed -n '/a/{p;w /etc/x' -e '}' f`, ReasonScriptNotRead},
	{`sed -n 'w /etc/x' -e p f`, ReasonScriptNotRead}, // BSD getopt stops at the first operand: the script is `w /etc/x`, the rest are files
	{`gsed -n 'w /etc/x' f`, ReasonScriptNotRead},
	{`awk 'BEGIN{print "x">"/etc/x"}'`, ReasonScriptNotRead},
	{`awk 'BEGIN{print("x")>"/etc/x"}'`, ReasonScriptNotRead},
	{`awk -v f=/etc/x '{print > f}' x`, ReasonScriptNotRead},
	{`awk '{print $1,
$2 > "/etc/x"}' f`, ReasonScriptNotRead},
	{`awk '{print}END{for(i=0;i<3;i++)print i>"/etc/x"}' f`, ReasonScriptNotRead},
	{`awk 'function f(x){print x > "/etc/x"} {f(1)}' f`, ReasonScriptNotRead},
	{`awk '{if (x) { print } print "p" > "/etc/x"}' f`, ReasonScriptNotRead},
	{`gawk 'BEGIN{printf "x" > "/dev/stderr"}'`, ReasonScriptNotRead},
	{`awk 'BEGIN{system("x")}'`, ReasonScriptNotRead},
	// a `/` that may divide or open a regular expression is read both ways
	{`awk 'BEGIN { n++ / 2; system("id"); y = 1 / 2 }'`, ReasonScriptNotRead},
	{`awk 'BEGIN { n++ / 2; print "p" > "x"; y = 1 / 2 }'`, ReasonScriptNotRead},
	{`awk -v f=/etc/x 'BEGIN { n-- / 2; print "p" > f; y = 1 / 2 }'`, ReasonScriptNotRead},
	{`awk 'BEGIN { x = a[1]++ / 2; "id" | getline r; y = 1 / 2 }'`, ReasonScriptNotRead},
	{`gawk 'BEGIN { n++ / 2; system("id"); y = 1 / 2 }'`, ReasonScriptNotRead},
	{`awk 'BEGIN { if (1) /"/; system("id"); if (1) /"/ }'`, ReasonScriptNotRead},
	{`awk 'BEGIN { if (1) 1; else /"/; system("id"); z = $/"/ }'`, ReasonScriptNotRead},
	{`awk '{ print $/a;b/ > "/etc/x" }' f`, ReasonScriptNotRead},
	{`awk 'BEGIN { and = 4; x = and / 2; system("id"); y = 1 / 2 }'`, ReasonScriptNotRead},
	// the word BSD sed takes for its script after `-l` (a flag there) and after a bare `-i`'s suffix
	{`sed -l 'w /etc/x' -e p f`, ReasonScriptNotRead},
	{`sed -i p 'w /etc/x' f`, ReasonScriptNotRead},
	{`sed -n -i p 'w /etc/x' f`, ReasonScriptNotRead},
	{`sed -i 1d 'w /etc/x' f`, ReasonScriptNotRead},
	{`awk 'BEGIN{ system ("x") }'`, ReasonScriptNotRead},
}

func TestATrapBodyAndASedOrAwkScriptThatWritesOrRunsPauses(t *testing.T) {
	for _, c := range quotedProgramLines {
		t.Run(c.line, func(t *testing.T) {
			v := readsStrict(c.line)
			if !v.Paused {
				t.Fatalf("read to the end")
			}
			if v.Reason != c.reason {
				t.Errorf("paused with %s, want %s", v.ID(), c.reason)
			}
		})
	}
}

// The everyday forms of the same programs stay read: the reader pauses on a script that writes or runs, not on one that reads, and not on a trap that sets nothing.
func TestTheEverydayFormsOfTrapSedAndAwkStayRead(t *testing.T) {
	for _, line := range []string{
		`git status`, `git log --oneline -3`, `ls -la`, `cat README.md`,
		`sed -n 1,5p f`, `sed -n '1,5p' f`, `sed 's/a/b/g' f`, `sed -n '/x/p' f`, `sed -e 's/a/b/' -e 's/c/d/' f`, `sed -n -e p f`, `sed -e p -- f`, `sed s/a/b/ f`, `sed -i 's/a/b/' f`, `sed -i 's/a/b/' src/x.go`, `sed -i.bak 's/a/b/' errors.log`, `sed -l 80 -n p f`, `sed -n '$p' f`, `sed '1d' f`, `sed 'y/abc/xyz/' f`,
		`awk '{print $1}' f`, `awk -F: '{print $1 "x"}' f`, `awk 'BEGIN{n=0} /a|b/ {n++} END{print n}' f`, `awk '$1==2' f`,
		`awk '$1 > 5' f`, `awk '$1 > 5 {print $1}' f`, `awk '$1 >= 5 {print $2}' f`, `awk '{if ($1 > 5) print $1; else print $2}' f`, `awk '{print ($1 > 5)}' f`,
		`awk 'NR > 1 && $3 > 100 {print $1, $3}' f`, `awk '{print "a>b"}' f`, `awk '/a>b/ {print}' f`, `awk '{ s += $1 } END { print s }' f`, `awk -F, '{print $2}' f`, `awk '{print ($1+$2)/2}' f`, `awk '{print $1/2}' f`, `awk '{n++} END {print n/2}' f`, `awk '/a/ {print}' f`,
		`trap - EXIT`, `trap -l`, `trap -p`, `trap`, `trap - INT TERM`, `trap '' INT`, `trap -- - EXIT`, `trap 0`, `trap EXIT`, `trap 2 3`, `trap SIGINT`,
	} {
		if v := readsStrict(line); v.Paused {
			t.Errorf("%q paused with %s", line, v.ID())
		}
	}
}

// The lines of the issues reach the policy as the live spelling reader's own decision while the key is `shadow`; what the strict reader says of the quoted-program lines rides on the audit
// row only. The backstop holds the git lines (above) and nothing here.
func TestTheBackstopHoldsNoTrapSedOrAwkLine(t *testing.T) {
	for _, c := range quotedProgramLines {
		if why, held := StrictBackstop(c.line); held {
			t.Errorf("%q: held, %s", c.line, why)
		}
	}
}

// runsGit is what the backstop reads of a line the strict reader could not read at all: a line that names git in any spelling is held, and one that names no git, or a program named like it, is not.
func TestRunsGitReadsTheWordWithItsQuotesAndBackslashesOff(t *testing.T) {
	for _, line := range []string{
		`git status`, `echo hi; git status`, `/usr/bin/git status`, `g''it status`, `"g"it status`, `\git status`, `g\it status`, `GIT=x git status`, `GIT status`, `cd r && git pull`,
		`x=$(git rev-parse HEAD)`, `(git status)`, `{git,clone} x`, `bash -c 'git status'`, `echo git`, `env git status`, `git`, ` git`, `git `, `a;git`,
	} {
		if !runsGit(line) {
			t.Errorf("%q: not read as running git", line)
		}
	}
	for _, line := range []string{
		``, `ls`, `echo hi`, `git-lfs ls-files`, `gitk`, `github`, `cat github.txt`, `cat .gitignore`, `echo digit`, `legit status`, `git_x`, `my-git`, `curl https://x.test/y.git`, `x.git`,
		`git.x`, `gitlab`, `ggit`, `gi t status`,
	} {
		if runsGit(line) {
			t.Errorf("%q: read as running git", line)
		}
	}
}

// A strict read that fails holds a line that runs git, in every spelling runsGit reads (the failure is injected through the Env hook, the only one a test has).
func TestAFailedStrictReadHoldsEverySpellingOfGit(t *testing.T) {
	panics := StrictOptions{Env: func(string) (string, bool) { panic("a reader that fails") }}
	for _, line := range []string{`"g"it clone "$c" x d`, `g\it clone "$c" x d`, `{git,clone} "$c$d" x d`, `ionice git clone "$c" x d`, `env GIT_X=1 git clone "$c" x d`} {
		if v := ReadStrict(line, panics); !v.Unreadable {
			t.Fatalf("%q: the reader did not fail", line)
		}
		if _, held := strictBackstopWith(line, panics); !held {
			t.Errorf("%q: a failed read of a line that runs git was not held", line)
		}
	}
}

// Every bypass line the repository knows pauses in the strict reader, which is what `enforce` asks of it: the lines that make git run an option the line builds, the same behind a command that pauses first, those
// the reader fails on, and the wrapped and quoted-program lines above.
func TestEveryKnownBypassLinePausesInTheStrictReader(t *testing.T) {
	var all []string
	all = append(all, bypassLines...)
	all = append(all, maskedBypassLines...)
	all = append(all, unreadableGitLines...)
	all = append(all, wrappedGitLines...)
	all = append(all, wrappedGitVariants...)
	for _, c := range quotedProgramLines {
		all = append(all, c.line)
	}
	for _, line := range all {
		if v := readsStrict(line); !v.Paused {
			t.Errorf("%q: read to the end", line)
		}
	}
}
