package shell

import (
	"slices"
	"testing"
)

// A command that runs a command given among its own operands and options (`chroot / rm -rf x`, `strace -o out rm x`, `flock lk bash x.sh`) is read as every wrapper whose options hide the
// command are: each word behind it is asked what a command word is asked. The wrapper's own words are not told from the command's, so an operand that spells a dangerous name
// pauses too, which only reads more. These lines were not paused before the table of such commands was one.
func TestACommandThatRunsOperandsIsAskedAboutEveryWordBehindIt(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		"chroot / rm -rf x", "fakeroot rm -rf x", "strace -f rm x", "chroot --userspec=u:g / rm x", "fakeroot -l lib rm x", "strace -o out rm x", "sudo chroot / rm -rf x", "env -i chroot / rm -rf x",
		"chroot / git push origin main", "proot -r / rm x", "bwrap --bind / / rm x", "sshpass -p x rm x", "setpriv --reuid 1 rm x", "unbuffer rm x", "CHROOT / rm x", "/usr/sbin/chroot / rm x",
		"timeout 5 chroot / rm x", "nice chroot / rm x",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a command behind a command that runs operands was not read: %s", line)
		}
		if !NamedBy(line, patterns) {
			t.Errorf("a pattern the line names was not matched behind a command that runs operands: %s", line)
		}
	}
	if !IsIrreversible("find . -exec chroot / rm {} \\;", patterns) {
		t.Error("what a find runs behind a command that runs operands was not read")
	}
	// A shell handed a file, an interpreter handed a script: code that is not on the line, behind any command that runs operands. No pattern list is needed.
	for _, line := range []string{
		"chroot / bash x.sh", "fakeroot bash x.sh", "flock lk bash x.sh", "chrt 1 bash x.sh", "su -s /bin/bash user x.sh", "su --shell /bin/sh user", "systemd-run --user bash x.sh",
		"nsenter -t 1 bash x.sh", "unshare -r bash x.sh", "xargs -n1 bash x.sh", "strace -f bash x.sh", "chroot / python3 x.py", "nsenter -t 1 python3 x.py", "chroot / s\\h x.sh",
		"fakeroot bash", "chroot / sh -x", "sudo -p prompt bash x.sh", "doas -u me bash x.sh",
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a program that is not on the line was not stopped behind a command that runs operands: %s", line)
		}
	}
	// A readable line behind one, a command that reads, and a shell asked only about itself, are not stopped.
	for _, line := range []string{
		"chroot / ls", "fakeroot ls", "strace -f ls", "strace -c ls", "strace -o \"$log\" -c ls", "chroot / sh -c 'ls'", "fakeroot bash -c 'ls -la'", "nsenter -t 1 sh -c 'ls'", "fakeroot bash --version",
		"timeout 30 grep -r bash .", "xargs -n1 grep -c x", "chroot / echo hi", "flock lk ls", "su -c 'ls' user", "fakeroot ls \"$a\" \"$b\"", "chroot / ls \"$a\" 'b c'",
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a readable line behind a command that runs operands: %s", line)
		}
	}
}

// A word the shell computes behind a command that runs operands is asked three ways: a command flag with a line, an env `-S` however it is spelled, a computed word where the flag stands.
// Lines that failed before: the `-S` with one bare word (`chroot / $e -S reboot`), ANSI-C spellings of the flag (`-$'S'`, `-$'\x53'`, `$'-S'`), a wrapper option whose value stood where the
// command should (`doas -u me $SHELL -c`, `chrt 5`, `systemd-run -u unit`, `sudo -p prompt`), and the computed flag itself.
func TestAComputedWordBehindACommandThatRunsOperandsIsAsked(t *testing.T) {
	for _, line := range []string{
		// A computed env with an `-S` and one bare word, or nothing, or a word the quoting spells.
		"chroot / $e -S reboot", "chroot / $e -S ls", "chroot / $e -Sreboot", "chroot / $e --split-string=reboot", "chroot / $e --split-string reboot", "chroot / $e -iS ls", "chroot / $e -S",
		"nsenter -t 1 $e -S ls", "fakeroot \"$x\" -S 5", "chroot / \"$prog\" -S", "nsenter -t 1 \"$prog\" -S 1G", "doas -u me $e -S ls", "xargs -n1 $e -S ls",
		// The flag spelled in ANSI-C quoting: bash decodes it before env sees it.
		"chroot / $e -$'\\x53' rm -rf x", "chroot / $e -$'S' rm -rf x", "chroot / $e $'-S' rm -rf x", "chroot / $e -$'\\x53' 'rm -rf x'", "chroot / $e $'-S' 'rm -rf x'", "chroot / $e -$'S' reboot",
		"chroot / $e $'--split-string=reboot'", "chroot / $e -$'\\123' reboot", "chroot / $e $'-i' -$'S' ls", "fakeroot $e $'-\\x53' ls",
		// A wrapper option whose value stood where the command should: the shell is the computed word behind it.
		"doas -u me $SHELL -c 'ls'", "chrt 5 $SHELL -c 'ls'", "systemd-run -u unit $SHELL -c 'ls'", "sudo -p prompt $SHELL -c 'ls'", "sudo -p 'Password: ' $SHELL -c 'ls'", "chroot \"$root\" $SHELL -c 'ls'",
		"doas -u me $SHELL --command 'ls'", "systemd-run -u unit $SHELL -lc 'ls'", "sudo -C 4 $SHELL -c 'ls'", "sudo -D /tmp $SHELL -c 'ls'", "sudo -r role $SHELL -c 'ls'", "sudo -T 5 $SHELL -c 'ls'",
		// The flag itself computed: after a shell, or after another computed word.
		"FLAG=-c chroot / $SHELL $FLAG 'ls'", "chroot / $SHELL \"$FLAG\" 'ls'", "chroot / bash $FLAG 'ls'", "chroot / bash \"$FLAG\" \"$LINE\"", "fakeroot sh $F 'ls'", "strace -o \"$log\" $SHELL $F \"$line\"",
		"busybox $SHELL ${F} 'a b'", "chroot \"$root\" $SHELL \"$FLAG\" 'ls'",
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a computed word behind a command that runs operands was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed word behind a command that runs operands was not held on the write arm: %s", line)
		}
	}
	// A computed word that is its own command's argument: a command that runs none of its operands takes `-c` and `-S` for something else, and sudo's `-S` is its own.
	for _, line := range []string{
		"sudo -u \"$u\" -S ls", "sudo -S ls", "sudo -p prompt ls", "sudo -p 'Password: ' -S ls", "sudo -u \"$u\" -p prompt ls", "sudo -A ls", "sudo -C 4 ls", "sort \"$f\" -S \"$size\"", "ssh \"$h\" -S \"$sock\"", "ls \"$d\" -S 'a b'",
		"sort \"$f\" -S 1G -u", "rg \"$p\" -S src tests", "psql \"$url\" -c 'select 1'", "kubectl exec \"$pod\" -c \"$container\" -- ls", "kubectl logs \"$pod\" -c \"$container\"", "echo \"$a\" \"$b\" \"c d\"",
		"fakeroot ls \"$a\" \"$b\"", "chroot / ls \"$a\" 'b c'", "strace -o \"$log\" ls \"$x\"", "tar -C \"$d\" -xf x.tgz",
		// A bare one-word line after `-c` cannot be told from a count or a compile, behind a command that runs operands with no grammar here (`strace -o "$log" -c ls`): the one read left open on purpose.
		// Behind `chroot` and `fakeroot` the grammar says which word is the command (commandStarts), and `fakeroot $SHELL -c reboot` is stopped.
		"strace -o \"$log\" -c ls",
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a computed word that is a command's own argument: %s", line)
		}
		if Classify(line, "/work").Uncertain {
			t.Errorf("held a computed word that is a command's own argument: %s", line)
		}
	}
}

// An ANSI-C string is what bash makes of it before a command sees the word: `$'\x53'` is `S`, `-$'S'` is `-S`.
func TestAnAnsiCQuotedWordIsReadAsBashDecodesIt(t *testing.T) {
	for word, want := range map[string]string{
		`$'\x53'`: "S", `-$'S'`: "-S", `$'-S'`: "-S", `-$'\x53'`: "-S", `$'--split-string'`: "--split-string", `-$'\123'`: "-S", `$'a\tb'`: "a\tb", `$'S'`: "S", `x$'S'y`: "xSy", `$'rm'`: "rm",
		`$''`: "", `'$'`: "$",
	} {
		if got := removeQuotes(word); got != want {
			t.Errorf("removeQuotes(%q) = %q, want %q", word, got, want)
		}
	}
	for word, want := range map[string]bool{`-$'S'`: true, `$'-S'`: true, `-$'\x53'`: true, `$'--split-string=x'`: true, `$'-iS'`: true, `-$'x'`: false, `$'S'`: false, `-S`: true} {
		if got := isSplitFlag(word); got != want {
			t.Errorf("isSplitFlag(%q) = %v, want %v", word, got, want)
		}
	}
	// The word stays a computed one, so a name spelled this way is still no name: `$'rm' -rf x` pauses as `r""m` does.
	if !computes(`$'rm'`) || !IsIrreversible(`$'rm' -rf x`, []string{"rm"}) {
		t.Error("an ANSI-C quoted command word did not stay computed")
	}
}

// `watch -d` takes an optional value, which getopt reads only glued on (`d::`), so `-ds` is `-d` with the value `s` and the command is the line behind it. A cluster whose valued letter stands
// behind a `d` is read both ways and so is the line, because what either reading runs is read.
func TestWatchReadsAClusterBehindDBothWays(t *testing.T) {
	patterns := []string{"rm", "mv", "cp", "git push", ">"}
	for _, line := range []string{
		"watch -ds 'rm x'", "watch -ds 'ls; rm x'", "watch -dq 1 'rm x'", "watch -dn 1 'rm x'", "watch -dn1 'rm x'", "watch -ds d 'rm x'", "watch -bds 'rm x'", "watch -d -s d 'rm x'",
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("did not pause for approval: %s", line)
		}
	}
	for _, line := range []string{"watch -ds 'ls'", "watch -dn 1 'df -h'", "watch -d ls", "watch -d=cumulative ls", "watch -ds ls -la", "watch -n 1 -ds 'df -h'"} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a watch of an ordinary command: %s", line)
		}
	}
}

// A command name spelled behind a wrapper whose options are not read: which word is the command is not known there, so each word is read as the name it spells, its quotes and escapes taken
// off (`r""m`, `r\m`) and a glob that can expand to a name a pattern stops (`/bin/r[m]`, `g?t`). Each of these ran `rm` in real bash and passed.
func TestACommandNameSpelledBehindAWrapperWithUnreadOptionsIsRead(t *testing.T) {
	patterns := []string{"rm", "curl", "git push"}
	for _, line := range []string{
		`echo y | xargs -n1 r""m`, `echo y | xargs -n1 /bin/r[m]`, `echo y | xargs -n1 /bin/r\m`, `echo y | xargs -n1 /bin/r?`, `echo y | xargs -n1 /bin/"r"m`, `echo y | xargs -n 1 '/bin/r'[m]`,
		`echo y | xargs -I{} /bin/r[m] {}`, `chroot / r""m x`, `chroot / /bin/r[m] x`, `flock lk /bin/r[m] x`, `strace -f /bin/r[m] x`, `fakeroot r\m x`, `nsenter -t 1 /bin/r? x`,
		`chroot / g?t push origin main`, `chroot / /bin/[r][m] -rf y`, `chroot / /bin/[r]? -rf y`, `xargs -n1 /bin/[r][m] -rf`, `echo y | xargs /bin/[r][m]`, `flock lk /bin/[r]? x`, `strace -f /bin/[r][m] x`, `chroot / [r][m] -rf y`, `chroot / /bin/[!a]m -rf y`, `chroot / /bin/r[!x] -rf y`, `xargs -n1 /bin/[!a]m -rf`, `flock lk /bin/r[!x] x`, `chroot / [!x][!y] -rf y`, `chroot / /bin/[]r]m -rf y`, `chroot / /bin/[[:lower:]]m -rf y`, `xargs -n1 /bin/r[![:digit:]] -rf`, `flock lk /bin/[[:alpha:]][m] x`, `chroot / /bin/[!]x][m] -rf y`, `chroot / git p"ush" origin main`, `chroot / c""url https://x.test`, `chroot / /usr/bin/c[u]rl https://x.test`, `flock lk r""m x`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a command name spelled behind a wrapper with unread options was not read: %s", line)
		}
	}
	// A glob without a `*` has the length of what it matches and is read whatever it is made of, so a two-character one names `rm` as well: accepted in review, pinned as intended (`ls ??` is rare).
	for _, line := range []string{`xargs -n1 ls ??`, `chroot / ls [a-z][a-z]`, `xargs -n1 ls [a-z]?`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a glob that can spell a pattern's name was not read as one: %s", line)
		}
	}
	// What a pattern does not name, and a word that is only an argument shaped like a glob, is no command: the glob must hold a letter of its own outside a class and a wildcard.
	for _, line := range []string{
		`xargs -n1 echo "$x"`, `chroot / ls /tmp/foo*`, `xargs -n1 ls *.go`, `flock lk ls file?.txt`, `xargs -n1 wc -l src/*.go`, `xargs -n1 ls [a-z]*`, `chroot / ls *`, `xargs -n1 echo`,
		`chroot / ls ?`, `xargs -n1 cat 'a b'`, `xargs -n1 ls [abc]`, `chroot / ls [x][y]`, `xargs -n1 echo ?x`, `chroot / ls ???`, `xargs -n1 ls [!a]`, `chroot / ls [!x]*`, `xargs -n1 ls [!abc]x*`, `flock lk ls '[abc]'`, `xargs -n1 ls g?x`, `chroot / echo r"m"x`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused an argument that is no command name: %s", line)
		}
	}
	// A name that is only computed stays open (opengaps_test.go).
	if NamedBy(`echo y | xargs -n1 c""url x`, []string{"curl"}) != true || NamedBy(`echo y | xargs -n1 /bin/c[u]rl x`, []string{"curl"}) != true {
		t.Error("a denied tool spelled behind a wrapper with unread options was not named")
	}
}

// A command flag spelled with ANSI-C quoting, a backslash or quotes in the middle is the flag it spells once bash has read it: `$s -$'c' 'ls'`, `$s $'-c' 'ls'` and `$s -\c 'ls'` each ran the
// line in real bash, and passed behind a command that runs an operand.
func TestACommandFlagSpelledWithAnsiCOrEscapesIsTheFlag(t *testing.T) {
	for _, line := range []string{
		`fakeroot $SHELL -$'c' 'rm -rf x'`, `fakeroot $SHELL $'-c' 'rm -rf x'`, `fakeroot $SHELL $'--command=rm -rf x'`, `fakeroot $SHELL -\c 'rm -rf x'`, `fakeroot $SHELL --com$'mand' 'rm -rf x'`,
		`fakeroot $SHELL -$'l'$'c' 'rm -rf x'`, `fakeroot $SHELL --co"mmand" 'rm -rf x'`, `fakeroot $SHELL -"c" 'rm -rf x'`, `chroot / $SHELL -$'c' 'rm -rf x'`, `strace -f $SHELL $'-lc' 'ls'`,
		`flock lk $SHELL --command='rm x'`, `chroot / $SHELL -$'\x63' 'ls'`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a command flag spelled with ANSI-C quoting or an escape was not read on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a command flag spelled with ANSI-C quoting or an escape was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{`fakeroot ls -c file`, `fakeroot $SHELL --login`, `fakeroot $SHELL $'-x'`, `chroot / ls "$a" $'b c'`, `fakeroot sort $'-c' file`} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a line with no command flag in it: %s", line)
		}
	}
	for word, want := range map[string]string{`-$'c'`: "-c", `$'-c'`: "-c", `-\c`: "-c", `--com$'mand'`: "--command", `-c'ls'`: "-c'ls", `'-c'`: "-c", `-c$'rm x'`: "-c$'rm x"} {
		if got := flagSpelling(word); got != want {
			t.Errorf("flagSpelling(%q) = %q, want %q", word, got, want)
		}
	}
}

// A shell flag spelled with a variable (`-$c`, `-$FLAG`, `-${x}`) behind a computed shell may be `-c`: a computed option among the options that open the words after a computed word is held, across
// the commands that run an operand and the ones that hand their operands on. Real sh ran each (`s=/bin/sh; c=c; $s -$c "touch MK"`).
func TestAComputedOptionAfterAComputedShellIsHeld(t *testing.T) {
	for _, line := range []string{
		`chroot / $SHELL -$c 'rm -rf x'`, `chroot / $SHELL -$FLAG 'ls'`, `fakeroot $SHELL -${x} 'ls'`, `fakeroot $SHELL -"$c" 'ls'`, `fakeroot $SHELL -l$c 'ls'`, `fakeroot $SHELL --$long 'ls'`,
		`docker exec c $SHELL -$c 'ls'`, `kubectl exec pod -- $SHELL -$c 'ls'`, `ssh host $SHELL -$c 'ls'`, `entr $SHELL -$c 'ls'`, `strace -f "$SHELL" -$c 'ls'`, "fakeroot $SHELL -`echo c` 'ls'",
		`docker run --entrypoint "$SHELL" img -$c 'ls'`,
		// A literal option between the shell and the computed word that may be `-c` (real sh ran each of the first two).
		`chroot / $SHELL -x $FLAG 'rm -rf x'`, `fakeroot "$s" -l -x $f 'ls'`, `docker exec c $SHELL -x "$f" 'ls'`, `fakeroot bash -x $f 'ls'`, `echo y | xargs -n1 "$SHELL" -x $f 'ls'`,
	} {
		if !IsIrreversible(line, nil) {
			t.Errorf("a computed option after a computed shell was not stopped on the attention rail: %s", line)
		}
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a computed option after a computed shell was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{
		`fakeroot $SHELL $'-x'`, `fakeroot $SHELL --login`, `chroot / ls -l`, `strace -o "$log" ls -l`, `xargs -n1 echo -$n`, `ssh host ls -$n`, `docker exec c ls -$n`, `fakeroot ls -$n file`, `kubectl exec pod -- ls -$n`,
		`fakeroot ls -l "$a" 'b c'`, `chroot / ls -l "$a" "$b"`, `fakeroot $SHELL -x script.sh`, `fakeroot $SHELL -x "$script"`, `xargs -n1 ls -l "$a" 'b c'`,
	} {
		if IsIrreversible(line, nil) {
			t.Errorf("paused a computed option that follows no computed word: %s", line)
		}
	}
}

// ssh runs the command of `-o ProxyCommand=` and `-o LocalCommand=` on this machine (real ssh ran each of the three spellings before it tried to connect). They are read as the command lines they
// are, so a computed shell, a denied command or a write among them is seen on both rails.
func TestAnSshCommandOptionIsACommandLine(t *testing.T) {
	patterns := []string{"rm"}
	for _, line := range []string{
		`ssh -o ProxyCommand='rm -rf x' host`, `ssh -oProxyCommand='rm -rf x' host`, `ssh -o 'ProxyCommand rm -rf x' host`, `ssh -o proxycommand='rm -rf x' host`, `ssh -o LocalCommand='rm -rf x' host`,
		`ssh -o BatchMode=yes -o ProxyCommand='rm x' host`, `ssh -o ProxyCommand='rm x' host rm y`,
		// An `o` in a cluster of short options takes the value like a lone `-o` (real ssh ran each), and the option is read behind a wrapper that peels nothing.
		`ssh -voProxyCommand='rm -rf x' host`, `ssh -vo ProxyCommand='rm -rf x' host`, `ssh -4vo 'ProxyCommand rm -rf x' host`, `ssh -p 22 -qoLocalCommand='rm x' host`,
		`chroot / ssh -o ProxyCommand='rm -rf x' host`, `fakeroot ssh -oProxyCommand='rm -rf x' host`, `echo y | xargs -n1 ssh -vo ProxyCommand='rm x' host`, `flock lk ssh -o ProxyCommand='rm x' host`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a command ssh runs for ProxyCommand was not read on the attention rail: %s", line)
		}
	}
	for _, line := range []string{
		`ssh -o ProxyCommand="$SHELL -c 'ls'" host`, `ssh -oProxyCommand="$SHELL -c ls" host`, `ssh -o LocalCommand="$CMD" host`, `ssh -o ProxyCommand='sh -c "$x"' host`, `ssh -o ProxyCommand=$CMD host`,
	} {
		if !Classify(line, "/work").Uncertain {
			t.Errorf("a command ssh runs, that is computed, was not held on the write arm: %s", line)
		}
	}
	for _, line := range []string{`ssh -o ProxyCommand='echo x > /etc/cfg/policy.json' host`, `ssh -vo ProxyCommand='echo x > /etc/cfg/policy.json' host`, `chroot / ssh -o ProxyCommand='echo x > /etc/cfg/policy.json' host`} {
		if got := WriteTargets(line, "/work"); !slices.Contains(got, "/etc/cfg/policy.json") {
			t.Errorf("a write inside an ssh ProxyCommand was not seen (%q): %s", got, line)
		}
	}
	for _, line := range []string{`ssh -o BatchMode=yes host ls`, `ssh -o ProxyJump=j host`, `ssh -o StrictHostKeyChecking=no host`, `ssh -o ProxyCommand=none host`, `ssh -vo BatchMode=yes host`, `ssh -4vo ProxyJump=j host`, `ssh -vp 22 host ls`, `ssh -p 22 host`, `ssh host 'echo hi'`, `ssh -o "ProxyCommand=ssh -W %h:%p jump" host`} {
		if Classify(line, "/work").Uncertain {
			t.Errorf("held an ssh line whose command options run nothing unreadable: %s", line)
		}
	}
}

// A getopt wrapper (`flock`, `su`, `runuser`, `script`) reads a cluster that holds a `c` as its own `-c` with the rest of the cluster glued on as its line, so `flock lk bash -cl 'rm -rf x'` was the line
// `l 'rm -rf x'` and the shell behind it, whose `-cl` is a cluster of its own, was never asked. Real bash ran each of these (a stand-in for the wrapper that runs its operands; util-linux's own in a
// container), and each is read now as the shell reads it.
func TestAShellBehindAGetoptWrapperIsReadWithItsOwnFlags(t *testing.T) {
	patterns := []string{"rm", "git push"}
	for _, line := range []string{
		`flock lk bash -cl 'rm -rf x'`, `flock lk sh -cx 'rm -rf x'`, "flock lk bash -${c}l 'rm -rf x'", `flock lk bash -ce 'rm -rf x'`, `flock lk zsh -cl 'rm -rf x'`, `flock -x lk bash -cv 'rm -rf x'`,
		`su user bash -cl 'rm -rf x'`, `runuser -u u bash -cx 'rm -rf x'`, `script -q out bash -cl 'rm -rf x'`, `su -s /bin/bash user bash -cl 'git push origin main'`, `flock lk /bin/bash -cl 'rm -rf x'`,
		`flock lk "bash" -cl 'rm -rf x'`, `flock lk bash -c 'rm -rf x'`, `flock lk bash -lc 'rm -rf x'`, `flock lk -c 'rm -rf x'`, `su user -c 'rm -rf x'`, `flock lk sudo bash -cl 'rm -rf x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a shell behind a getopt wrapper was not read: %s", line)
		}
		if !NamedBy(line, patterns) {
			t.Errorf("a pattern named by the shell behind a getopt wrapper was not matched: %s", line)
		}
	}
	for _, line := range []string{
		`flock lk bash -cl 'ls'`, `flock lk sh -cx 'echo hi'`, `su user bash -cl 'ls -la'`, `flock lk ls -cl`, `script -q out ls`, `su -c 'ls' user`, `flock lk bash -c 'ls'`, `flock lk -c 'ls'`, `runuser -u u ls -cl`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("paused a line behind a getopt wrapper that names nothing unsafe: %s", line)
		}
	}
}

// A class that stands for the flag letter (`-[c]`, `-[!x]`, `-[a-d]`) is the flag once bash expands it against a file named `-c`, which a room can create first; with none bash leaves the word as it is
// and the shell takes the next word for a file. Read as the flag, which only reads more.
func TestAGlobClassStandingForTheCommandFlagIsReadAsTheFlag(t *testing.T) {
	patterns := []string{"rm"}
	for _, line := range []string{
		`chroot / bash -[c] 'rm -rf x'`, `bash -[c] 'rm -rf x'`, `su user bash -[c] 'rm -rf x'`, `flock lk bash -[c] 'rm -rf x'`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("a shell with its command flag spelled as a glob class was not read: %s", line)
		}
	}
	for _, line := range []string{
		`chroot / $SHELL -[c] 'rm -rf x'`, `chroot / $SHELL -[a-d] 'ls'`, `fakeroot $SHELL -[!x] 'ls'`, `strace -f $SHELL -[[:alpha:]] 'ls'`,
	} {
		if !IsIrreversible(line, nil) || !Classify(line, "/work").Uncertain {
			t.Errorf("a computed shell with its command flag spelled as a glob class was not stopped: %s", line)
		}
	}
	for _, line := range []string{`chroot / $SHELL -[x] 'ls'`, `chroot / $SHELL '-[c]' 'ls'`, `chroot / $SHELL -\[c\] 'ls'`, `chroot / ls -[c]`, `ls -[c]`, `grep -[c] x file`, `su user ls -[c]`} {
		if IsIrreversible(line, patterns) || Classify(line, "/work").Uncertain {
			t.Errorf("paused a word that is not a glob class standing for the command flag: %s", line)
		}
	}
}
