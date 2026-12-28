package shell

import (
	"strings"
)

// Wrappers that stand in front of the real command. Peeled so `sudo rm -rf /` is an `rm`.
var shellWrappers = map[string]bool{
	"sudo": true, "env": true, "nohup": true, "time": true, "command": true,
	"builtin": true, "exec": true, "nice": true, "ionice": true, "stdbuf": true,
	"xargs": true, "doas": true, "timeout": true, "gtimeout": true,
	"setsid": true, "nsenter": true, "unshare": true, "systemd-run": true,
}

// operandWrappers run a command given among operands and options of their own (`flock LOCK cmd`, `su USER`, `chrt PRIORITY cmd`, `taskset MASK cmd`, `chroot ROOT cmd`, `strace -o FILE cmd`,
// `fakeroot -l LIB cmd`), so the word after them is as likely a lock file, a user, a mask, a root or an option's value as the command, and peeling to it would name the wrong word. `watch` is here
// for a different reason: its arguments are a command LINE for `sh -c` (watchLine), so no word of them is the command a ceiling could match. CommandOf hands back every word, the wrapper
// first, as it does where a wrapper's options hide the command; only `taskset`, whose operand is one mask or list, is peeled (wrapperGrammars). Every question asked of a command is asked of
// each word behind one of these, as it is behind a wrapper with options: the pattern list, a shell given a file, inline source, an edit in place, and the computed-shell stops (computedShellAmong).
var operandWrappers = map[string]bool{
	"flock": true, "su": true, "runuser": true, "script": true, "chrt": true, "taskset": true, "watch": true,
	"chroot": true, "fakeroot": true, "fakechroot": true, "faketime": true, "strace": true, "ltrace": true, "proot": true, "bwrap": true, "firejail": true,
	"sshpass": true, "torsocks": true, "proxychains": true, "proxychains4": true, "tsocks": true, "setpriv": true, "runcon": true, "unbuffer": true, "parallel": true,
	// More programs that run the command after their own words: runit's chpst, daemontools' and s6's privilege, limit, lock and environment wrappers, and the resource and
	// tracing front ends. A wrapper nobody lists is still an unknown program whose words are not read; these are the ones a model reaches for.
	"chpst": true, "setuidgid": true, "envuidgid": true, "softlimit": true, "setlock": true, "envdir": true, "s6-setuidgid": true, "s6-envuidgid": true, "s6-softlimit": true,
	"s6-setlock": true, "s6-envdir": true, "s6-applyuidgid": true, "caffeinate": true, "numactl": true, "cpulimit": true, "systemd-inhibit": true, "nocache": true, "catchsegv": true,
	"valgrind": true, "prlimit": true, "sg": true, "sem": true,
}

// commandFlagWrappers are the operandWrappers whose `-c` or `--command` is a command line a shell runs (`su -c 'rm x'`, `flock LOCK -c 'rm x'`), and whose value
// may be glued to the flag (`-c'rm x'`, `--command=rm`), as a getopt tool's is. `-c` is no command line elsewhere (`grep -c`, `tar -czf`) and is not read as one.
var commandFlagWrappers = map[string]bool{"flock": true, "su": true, "runuser": true, "script": true, "sg": true}

// shellKeywords occupy the command-word position without being a command. `for f in a; do
// rm $f; done` splits on `;` and the middle segment begins with `do`, on no pattern list,
// so the `rm` behind it would never be read: keywords are peeled like a wrapper. `in`,
// `esac`, `fi` and `done` cannot introduce a command; they are listed so a segment that
// begins with one reduces to nothing.
var shellKeywords = map[string]bool{
	"if": true, "then": true, "else": true, "elif": true, "fi": true,
	"for": true, "while": true, "until": true, "do": true, "done": true,
	"case": true, "esac": true, "in": true, "select": true, "function": true,
	"!": true, "[[": true, "]]": true,
}

// nestedShells take a command line as an argument. Unlike the inline interpreters
// (interpreter.go) they are not irreversible whatever the argument says: `sh -c 'ls'` is a
// command line this package can read, so it reads it, by the closed grammar of shellcall.go. A foreign shell (`csh`, `fish`, `pwsh`) is one too, whose line is never read.
var nestedShells = func() map[string]bool {
	m := map[string]bool{}
	for name := range shellGrammars {
		m[name] = true
	}
	for name := range foreignShells {
		m[name] = true
	}
	return m
}()

// sourcingBuiltins (`.` and `source`) run a file in the CURRENT shell. They cannot join
// nestedShells, which exist to read a `-c` argument: these have none, the program is always
// a file. So they are unconditional, like the inline interpreters. Known cost:
// `. .venv/bin/activate` pauses.
var sourcingBuiltins = map[string]bool{".": true, "source": true}

// maxNestDepth bounds the recursion of readSegments, in nested `-c` lines and substitutions together; past eight levels a line is probing.
//
// Hitting the bound is reported, not swallowed: returning the segments read so far would be
// a permission grant, since nine `sh -c` wrappers put the command back out of sight.
// `readSegments` says why it gave up, and giving up is treated as irreversible.
const maxNestDepth = 8

// nestedCommandLine returns the command line carried as an argument by a nested shell or by
// `eval`, and whether there was one.
//
// The arguments are the parser's words, so a quoted command line is one of them; the caller reads the line again as the parser reads any line. A nested shell's trailing
// positional arguments are joined in too, so the classifier examines a little more than will run rather than less.
//
// A command that is no shell may run one behind its own words (`setsid sh -c '…'`, `nsenter -t 1 sh -c '…'`, `chroot / sh -c '…'`), so every other command word is
// asked the same question of its arguments: the list of wrappers cannot be the thing that finds the inner line, since a name nobody listed would hide it.
//
// budget is what parallel may still build for the whole line being read (parallelLinesWithin); nil reads one call alone.
func nestedCommandLine(name string, args []string, budget *int) (string, bool) {
	// A wrapper's options hid the command word, so the nested shell is among the words behind
	// it. Reporting nothing here would put the inner line out of reach of every rail.
	if strings.ToLower(name) == wrapperUnresolved {
		lines := operandLines(args)
		if more, _, found := parallelLinesWithin(args, budget); found {
			lines = append(lines, more...)
		}
		if len(lines) > 0 {
			if behind, ok := lineBehindAt(args, true, 1); ok {
				lines = append(lines, behind)
			}
			return strings.Join(lines, "\n"), true
		}
	}
	return nestedLineAt(name, args, 0)
}

// maxWrapperChain bounds how many wrappers deep one reading of nestedCommandLine follows its own words (`flock l flock l … sh -c LINE`): each step scans the words behind it, so an
// unbounded chain is quadratic. Past the bound the words left are handed back as a line of their own, which the parser reads one nesting level deeper (maxNestDepth), so a longer chain is
// still read, and one past both bounds is a line that cannot be read and pauses.
const maxWrapperChain = 32

// nestedLineAt is nestedCommandLine with the number of wrappers already followed (maxWrapperChain).
func nestedLineAt(name string, args []string, depth int) (string, bool) {
	name = strings.ToLower(name)
	// A wrapper's options hid the command word, so the nested shell is among the words behind
	// it. Reporting nothing here would put the inner line out of reach of every rail.
	if name == wrapperUnresolved {
		return lineBehindAt(args, true, depth+1)
	}
	if name == "eval" {
		return lineOf(args), len(args) > 0
	}
	// `mapfile -C 'cmd' -c 1 a` runs its callback in the current shell, once a quantum of lines is read.
	if name == "mapfile" || name == "readarray" {
		taken, _ := options(args, mapfileWithArg)
		if callback := taken['C']; len(callback) > 0 {
			return removeQuotes(callback[len(callback)-1]), true
		}
		return "", false
	}
	if name == "watch" {
		return watchLine(args)
	}
	if name == "entr" {
		if line, ok := entrLine(args); ok {
			return line, true
		}
	}
	if name == "ssh" {
		// `-o ProxyCommand=LINE` and `-o LocalCommand=LINE` run a command on this machine, and a shell given after the host runs on the other: both are read.
		if line, ok := sshOptionLine(args); ok {
			if behind, found := lineBehindAt(args, false, depth+1); found {
				line += "\n" + behind
			}
			return line, true
		}
	}
	// A launcher hands its words on as a command (projectcode.go launcherLine): `uv run rm -rf build`, `npx cp a /etc/x`.
	if line, ok := launcherLine(name, args); ok {
		if behind, found := lineBehindAt(args, false, depth+1); found && behind != line {
			line += "\n" + behind
		}
		return line, true
	}
	if shell, rest, ok := shellOf(name, args); ok {
		if line, readable := shellLine(shell, rest); readable || foreignShells[shell] {
			return line, readable
		}
		// Options the grammar does not model: the call pauses (runsAProgramNotOnTheLine, hidesAnUnreadShell), and the line a shell may take from them is read all the same, so what it
		// names is named (`bash +c 'rm -rf x'`, `bash -${c}l 'rm -rf x'`).
		return commandFlagLine(rest, false, namedLetters(shell))
	}
	if !commandFlagWrappers[name] {
		return lineBehindAt(args, false, depth+1)
	}
	line, ok := commandFlagLine(args, commandFlagWrappers[name], namedLetters(name))
	if commandFlagWrappers[name] {
		// A getopt wrapper's own `-c` is read as getopt reads it, which takes a cluster that holds a `c` for `-c` and the rest of the cluster for its value: `flock lk bash -cl 'rm x'` reads
		// as the line `l 'rm x'`. A shell among the words behind it has flags of its own (`-cl`, `-cx`), so it is asked as well, and both readings are read.
		if behind, found := lineBehindAt(args, false, depth+1); found && behind != line {
			return strings.TrimSpace(line + "\n" + behind), true
		}
	}
	return line, ok
}

// entrLine is the command line `entr -s` runs: its first operand, evaluated by the interpreter in $SHELL as `sh -c` would. entr takes its options by getopt, which permutes, so `-s` (alone or in a
// cluster such as `-rs`) selects that reading wherever it stands before a `--`, after the line as well (`entr 'rm -rf x' -s`); the first word that is no option, or the first after a `--`, is the line.
// Without `-s` the words are a program and its arguments (operandCommand), not a line. A `-s` that is the utility's own (`entr pytest -s`) reads the utility's name as a line, which names a command
// no more than it did.
func entrLine(args []string) (string, bool) {
	shell, line, operands := false, -1, false
	for i, arg := range args {
		word := removeQuotes(arg)
		switch {
		case operands:
		case word == "--":
			operands = true
			continue
		case strings.HasPrefix(word, "--"):
			continue
		case strings.HasPrefix(word, "-") && len(word) > 1:
			shell = shell || strings.Contains(word[1:], "s")
			continue
		}
		if line < 0 {
			line = i
		}
	}
	if !shell || line < 0 {
		return "", false
	}
	return lineOf(args[line : line+1]), true
}

// sshOptionLine is the command line an `-o ProxyCommand=…` or `-o LocalCommand=…` of ssh carries (`-o KEY=VALUE`, `-oKEY=VALUE`, `-o 'KEY VALUE'`, the key in any case, and an `o` inside a
// cluster of short options: `-voKEY=VALUE`, `-vo KEY=VALUE`), which ssh runs on this machine before it connects.
func sshOptionLine(args []string) (string, bool) {
	var lines []string
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		if !strings.HasPrefix(word, "-") || strings.HasPrefix(word, "--") {
			continue
		}
		for at := 1; at < len(word); at++ {
			if strings.IndexByte(sshValued, word[at]) < 0 {
				continue
			}
			option := word[at+1:]
			if option == "" && i+1 < len(args) {
				option = removeQuotes(args[i+1])
				i++
			}
			if word[at] == 'o' {
				key, value, found := strings.Cut(option, "=")
				if !found {
					key, value, found = strings.Cut(option, " ")
				}
				if key = strings.ToLower(strings.TrimSpace(key)); found && (key == "proxycommand" || key == "localcommand") {
					lines = append(lines, strings.TrimSpace(value))
				}
			}
			break
		}
	}
	return strings.Join(lines, "\n"), len(lines) > 0
}

// lineBehindAt is the command line carried by the first word that runs one: a nested shell, `watch` or a wrapper whose `-c` is a command line, and where a wrapper's
// options hid the command word (hidden), `eval`. The words are asked in turn, so a shell with nothing to read does not hide a later one. A word is the name it
// spells once its quoting is taken off (`s\h`, `"s"h` and `s”h` are `sh`); one the shell computes (`$SHELL`) is not read here, and `computedShellAmong` stops for it.
//
// A `-c` wrapper or ssh that yields no line has already asked every word behind it (nestedCommandLine reads lineBehindAt of its words), so the walk does not ask them again: once it has, only an
// `eval` (which hidden adds) is left to find. Asking again made `flock l ` or `su u ` repeated n times cost 2^n.
//
// A shell whose own grammar yields no line falls back to the command flags among the words behind it (commandFlagLine), and a later shell read with the same letters taking a value
// (namedLetters) would scan a tail of the same words for the same flags, so it is not scanned again (flagless): a line of shell names was quadratic.
//
// depth is the number of wrappers already followed; past maxWrapperChain the words are the line.
func lineBehindAt(words []string, hidden bool, depth int) (string, bool) {
	if depth > maxWrapperChain {
		return strings.Join(words, " "), len(words) > 0
	}
	evalOnly := false
	var flagless map[string]bool
	for i, word := range words {
		name := strings.ToLower(commandWord(removeQuotes(word)))
		if evalOnly {
			if hidden && name == "eval" {
				if inner, ok := nestedLineAt(name, words[i+1:], depth); ok {
					return inner, true
				}
			}
			continue
		}
		if shell, rest, ok := shellAmong(name, words[i+1:]); ok {
			// nestedCommandLine's shell branch, with the fallback scan done once per set of value letters.
			if line, readable := shellLine(shell, rest); readable {
				return line, true
			}
			if named := namedLetters(shell); !foreignShells[shell] && !flagless[named] {
				if line, found := commandFlagLine(rest, false, named); found {
					return line, true
				}
				if flagless == nil {
					flagless = map[string]bool{}
				}
				flagless[named] = true
			}
			continue
		}
		if !commandFlagWrappers[name] && name != "watch" && name != "ssh" && !(hidden && name == "eval") {
			continue
		}
		if inner, ok := nestedLineAt(name, words[i+1:], depth); ok {
			return inner, true
		}
		evalOnly = commandFlagWrappers[name] || name == "ssh"
	}
	return "", false
}

// computedShellAmong reports whether one of the operands of a command that runs a command among its own operands (operandWrappers: `chroot "$root" $SHELL -c '…'`, `fakeroot $SHELL -c '…'`,
// `doas -u me $SHELL -c '…'`, `strace -o "$log" $SHELL -c '…'`) is a word the shell spells only at run time that may be a shell handed a command line that is not in this line. The words are what
// CommandOf hands back for such a command, wherever its own options and operands end, so every computed word counts (the shell may stand behind other computed words, as
// `chroot "$root" $SHELL -c '…'` has it), asked three ways:
//   - a command flag after it that takes a LINE (isCommandLine): quoted, glued or computed, and more than a `name=value` setting. A bare word after the flag is a value or a file
//     (`strace -o "$log" -c ls`), and a flag with nothing behind it but a redirection is a count or a compile. A bare one-word line is not stopped (`strace -o "$log" -c ls`), because it cannot be told from those by
//     shape, except behind `chroot` and `fakeroot`, whose grammar says which word is the command (commandStarts: `fakeroot $SHELL -c reboot`);
//   - an env `-S` after it, however it is spelled (`chroot / $e -S reboot`, `-$'S'`, `-iS`): a command that runs its operands has no other use for a computed word before it;
//   - a computed word where the flag stands (computedFlagBehind): `FLAG=-c; chroot / $SHELL $FLAG 'rm -rf x'`.
//
// No other command is asked, which is the scope: a command that runs none of its operands (`psql "$url" -c 'select 1'`, `kubectl exec "$pod" -c "$container" -- ls`,
// `grep "$pat" -c "$file"`, `sort "$f" -S "$size"`) takes `-c` and `-S` for something else, and a computed word before one is its own argument.
//
// KNOWN COST: behind one of these commands a computed word followed by `-c` and one quoted variable (`fakeroot ls "$x" -c "$y"`) is `$SHELL -c "$line"` as far as its shape says, and
// pauses. The write arm marks it Uncertain as well, so with the pause dial on the line waits for a person and with it off it is REFUSED (ruleHold: an effect nobody can read is not
// allowed when nobody can be asked).
func computedShellAmong(words []string) bool {
	if computedCommandTakesALine(words) {
		return true
	}
	for i, word := range words {
		if isWrapperOperand(word) || !computes(word) {
			continue
		}
		rest := words[i+1:]
		if hasSplitFlag(rest) || computedFlagBehind(words, i) || computedOptionOpens(rest) {
			return true
		}
		// A computed word may be a shell, and a shell takes its own options in the flag's cluster (`$SHELL -cx 'touch x'`, `-ceuo pipefail`), so any cluster with a `c` in it is read as the flag here, with a
		// line behind it that reads as one (isCommandLine) and no other word: that line is what keeps `tar -czf a.tgz dir` behind a computed word from reading as a shell's.
		at := commandFlagIn(rest, true)
		if at < 0 {
			continue
		}
		if line, ok := lineAfterFlag(rest, at); ok && isCommandLine(line) {
			return true
		}
	}
	return false
}

// commandStarts places the command behind the operand wrappers whose own options and operands are known (`chroot --userspec=U:G NEWROOT COMMAND`, `fakeroot -l LIB COMMAND`). Where the grammar
// says the command stands, a computed word is a computed command and not an option's value, so a command flag and ONE bare word after it is a line (`fakeroot $SHELL -c reboot`), which the shape
// rule of computedShellAmong cannot say anywhere else (`strace -o "$log" -c ls` has the same shape).
var commandStarts = map[string]wrapperGrammar{
	"chroot":   {longSwitches: []string{"skip-chdir", "help", "version"}, longValued: []string{"userspec", "groups"}, operands: 1},
	"fakeroot": {switches: "uhv", valued: "lfisb", longSwitches: []string{"unknown-is-real", "help", "version"}, longValued: []string{"lib", "faked", "fd-base"}},
}

// computedCommandTakesALine reports whether the words (the wrapper first) are a `chroot` or `fakeroot` whose command word is computed and is followed, past the shell's own options, by its command flag and a line, bare or not.
func computedCommandTakesALine(words []string) bool {
	if len(words) == 0 {
		return false
	}
	grammar, ok := commandStarts[strings.ToLower(commandWord(removeQuotes(words[0])))]
	if !ok {
		return false
	}
	command, ok := grammar.peel(words[1:])
	if !ok || len(command) < 2 || !computes(command[0]) {
		return false
	}
	// The flag may stand after the shell's own options (`$SHELL -x -c reboot`, `-o pipefail -c`, `--login -c`), which commandFlagIn steps over as lineAfterFlag does, and the shell's own options may be
	// glued to it (`-cx`, `-ceuo pipefail`): the command word is a shell here, so a `c` among option letters is its flag and not tar's `-czf`.
	rest := command[1:]
	at := commandFlagIn(rest, true)
	if at < 0 {
		return false
	}
	if _, ok = lineAfterFlag(rest, at); ok {
		return true
	}
	// A glob class may stand for an `o` or an `o`-less letter (`-[ox]c pipefail`), which moves where the line is: any word after the flag counts as one.
	return at+1 < len(rest)
}

// computedOptionOpens reports whether the options that open these words (up to the first word that is none, or a `--`) include one spelled with an expansion: `-$c`, `-$FLAG`, `-${x}`. Right
// after a computed word it may be `-c`, and the line behind it a shell's; a computed option has nothing else to be asked about, and pausing it costs little.
func computedOptionOpens(words []string) bool {
	for _, word := range words {
		text := removeQuotes(word)
		if text == "--" || text == "" || text[0] != '-' && text[0] != '+' {
			return false
		}
		if strings.ContainsAny(text, "$`") { // an expansion that is still one once the quoting is off (`$'-x'` is `-x`, which is no expansion)
			return true
		}
	}
	return false
}

// computedFlagBehind reports whether the computed word at words[i] stands where a shell's flag does: straight after a shell (`chroot / bash $FLAG 'rm -rf x'`) or after another computed word
// (`chroot / $SHELL $FLAG 'rm -rf x'`), the options of the shell between them stepped over (`$SHELL -x $FLAG 'rm -rf x'`), and ahead of a word that reads as a LINE (isCommandLine). `FLAG=-c`
// makes it `-c`, which nothing here can read. Behind an operand runner a computed word in that place has no other business there, and a shape this narrow leaves `fakeroot ls "$a" "$b"`
// and `chroot / ls "$a" 'b c'` alone.
func computedFlagBehind(words []string, i int) bool {
	if i == 0 || i+1 >= len(words) {
		return false
	}
	at := i - 1
	for at > 0 && strings.HasPrefix(removeQuotes(words[at]), "-") && !computes(words[at]) {
		at--
	}
	before := words[at]
	named := strings.ToLower(commandWord(removeQuotes(before)))
	if _, shell := shellNamed(named); !computes(before) && !shell && !commandFlagWrappers[named] {
		return false
	}
	return isCommandLine(words[i+1])
}

// isCommandLine reports whether the word a command flag takes reads as a command line rather than a value or a file: it holds whitespace, a shell operator or a substitution
// (`'a=`reboot`'` runs), or it is quoted, escaped or computed (`'ls'`, `"$line"`) and is not just a `name=value` setting (`-c "user.name=$n"`), which no shell runs.
func isCommandLine(word string) bool {
	if strings.ContainsAny(word, " \t\n;&|<>()`") {
		return true
	}
	if !strings.ContainsAny(word, "'\"`\\$") {
		return false
	}
	name, _, setting := strings.Cut(removeQuotes(word), "=")
	return !setting || name == "" || strings.Trim(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-") != ""
}

// isWrapperOperand reports whether a word is what a wrapper takes ahead of the command it runs: an option, a number or a duration (`5`, `1.5m`), or an assignment.
func isWrapperOperand(word string) bool {
	if word == "" || word[0] == '-' || strings.Contains(word, "=") {
		return true
	}
	digits := strings.TrimRight(word, "smhd")
	return strings.ContainsAny(digits, "0123456789") && strings.Trim(digits, "0123456789.") == ""
}
