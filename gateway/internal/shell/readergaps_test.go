package shell

import "testing"

// A glob class glued to a quoted or escaped line (`-[c]'rm -rf x'`, `-[c]rm\ -rf\ x`) is `-c` and its line once bash expands the class against a file named `-c` (a getopt wrapper takes a value glued to
// its flag): the guard that keeps a quoted class from being read as a glob is per class, not per word.
func TestAGlobClassGluedToALineIsTheFlagAndItsLine(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`chroot / $SHELL -[c]'rm -rf x'`, `flock lk $SHELL -[c]'rm -rf x'`, `chroot / $SHELL -[c]"rm -rf x"`, `fakeroot $SHELL -[a-d]'ls'`, `chroot / $SHELL -[c]$'rm x'`,
		`flock lk bash -[c]'rm -rf x'`, `chroot / $SHELL -x[c]'ls'`, `chroot / $SHELL -[c]c 'rm -rf x'`, `chroot / $SHELL -cc 'rm -rf x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a computed shell with a glob class glued to its line was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell with a glob class glued to its line was not held on the write arm: %s", line)
		}
	}
	// A getopt wrapper takes a value glued to its flag, escaped as well as quoted (real flock ran `-crm\ -rf\ x`); a shell does not, and the plain `-crm\ -rf\ x` after a computed shell is as open as it was.
	for _, line := range []string{`flock lk $SHELL -[c]rm\ -rf\ x`, `flock lk bash -[c]rm\ -rf\ x`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a getopt wrapper's flag spelled as a glob class with its escaped line glued on was not read: %s", line)
		}
	}
	// A class inside quotes or behind a backslash is no glob, whatever stands beside it.
	for _, line := range []string{`chroot / $SHELL '-[c]'x`, `chroot / $SHELL -\[c\]'ls'`, `chroot / $SHELL "-[c]"'ls'`, `chroot / ls -[c]'a b'`, `chroot / $SHELL -[x]'ls'`, `grep -[c]'x' file`} {
		if IsIrreversible(line, patterns) || Classify(line, "/work").Uncertain {
			t.Errorf("paused a word whose class is quoted or is no class for the flag: %s", line)
		}
	}
	for word, want := range map[string]string{`-[c]'rm -rf x'`: `-c'rm -rf x'`, `-[c]`: "-c", `'-[c]'x`: `-[c]'x`, `-\[c\]`: `-\[c\]`} {
		if got := flagSpelling(word); got != want {
			t.Errorf("flagSpelling(%q) = %q, want %q", word, got, want)
		}
	}
}

// A `?` or `*` glob stands for the flag of a computed shell once the room has made a file named `-c` (real bash 5.2 expanded `-?` and `-*` to `-c` and ran the line): it is read as the flag where a
// flag stands, as a class is. A word is asked only there (after a computed word or a shell), so `ls -?` and `grep -\* x` pass.
func TestAQuestionMarkOrStarGlobStandingForTheCommandFlagIsReadAsTheFlag(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`flock lk $SHELL -? 'rm -rf x'`, `flock lk "$SHELL" -* 'rm -rf x'`, `chroot / $SHELL -? 'rm -rf x'`, `chroot / $SHELL -* 'ls'`, `fakeroot $SHELL -?'rm -rf x'`, `fakeroot $SHELL -*'ls'`,
		`chroot / $SHELL -*c 'ls'`, `chroot / $SHELL -?c 'ls'`, `chroot / $SHELL -l? 'ls'`, `chroot / $SHELL -?? 'ls'`, `chroot / $SHELL -c* 'ls'`, `chroot / $SHELL +? 'ls'`, `docker exec c $SHELL -? 'ls'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a computed shell with a ? or * glob where its command flag stands was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell with a ? or * glob where its command flag stands was not held on the write arm: %s", line)
		}
	}
	// A literal shell given the glob is read the same, and its line is the write arm's own to read.
	for _, line := range []string{`flock lk bash -? 'rm -rf x'`, `chroot / bash -* 'rm -rf x'`, `docker exec c bash -? 'rm -rf x'`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a shell with a ? or * glob where its command flag stands was not read: %s", line)
		}
	}
	for _, line := range []string{
		`ls -?`, `grep -\* x`, `ls -*`, `chroot / ls -? 'a b'`, `chroot / ls -*`, `grep -? x file`, `chroot / $SHELL '-?' 'ls'`, `chroot / $SHELL -\? 'ls'`, `chroot / $SHELL "-*" 'ls'`,
		`fakeroot ls "$x" -? y`, `cp -* /tmp/x`,
	} {
		if IsIrreversible(line, patterns) || Classify(line, "/work").Uncertain {
			t.Errorf("paused a ? or * glob that stands for no command flag: %s", line)
		}
	}
}

// Every shell (bash, dash, sh, zsh) takes `+c` for `-c` (real bash 5.2 and dash ran `bash +c 'cmd'`), so a literal shell behind a command whose own words are not read (`docker exec`, `kubectl exec`,
// `ssh`, `entr`) hands on a line when its flag is `+c`.
func TestAPlusCCommandFlagIsAFlag(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`docker exec c bash +c 'rm -rf x'`, `kubectl exec p -- bash +c 'rm -rf x'`, `entr bash +c 'rm -rf x'`, `ssh h bash +c 'rm -rf x'`, `docker run --rm img sh +c 'rm -rf x'`, `docker exec c bash +xc 'rm -rf x'`,
		`docker exec c bash +c -x 'rm -rf x'`, `docker exec c bash -x +c 'rm -rf x'`, `nerdctl run img zsh +c 'rm -rf x'`, `docker exec c bash +co pipefail 'rm -rf x'`, `docker exec c bash -[c] 'rm -rf x'`, `kubectl exec p -- sh +[c] 'rm -rf x'`,
		`bash +c 'rm -rf x'`, `chroot / bash +c 'rm -rf x'`, `chroot / $SHELL +c 'rm -rf x'`, `docker exec c bash +c 'git push origin main'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a shell with +c for its command flag was not read on the attention rail: %s", line)
		}
	}
	// A `+` option is none the shell grammar models (shellcall.go), so a shell given one pauses whatever its line says; a `+c` that no shell takes does not.
	for _, line := range []string{`docker exec c bash +c 'ls'`, `kubectl exec p -- sh +c 'echo hi'`, `docker exec c bash +x 'ls'`, `entr bash +c 'make'`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a shell given a + option did not pause: %s", line)
		}
	}
	for _, line := range []string{`docker exec c bash +o pipefail`, `docker exec c grep +c x`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line with no shell line in it: %s", line)
		}
	}
}

// `entr` takes its options by getopt, which permutes: `-s` after the utility still makes the first operand a line for the shell (`entr 'rm -rf x' -s`, `entr -r 'rm -rf x' -s`), and what follows `--` is
// operands.
func TestEntrDashSAfterTheLineStillHandsItToAShell(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`entr 'rm -rf x' -s`, `entr -r 'rm -rf x' -s`, `entr 'rm -rf x' -rs`, `entr -r 'rm -rf x' -c -s`, `entr 'git push origin main' -s`, `ls | entr 'rm -rf x' -s`, `entr -s 'rm -rf x'`, `entr -rs 'rm -rf x'`,
		`entr -s -- 'rm -rf x'`, `entr 'rm -rf x' -s -r`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("the line entr hands to a shell with a -s after it was not read: %s", line)
		}
	}
	for _, line := range []string{`entr 'ls' -s`, `entr -r ls`, `entr -s 'echo hi'`, `entr pytest -s`, `entr make -s`, `entr 'rm -rf x' --sh`, `entr -- ls -s`, `entr ls`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused an entr line with no unsafe line in it: %s", line)
		}
	}
}

// `find -exec` runs the command it names: a wrapper, ssh, su, flock -c and docker exec among them are read as the line's own commands are (the parser walks them, and findActs peels a wrapper before
// it asks). Pinned so the three that were reported stay held.
func TestFindExecNamesTheCommandItRuns(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`find / -exec ssh -o ProxyCommand='rm -rf x' host \;`, `find / -exec su -c 'rm -rf x' {} \;`, `find / -exec docker exec c bash -c 'rm -rf x' \;`, `find . -exec env rm -rf {} \;`, `find . -exec env -i rm -rf {} \;`,
		`find . -exec nice rm -rf {} \;`, `find . -exec env -S 'rm -rf' {} \;`, `find . -exec env -S '#' rm -rf x \;`, `find . -execdir env rm -rf {} \;`, `find . -ok env rm -rf {} \;`,
		`find . -exec flock lk -c 'rm -rf x' \;`, `find . -exec chroot / rm -rf x \;`, `find . -exec timeout 5 rm -rf x \;`, `find . -exec docker exec c bash +c 'rm -rf x' \;`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("what find -exec runs was not read: %s", line)
		}
	}
	for _, line := range []string{`find . -exec docker exec c bash -c 'ls' \;`, `find . -exec env ls {} \;`, `find . -exec nice ls {} \;`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a find -exec that runs nothing unsafe: %s", line)
		}
	}
}

// A bare variable among the words of a git subcommand that takes options that run a program is held when the SAME line gave the name a value that is not plain text: `c=-c`, a value built by `+=`,
// by a substitution or by `read`. A name the line never assigns, a plain value and a subcommand without such options pass. The first three ran in real git 2.54.
func TestAGitWordTheLineBuildsIsHeld(t *testing.T) {
	patterns := []string{"rm"}
	for _, line := range []string{
		`c=-c; git clone "$c" core.hooksPath=./h src d`, `o=--upload-pack; git clone "$o" 'rm -rf y' file://src d`, `o=--upload-pack; git fetch "$o" 'rm -rf y' origin`, `c=-; c+=c; git clone "$c" x y`,
		`o=$(echo -c); git clone "$o" core.hooksPath=./h src d`, "o=`echo -c`; git clone $o x y", `read c; git clone "$c" x y`, `e=-e; git config user.name "$e"`, `e=-e; git config "$e"`, `export o=$x; git fetch "$o" origin`,
		`o=--upload-pack; git -C d fetch "${o}" origin`, `o=--exec; env git ls-remote "$o" x`, `o=--exec; xargs -n1 git ls-remote "$o" x`, `printf -v o -- -c; git clone "$o" x y`, `mapfile o < f; git fetch "$o"`,
		`o=--upload-pack git fetch "$o" origin`, `a=--upload-pack; b=x; git fetch "$b" "$a"`, `b=$(git branch --show-current); git pull origin "$b"`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a git word the line builds was not held on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a git word the line builds was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{
		`git clone "$url" "$dir"`, `git fetch "$remote"`, `url=https://x/y.git; git clone "$url" d`, `n=3; git clone --depth "$n" u d`, `b=$(git branch --show-current); git checkout "$b"`, `b=$(git rev-parse HEAD); git log "$b"`,
		`i=$((i+1)); git clone --depth "$i" u d`, `c=-c; git status "$c"`, `c=-c; echo "$c"; git log`, `c=x; git clone "$c" d`, `c=-c; git clone "$d" x`, `c=-c; git clone "pre-$c" x`,
		`x=$(date); git commit -m "$x"`,
	} {
		if IsIrreversible(line, patterns) || Classify(line, "/work").Uncertain {
			t.Errorf("paused a git line whose words the line does not build into an option: %s", line)
		}
	}
}

// `"$c$d"` is not a bare variable, and `c=-c; git clone "$c$d" x` is `-c` with whatever `$d` holds glued on: it is a reported line, and the strict reader's backstop holds it on the write arm.
func TestAConcatenatedGitWordTheLineBuildsIsHeldOnTheWriteArm(t *testing.T) {
	for _, line := range []string{`c=-c; git clone "$c$d" x`, `c=-c; git clone "$c$d" core.hooksPath=./h src d`, `c=-; git clone "${c}c" core.hooksPath=./h src d`} {
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a git word the line concatenates was not held on the write arm: %s", line)
		}
	}
}

// A wrapper with nothing behind it runs nothing this package can read, and must not be taken for a command with a computed word.
func TestAWrapperWithNothingBehindItIsNotACommandWithAComputedWord(t *testing.T) {
	for _, line := range []string{`timeout`, `fakeroot`, `chroot`, `chroot /`, `fakeroot -u`, `env`, `nice`, `strace`} {
		func() {
			defer func() {
				if r := recover(); r != nil {
					t.Errorf("a wrapper alone made the reader panic: %s: %v", line, r)
				}
			}()
			IsIrreversible(line, []string{"rm"})
			Classify(line, "/work")
		}()
	}
}
