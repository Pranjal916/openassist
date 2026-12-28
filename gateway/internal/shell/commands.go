package shell

import (
	"slices"
	"strings"
	"unicode"
)

// CommandOf returns the command word of a command line's first simple command and its remaining arguments, with the path stripped and any wrappers peeled, plus whether
// the word that resolved to it was itself an unreadable program PATH rather than a bare name (see isUnreadableProgramPath). `("", nil, false)` when the line runs
// nothing or cannot be read. Redirections are no words of the command: the parser keeps them apart, and the arguments carry none.
func CommandOf(line string) (string, []string, bool) {
	segments, why := readSegments(line, 0)
	if why != "" || len(segments) == 0 {
		return "", nil, false
	}
	return commandOf(segments[0])
}

// commandOf is CommandOf for one segment.
func commandOf(seg *segment) (name string, args []string, isPath bool) {
	words := seg.words
	for len(words) > 0 {
		head := words[0]
		// A leading `FOO=bar` is an environment assignment, not the command. An option with a value (`--signal=$SIG`) is not a name that can be assigned.
		if eq := strings.Index(head, "="); eq > 0 && head[0] != '-' && !strings.ContainsAny(head[:eq], "/ ") {
			words = words[1:]
			continue
		}
		// A leading `--` is what `time -p --` leaves in front of the command, and no command has the name.
		if head == "--" {
			words = words[1:]
			continue
		}
		// A leading backslash suppresses alias lookup and runs the command itself, so
		// `\rm -rf x` is an `rm`. Stripped before the path, since `\/bin/rm` is legal too.
		name := commandWord(head)
		if shellKeywords[name] {
			words = words[1:]
			continue
		}
		// A wrapper is matched folded, as IsIrreversible folds a command name: `SUDO` opens `sudo` on a case-insensitive filesystem. A wrapper named by a path is the program
		// that path names, which a room may have written (`./nice ls`), so it is never peeled; it falls to the return below, which says it is a path.
		wrapper, byPath := strings.ToLower(name), isUnreadableProgramPath(head)
		if g, ok := wrapperGrammars[wrapper]; ok && !byPath {
			if peeled, ok := g.peel(words[1:]); ok {
				words = peeled
				continue
			}
			if operandWrappers[wrapper] {
				return wrapperUnresolved, words, false
			}
			if g.plain {
				return name, words[1:], false
			}
			// `env -S` hands back its own word as well: the string it splits is not read (holdsSplitString).
			if wrapper == "env" && holdsSplitString(words) {
				return wrapperUnresolved, words, false
			}
			return wrapperUnresolved, words[1:], false
		}
		if operandWrappers[wrapper] {
			return wrapperUnresolved, words, byPath
		}
		if shellWrappers[wrapper] && !byPath {
			// A wrapper's own options hide the command behind it. `nice rm -rf x` peels cleanly,
			// but `xargs -n1 rm`, `systemd-run --user rm x` and `nohup -x rm x` put a flag where the
			// command word should be, so it would read as `-n1`, `--user` or `-x`, on no list, and
			// every one of them would run unpaused. The wrappers with a grammar (wrapperGrammars)
			// are peeled to their command; for the rest how many words an option consumes is
			// per-tool knowledge this package does not carry, so the parser returns
			// wrapperUnresolved and the caller scans every remaining word: the same posture as the
			// depth bound and the computed name.
			rest := words[1:]
			// sudo is the one wrapper whose grammar is in its own file (peelSudo): `-u user` and
			// `-g group` are the common shape of a real invocation, so `sudo -u me ./x` reaches the
			// program-path rule exactly as `sudo ./x` does instead of falling to the per-word scan.
			// A sudo option peelSudo does not know falls back to wrapperUnresolved.
			if wrapper == "sudo" {
				if peeled, ok := peelSudo(rest); ok {
					words = peeled
					continue
				}
				return wrapperUnresolved, rest, false
			}
			if len(rest) > 0 && isWrapperOperand(rest[0]) {
				// Hand back every remaining word for the caller to match against the pattern list.
				// Refusing outright would pause an ordinary line (`sudo -A ls`, `xargs -n1 ls`;
				// TestScanningAWrappedSegmentDoesNotPauseOrdinaryWork). Scanning over-matches only
				// when an ARGUMENT is spelled like a dangerous command, which errs the safe way and is
				// rare.
				return wrapperUnresolved, rest, false
			}
			words = rest
			continue
		}
		return name, words[1:], byPath
	}
	return "", nil, false
}

// computedName reports whether a command word, as CommandOf leaves it, is not a plain name: it still holds an expansion, a quote or a backslash (a name the shell builds at
// run time), a glob (`*`, `?`, or a `[` closed by a `]`) or an extended glob (`@(rm)`, `+(r|m)`, `!(x)`: any `(`) that the shell replaces by the file it matches (`/bin/r[m]` runs
// `/bin/rm`, and so does `/bin/@(rm)` once `shopt -s extglob` is on, which a line can do itself). The lone `[` and `[[` are the test builtin and its keyword, which close no bracket.
func computedName(name string) bool {
	return strings.ContainsAny(name, "$\"'`\\*?(") || strings.Contains(name, "[") && strings.Contains(name, "]")
}

// fannedOut are commands that pause when a `find` runs them over what it finds, though not
// on their own: `chmod +x script.sh` in the workspace is an edit a person can see and undo.
// `mv`, `rm`, `shred`, `dd` and `truncate` need no entry: the policy's list names them.
var fannedOut = map[string]bool{"chmod": true, "chown": true, "chgrp": true}

// findActs reports whether a `find` invocation deletes or executes something this list
// stops, rather than searching. `unread` is heldFor's: without it only what the search would
// do counts, never an action whose code this parser cannot read.
//
// `-exec` is not irreversible by itself: pausing on `find … -exec ls -lh {} \;` showed the
// owner a reading of a directory as an action to authorise, while `find … | xargs ls -lh`
// never stopped. So what `-exec` runs is asked the questions the line's own commands are
// asked: the pattern list, a computed command word, inline source, a sourcing builtin, an
// edit in place. A nested `find` and a shell (whose program this parser cannot read) are
// unconditional, so nothing recurses and nothing can spin: the scan visits every word, so a
// nested find's own `-delete` and actions are asked here as the outer find's are.
func findActs(args []string, patterns bashPatterns, unread bool) bool {
	for i, raw := range args {
		a := removeQuotes(raw) // find reads the word with its quotes off: `find . "-delete"`
		if a == "-delete" {
			return true
		}
		if a != "-exec" && a != "-execdir" && a != "-ok" && a != "-okdir" {
			continue
		}
		if i+1 >= len(args) {
			// `-exec` with nothing after it: the line does not parse as a search, and
			// what it would run is not on it to read.
			if unread {
				return true
			}
			continue
		}
		// What `-exec` runs is a command like any other: a wrapper in front of it (`env`, `nice`, `timeout`) is peeled to the command behind it, and one that hides its command
		// (`env -S '…'`) is a command not read. Its words end where the action does (findActionEnd): what follows is find's own.
		name, rest, byPath := commandOf(&segment{words: args[i+1 : findActionEnd(args, i+1)]})
		run := strings.ToLower(name)
		// WHAT IT WOULD DO TO EVERY FILE IT FINDS: a command the list names, an edit in place, or a change that is one edit on one file and
		// not undone by hand across a tree (fannedOut). The basename is asked, so `-exec ./rm` is an rm here as `./rm` is in the main walk.
		if patterns.names(run, rest) || writesInPlace(run, rest) || fannedOut[run] || run == wrapperUnresolved && anyWordMatches(rest, patterns) {
			return true
		}
		if !unread {
			continue
		}
		switch {
		case run == "" || run == wrapperUnresolved || computedName(run):
			return true
		case holdsGitConfig(run, rest), runsOperandComputedShell(run, rest):
			return true
		case run == "find" || sourcingBuiltins[run] || isShell(run, rest):
			return true
		case takesInlineSource(run, rest) || runsAProgramNotOnTheLine(run, rest):
			return true
		case byPath:
			// `find … -exec ./run {} \;` names its program by path as the line's own commands do by
			// name: the same fact the main walk pauses on, asked of the word `-exec` runs.
			return true
		}
	}
	return false
}

// hidesAnIrreversibleShape asks the structural questions of every word behind a wrapper
// whose options hid the command word: inline source, a sourcing builtin, a `find` that
// deletes or executes, an edit in place. Each is irreversible by SHAPE, not name, so the
// pattern list cannot see one, and a wrapper in front does not make it safe. `unread` is
// heldFor's: without it a search or an edit counts, and a program this parser cannot read does not.
func hidesAnIrreversibleShape(words []string, patterns bashPatterns, unread bool) bool {
	for i, word := range words {
		name := strings.ToLower(commandWord(removeQuotes(word)))
		rest := words[i+1:]
		if name == "find" && findActs(rest, patterns, unread) || writesInPlace(name, rest) {
			return true
		}
		if unread && (sourcingBuiltins[name] || takesInlineSource(name, rest) || programNotOnTheLine(name, rest, false)) {
			return true
		}
	}
	return false
}

// runsAProgramNotOnTheLine reports whether a command word is a shell or an interpreter handed a program this parser cannot read. A nested shell's `-c` argument is a command line this package
// reads, so `sh -c 'ls'` does not pause; but `echo <base64> | base64 -d | sh`, `sh <<< '…'`, `cat script.sh | sh` and `bash deploy.sh` hand a shell a program that is NOT in the line, and
// `nestedCommandLine` reports nothing to examine. Nothing to examine is a reason to PAUSE, not to allow. A shell asked only to describe itself (`bash --version`) is told apart by
// `describesItself`, a closed list (`--version`, `-version`, `--help`) and not "the arguments are all flags", because `bash -x` alone still runs whatever is on stdin.
//
// An interpreter is the other half: `takesInlineSource` answers only for source ON the command line; a script file (`python3 x.py`), a module runner (`-m pkg`) or stdin (`python3 -`,
// `< x.py`, a bare `python3` at the end of a pipe) hands it code that is not in the line, with the same remedy. `interpreterDescribesItself` tells `python3 --version` from the program case.
// The word may also stand behind a wrapper that hid the command (hidesAnIrreversibleShape): `chroot / bash x.sh`, `flock lk bash x.sh` and `nsenter -t 1 python3 x.py` run the same programs.
func runsAProgramNotOnTheLine(name string, args []string) bool {
	return programNotOnTheLine(name, args, true)
}

// programNotOnTheLine is runsAProgramNotOnTheLine; leads says the name is the command itself (shellAt), not one of the words behind a wrapper that hid it, each of which is asked as a
// shell among them is (one scan of the words behind each, which was quadratic over every word).
func programNotOnTheLine(name string, args []string, leads bool) bool {
	if shell, rest, ok := shellAt(name, args, leads); ok {
		_, readable := shellLine(shell, rest)
		return !readable && !describesItself(rest)
	}
	return inlineInterpreters[name] && !interpreterDescribesItself(args)
}

// Command is one command a line would run: the name the shell would resolve, and the words
// after it.
type Command struct {
	Name string
	Args []string
}

// Commands returns every command a line would run (its own pipeline segments, the contents
// of each substitution, the argument of each nested shell) with the wrappers peeled.
//
// The second return is false when the line could not be read to the end: nesting past the
// bound, an unterminated quote, or a wrapper whose options hide the command word. A caller
// matching a pattern through Commands MUST use it, and the two directions use it
// oppositely: a ceiling may not admit a line it could not read, and a floor may not let one
// past. NamedBy scans for itself and treats only the first of the three causes as unread
// (see its doc).
func Commands(cmd string) ([]Command, bool) {
	segments, why := readSegments(cmd, 0)
	if why != "" {
		return nil, false
	}
	readable := true
	var out []Command
	for _, segment := range segments {
		name, args, _ := commandOf(segment)
		if name == "" {
			continue
		}
		// The redirections stay in the arguments a pattern is matched against, at the end: a ceiling admits a line only if it matches whole, and `ls > ~/.bashrc` is not `ls`.
		withRedirections := func(words []string) []string { return append(slices.Clone(words), segment.redirectionWords()...) }
		if name == wrapperUnresolved {
			// The command word is hidden behind the wrapper's options, so every word after it is a
			// CANDIDATE. All are reported, because a floor must still catch the one that matters,
			// and `readable` stays false so a ceiling admits none of it.
			readable = false
			for i, word := range args {
				out = append(out, Command{
					Name: strings.ToLower(commandWord(removeQuotes(word))), Args: withRedirections(args[i+1:])})
			}
			continue
		}
		out = append(out, Command{Name: strings.ToLower(name), Args: withRedirections(args)})
	}
	return out, readable
}

// unreadableWords is the words of a line the parser refused, as written: the line split on white space, each word also with the operator characters a redirection leaves on it
// (`>policy.json`) and its quotes taken off, and the line cut again at every character the shell reads as an operator or a quote (`;&|()<>$`, the backtick, `'` and `"`), so a name glued
// to one (`echo a&&curl x`, `2>/etc/policy.json`, `$(curl x`) stands as a word. It names no more than the shell would, and a word that is no path or no command name matches nothing.
func unreadableWords(cmd string) []string {
	var out []string
	for _, field := range strings.Fields(cmd) {
		out = append(out, field)
		if trimmed := strings.Trim(field, "<>&|;(){}`\"'"); trimmed != "" && trimmed != field {
			out = append(out, trimmed)
		}
	}
	out = append(out, strings.FieldsFunc(cmd, func(r rune) bool {
		return unicode.IsSpace(r) || r == 0 || strings.ContainsRune(";&|()<>$`'\"", r)
	})...)
	return out
}

// NamedBy reports whether any command on this line is one the pattern list NAMES.
//
// It is the pattern scan alone; `IsIrreversible` adds the structural questions (a computed
// command word, an interpreter taking inline source whatever the source says, a shell whose
// program is not on the line, a search that executes), which are irreversible whatever list
// you hand it. That is right for the attention rail and wrong for every other list:
// `IsIrreversible` over a list of network commands answers true for `python3 -c
// "print(1)"`, which opens no socket.
//
// A line the parser refused (nested past the bound, a carriage return, a syntax error) is read
// as written: a word of it that names a pattern names it, as NamesPath reads one. The caller's
// deny is a boundary, and a line whose contents are out of reach must not turn the deny of `curl`
// into the hold a tap satisfies. A line that names nothing is named by nothing, and falls
// through to the rules below, where the stopping lives. A command word hidden behind a wrapper's
// options is matched word by word (anyWordMatches), so a pattern they name still redirects.
func NamedBy(cmd string, patterns []string) bool {
	parsed := parseBashPatterns(patterns)
	if len(parsed.stops) == 0 && !parsed.redirection {
		return false
	}
	segments, why := readSegments(cmd, 0)
	if why != "" {
		// A line that cannot be read is read as written, as NamesPath reads one: any word of it that names a pattern stops it. A rail that answered "no" here would turn the deny of
		// `curl` into the hold of a line the parser refuses, which an owner's tap satisfies.
		return anyWordMatches(unreadableWords(cmd), parsed)
	}
	for _, segment := range segments {
		if parsed.redirection && len(segment.writeTargets()) > 0 {
			return true
		}
		name, args, _ := commandOf(segment)
		if name == "" {
			continue
		}
		name = strings.ToLower(name)
		if name == wrapperUnresolved {
			if anyWordMatches(args, parsed) {
				return true
			}
			continue
		}
		if parsed.names(name, args) {
			return true
		}
	}
	return false
}

// IsIrreversible decides whether a command line contains anything that cannot be
// undone, against the patterns from policy.json, or runs code this package cannot read.
//
// A pattern is matched against the command word, or against "command subcommand" when the
// pattern names two words (`git push`). The bare `>` entry keeps its meaning as "writes to a
// file" and is answered structurally.
func IsIrreversible(cmd string, patterns []string) bool {
	return heldFor(cmd, patterns, true)
}

// Destroys says whether a line IsIrreversible holds is held for what it would do (a command the list names, an edit in place, a search that
// deletes or runs one of those on what it finds, a write to a destination nobody can name, an archiver given options by its environment)
// rather than only for code this package cannot read (an interpreter given a file or a module, a program by path, a computed name, a line it
// cannot parse). WORDS ONLY: the card says "can't be undone" of the first and "runs code this machine can't read" of the second; whether the
// line pauses, and whether its tap asks for the password, is IsIrreversible's answer alone. A line held for both destroys.
func Destroys(cmd string, patterns []string) bool {
	return heldFor(cmd, patterns, false)
}

// heldFor is the one walk IsIrreversible and Destroys share, so the card's words cannot drift from the hold. `unread` counts code this
// package cannot read as a reason; without it such a reason does not end the walk, which goes on through the rest of the segment and the
// segments after it (`python3 x.py; rm -rf build` destroys). EACH REASON IS CLASSED WHERE IT IS WRITTEN: one guarded by `unread` is code
// this package cannot read, an unguarded one is what the line would do, and IsIrreversible's answer is the same either way.
func heldFor(cmd string, patterns []string, unread bool) bool {
	parsed := parseBashPatterns(patterns)
	segments, why := readSegments(cmd, 0)
	if why != "" {
		// A line the parser cannot read, or one past a bound: nothing here can say what it runs, so it pauses and the
		// command is shown to a human. What it would do is read word by word, as NamedBy reads such a line.
		return unread || anyWordMatches(unreadableWords(cmd), parsed)
	}
	built, sets := builtNames(segments), lineSetsOf(segments)
	if setsProgramOptions(segments) {
		return true // an archiver given options by its environment, which may delete what it reads (`--remove-files`, `zip -m`)
	}
	if setsCompressorOptions(segments) {
		parsed.reads = nil // a compressor's options from the environment: no read names the line
	}
	for _, segment := range segments {
		// An environment change that alters which code an ordinary program runs is checked against
		// the segment's own words, not CommandOf's result: a bare assignment (`PATH=/workspace x`,
		// `export BASH_ENV=./x`) names no command. Before the `name == ""` continue, because an
		// entirely-assignment segment resolves to no command (see changesDangerousEnv).
		if unread && changesDangerousEnv(segment) {
			return true
		}
		// A redirection writes whatever the command is, or when there is none: `> out` and `{ ls; } > out` truncate or create a file, and the bare `>` entry of the policy list answers
		// that structurally. A destination the gateway cannot resolve stops for a human too (an unset variable, `~otheruser`, a command substitution could name a brain note or
		// this gateway's own policy), the destination twin of the computed command word below.
		for _, target := range segment.writeTargets() {
			if parsed.redirection || isComputedTarget(target) {
				return true
			}
		}
		// A find a feeder runs takes words from its input, a function the line defines runs in place of a command it names, and `enable -f` loads a shared object (shadowing.go).
		if unread && (fedFind(segment.words) || callsALineFunction(segment)) {
			return true
		}
		if name, args, _ := commandOf(segment); unread && (loadsABuiltin(name, args, segment.words) || strings.ToLower(name) == "find" && findArgsComputed(args, sets)) {
			return true
		}
		// xargs with a replacement string handing each input line to a shell (runners.go): read on the segment's own words, since the
		// wrapper is peeled before the command word is known.
		for i, w := range segment.words {
			if unread && strings.ToLower(commandWord(removeQuotes(w))) == "xargs" && xargsFeedsAShell("xargs", segment.words[i+1:]) {
				return true
			}
		}
		name, args, isPath := commandOf(segment)
		if name == "" {
			continue
		}
		// `env -S` hides a command line in a string env splits itself, and an `env` behind a command this package does not peel (`sudo -p prompt env -S …`, `xargs -n1 env -S …`, `chroot / env -S …`) is
		// as unreadable as one in front.
		if unread && holdsSplitString(append([]string{name}, args...)) {
			return true
		}
		// A git whose configuration names a command to run (`git -c alias.x='!…' x`, `-c core.sshCommand=…`): see gitconfig.go.
		if unread && (holdsGitConfig(name, args) || gitWordIsBuilt(name, args, built)) {
			return true
		}
		// A program named by a path is code this parser cannot read, like a shell or interpreter
		// handed a script file (both below). `./x`, `x/y`, `~/x` and an absolute path outside the
		// system program directories can each be a file the room itself just wrote: `Write` the
		// script, `chmod +x` it (fanned-out, not irreversible by itself), run it by path. isPath
		// comes from the RAW word, before CommandOf strips it to a basename, so this fires ahead of
		// every check below that sees only the basename.
		if unread && isPath {
			return true
		}
		// Fold case before any comparison below. CommandOf returns the word verbatim and every
		// comparison after it is `==`, so the pattern list would be case-sensitive on macOS's
		// case-INSENSITIVE filesystem: `/usr/bin/Curl` opens `/usr/bin/curl`, as do `RM`, `SSH` and
		// `Python3`, and one shifted key would turn every irreversible-command pause into a no-op.
		// Folded here, not inside CommandOf, because that function also finds nested command lines
		// and redirection targets, which need the verbatim word. A versioned interpreter is the interpreter (runners.go).
		name = interpreterName(strings.ToLower(name))

		// A wrapper whose options hide the command behind it: match the pattern list against every
		// word of the segment instead of against one command word.
		if name == wrapperUnresolved {
			// A wrapper is not what makes a command safe. The checks below are about the SEGMENT,
			// not the command word (the computed redirect target, the unreadable nested shell, the
			// inline interpreter, the in-place edit, the bare `>` pattern), so a match here returns
			// and a non-match falls through to them; a `continue` would let one prefix turn a
			// refusal into an allow.
			if anyWordMatches(args, parsed) || hidesAnIrreversibleShape(args, parsed, unread) {
				return true
			}
			if _, hidden, _ := parallelLines(args); unread && (hidden || computedShellAmong(args)) {
				return true
			}
		} else if unread && runsOperandComputedShell(name, args) {
			// A command that hands its operands on as a command (`ssh host $SHELL -c '…'`, `docker exec c $SHELL -c '…'`): see operandrunners.go.
			return true
		}

		// A command word that is not a name. `X=rm; $X -rf ~/notes` reaches this loop with a
		// command word of `$X`; so do `r""m`, `c\url` and `${HOME:0:0}rm`, which the shell
		// reassembles into a name this parser never sees. CommandOf has already peeled the leading
		// backslash (alias suppression) and the quotes around a whole word, both ordinary and both
		// leaving a plain name, so a `$`, quote, backtick or interior backslash still present is a
		// name being COMPUTED, and a computed name cannot be checked by name. The cost is a pause
		// on a file genuinely named `foo'bar`; the alternative is that four characters bypass every
		// pattern in the policy. A glob is as computed as a quote: `/bin/r[m] -rf y` runs `/bin/rm`.
		if unread && computedName(name) {
			return true
		}

		// The same for a file-writer's destination.
		if fileWriters[name] || writesInPlace(name, args) {
			for _, arg := range writerOperands(name, args) {
				if isComputedTarget(arg) {
					return true
				}
			}
		}

		if unread && sourcingBuiltins[name] {
			return true
		}

		// Inline source: arbitrary code, so arbitrary consequence.
		if unread && takesInlineSource(name, args) {
			return true
		}
		// An awk program that runs a command or writes a file (awkruns.go).
		if unread && runsAnAwkProgram(name, args) {
			return true
		}
		// `uv run python …`, `uv run x.py`, `uvx tool` (runners.go).
		if unread && uvRunsAProgram(name, args) {
			return true
		}
		// A shell or an interpreter handed a program this parser cannot read (runsAProgramNotOnTheLine), or a shell whose options it does not model behind another command (hidesAnUnreadShell).
		if unread && (runsAProgramNotOnTheLine(name, args) || !findOnlyReads(segment.words) && hidesAnUnreadShell(args)) {
			return true
		}
		// `find … -delete` deletes, and `find … -exec` runs whatever it names.
		if name == "find" && findActs(args, parsed, unread) {
			return true
		}
		// An edit in place has no road back; without the flag these only print.
		if writesInPlace(name, args) {
			return true
		}

		if parsed.names(name, args) {
			return true
		}
	}
	return false
}

// names asks the whole list about one invocation: the reads first, because a read named as
// an exception is the answer for the command it names.
func (p bashPatterns) names(name string, args []string) bool {
	for _, form := range p.reads {
		if form.namesRead(name, args) {
			return false
		}
	}
	for _, form := range p.stops {
		if form.matches(name, args) {
			return true
		}
	}
	return false
}
