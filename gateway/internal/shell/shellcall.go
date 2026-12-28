package shell

import (
	"regexp"
	"slices"
	"strings"
)

// A SHELL'S OWN OPTIONS, READ BY ONE CLOSED GRAMMAR. Both readers ask readShellCall where a shell's `-c` line is, so they cannot disagree about it, and a word this grammar does not
// model makes the call one neither reader vouches for: the spelling reader reports no line (a program not on the line, so it pauses), the strict reader asks and still reads every word
// that could be the line. The set is small on purpose. Every spelling a shell also takes and this does not (`-rcfile x`, `--rcfile x`, `+c`, `-O`, `--emulate sh`, `-x$EMPTY`, `-$X`) is an
// unknown option, never a guess about which word the shell runs. Add an option here only with a test that the line still reads.

// shellGrammar is one shell's modelled options: single letters that take nothing, letters that take the next word (`-o pipefail`), and long switches spelled exactly.
type shellGrammar struct {
	switches, named string
	long            []string
}

// bash also takes `-O NAME` (a shopt name) and `--login`, `--noprofile`, `--norc`; zsh takes `--login`, and its `-O` is a switch this does not model.
// posixGrammar is what every sh-family shell here is read with: `-c`, `-e`, `-u`, `-x`, `-v`, `-f`, `-l`, `-i`, `-E`, `-a` and `-o NAME`, alone or clustered (`-lc`, `-lic`,
// `-Eeuo pipefail`), and `--` or `-`. A letter that takes a name is the last of its word, or the call is not read (`-oexec`).
var posixGrammar = shellGrammar{switches: "ceuxvfliEa", named: "o"}

// shellGrammars are the shells whose `-c` line is sh syntax this package reads, by the name the shell runs.
var shellGrammars = map[string]shellGrammar{
	"sh": posixGrammar, "bash": {switches: posixGrammar.switches, named: "oO", long: []string{"--login", "--noprofile", "--norc"}}, "rbash": posixGrammar, "dash": posixGrammar,
	"zsh": {switches: posixGrammar.switches, named: "o", long: []string{"--login"}}, "ksh": posixGrammar, "ksh93": posixGrammar, "mksh": posixGrammar, "yash": posixGrammar, "ash": posixGrammar, "hush": posixGrammar,
	// The other Bourne-family shells a system may carry under their own name: OpenBSD's ksh ported (`oksh`, `loksh`), the public-domain and MirBSD kshs, Debian's policy shell,
	// Oils' bash-compatible `osh`, Schily's Bourne shell and the stand-alone shell.
	"oksh": posixGrammar, "loksh": posixGrammar, "pdksh": posixGrammar, "lksh": posixGrammar, "posh": posixGrammar, "osh": posixGrammar, "bosh": posixGrammar, "sash": posixGrammar,
}

// foreignShells take a command line in a language that is not sh (csh's history and quoting, fish, PowerShell, Nushell): this package cannot read it, so the call never reads as clear.
var foreignShells = map[string]bool{"csh": true, "tcsh": true, "fish": true, "pwsh": true, "powershell": true, "nu": true, "xonsh": true, "elvish": true, "rc": true, "es": true, "ysh": true, "ion": true, "murex": true}

// shellVersion is a release glued to a shell's name, as a distribution or a build installs it side by side (`bash5`, `bash-5.2`, `zsh-5.9`, `ksh2020`, `bash.exe`).
var shellVersion = regexp.MustCompile(`^([a-z]+?)(?:[-_.]?v?[0-9][0-9a-z._-]*)?(?:\.exe)?$`)

// notShells are the names ending in `sh` that are no shell, so the open-family rule of shellOf leaves them to their own readers.
var notShells = map[string]bool{"ssh": true, "autossh": true, "mosh": true, "hash": true, "flash": true, "crash": true, "push": true, "publish": true, "refresh": true, "finish": true, "wash": true, "mesh": true,
	"virsh": true, "mysqlsh": true, "mongosh": true, "trash": true, "clash": true, "stash": true, "slash": true, "splash": true, "smash": true, "gnash": true, "leash": true, "fresh": true}

// shellBuildSuffixes are the endings a distribution gives a shell's other build: Debian's static shells (`bash-static`, `dash-static`, `mksh-static`) and the diverted original (`sh.distrib`).
var shellBuildSuffixes = []string{"-static", ".distrib"}

// shellNamed is the shell a command word names: a shell this package lists, or one with a release glued to its name (shellVersion). A name the shell would run as another program
// (`bash5` is not `bash` to PATH) still runs a shell, which is what the rails ask.
func shellNamed(name string) (string, bool) {
	name = strings.ToLower(name)
	for _, suffix := range shellBuildSuffixes {
		if base, cut := strings.CutSuffix(name, suffix); cut && base != "" {
			name = base
			break
		}
	}
	if nestedShells[name] {
		return name, true
	}
	if m := shellVersion.FindStringSubmatch(name); m != nil && nestedShells[m[1]] {
		return m[1], true
	}
	return name, false
}

// unlistedShellCall reports whether a word that no list names reads as a shell given a command line: a name ending in `sh` (the shells' own naming, open-ended: a build, a fork, a renamed
// copy) or a name with a dot in it (`evil.sh`, `x.py`: a script, which may be a shell under any name PATH holds) with a command flag among its options. Its grammar is not modelled, so
// neither reader vouches for the line, and the line is still read for what it names. The cost is an ask for a script's own `-c` (`build.sh -c config`).
//
// leads says the name is the command itself, so it runs whatever its words: a command flag anywhere before a `--` makes it a shell call (commandFlagAnywhere), since its options are not
// modelled and bash passes over a lone `+` (`mysh + -c …`), and so does a word the shell computes (`.x.py "$@"`), which may be one. A name among another command's words is a program only when its options read as a shell's do (commandFlagIn).
func unlistedShellCall(name string, args []string, leads bool) bool {
	base := name[strings.LastIndex(name, "/")+1:]
	switch {
	case strings.HasSuffix(base, "sh") && len(base) > 2 && !strings.Contains(base, "."):
		if notShells[base] {
			return false
		}
	// A dotted name is a program only by the shape of a file name (`evil.sh`, `./x.py`, a hidden `.x.py` or `.evil`, `_x.py`, `x~.sh`; not `.`, `..`, `{}.bak` or `*.go`). Its command
	// flag may follow other options, alone or in a cluster (`evil.sh -e -c …`, `-ec`), as a shell's does.
	case !dottedFile(name, base, leads):
		return false
	}
	return commandFlagIn(args, true) >= 0 || leads && (commandFlagAnywhere(args) || slices.ContainsFunc(args, computes))
}

// commandFlagAnywhere reports whether a word before the first `--` is a command flag however it stands: `-c`, a short cluster holding a `c` (`-ec`, `-xc`, `+c`) or `--command`, behind
// a lone `+`, an operand or an option that takes a value (`mysh + -c …`, `evil.sh x -c …`, `evil.sh +o posix -c …`).
func commandFlagAnywhere(args []string) bool {
	for _, arg := range args {
		if !strings.ContainsAny(arg, "c-$\\*?[") {
			continue // no flag letter, no dash and nothing that could spell either
		}
		word := flagSpellingIn(arg, true)
		if word == "--" {
			return false
		}
		if isLongCommandFlag(word) {
			return true
		}
		if len(word) < 2 || word[0] != '-' && word[0] != '+' || word[1] == '-' {
			continue
		}
		letters := 1
		for letters < len(word) && (word[letters]|0x20 >= 'a' && word[letters]|0x20 <= 'z' || word[letters] >= '0' && word[letters] <= '9') {
			letters++
		}
		if clusterHoldsFlag(word[1:letters], true) {
			return true
		}
	}
	return false
}

// dottedFile reports whether a name is shaped as a file with a dot in its last part (base). A file name's characters are open-ended (`x~.sh`, `..x.sh`, `x#y.sh`, `+x.sh`, `é.sh`, `x.`),
// so only what no plain file name holds is left out: a part that is only dots (`.`, `..`), a glob or a brace (`*.go`, `{}.bak`), an `=` (an assignment or an option's value), an
// expansion, quoting, and among another command's words an option (`-o`, `--out=a.b`).
func dottedFile(name, base string, leads bool) bool {
	if !strings.Contains(base, ".") || strings.Trim(base, ".") == "" || strings.ContainsAny(name, "*?[]{}=$`'\"\\") {
		return false
	}
	return leads || !strings.HasPrefix(name, "-")
}

// busyboxShells are the shell applets of a multi-call binary: `busybox sh -c LINE` is `sh -c LINE`.
var busyboxShells = map[string]bool{"sh": true, "ash": true, "hush": true}

// shellOf reports whether a command is a shell, and which, with the words its options start at: `bash …`, `/bin/zsh …`, and `busybox sh …`. The name is the command itself; shellAmong
// asks the same of a word among another command's words.
func shellOf(name string, args []string) (string, []string, bool) {
	return shellAt(name, args, true)
}

// shellAmong is shellOf for a word among a command's words, which is a program only when an unlisted name's options read as a shell's (unlistedShellCall).
func shellAmong(name string, args []string) (string, []string, bool) {
	return shellAt(name, args, false)
}

// shellAt is shellOf and shellAmong; leads says the name is the command itself.
func shellAt(name string, args []string, leads bool) (string, []string, bool) {
	name = strings.ToLower(name)
	if name == "busybox" && len(args) > 0 {
		if applet := strings.ToLower(commandWord(removeQuotes(args[0]))); busyboxShells[applet] {
			return applet, args[1:], true
		}
	}
	if shell, ok := shellNamed(name); ok {
		return shell, args, true
	}
	return name, args, unlistedShellCall(name, args, leads)
}

// isShell is shellOf's answer alone.
func isShell(name string, args []string) bool {
	_, _, ok := shellOf(name, args)
	return ok
}

// shellArg is one word after a shell's name as the grammar needs it: lead is the literal text the shell sees before any expansion in the word (all of it for a literal), computed says the
// line builds part of it (an expansion, a glob, a backslash), so what it comes to is not known.
type shellArg struct {
	lead     string
	computed bool
}

// shellCall is what the grammar read: read, every word up to the line is a modelled option (bad is the first that is not); hasC, `-c` was given; line, the index of the word the shell runs
// as its line, or -1.
type shellCall struct {
	read, hasC bool
	bad, line  int
}

// readShellCall reads a shell's words by its grammar. The line is the first operand once every option is read (bash and zsh alike: `-c -x LINE`, `-ceuo pipefail LINE`, `-c -- LINE`). A
// word the line builds may come to an option, so it is the line only when it is the last word and `-c` was given (`bash -c "$line"`); a word that opens with a literal letter is an operand
// whatever follows (`bash -c "echo $x" name`). A shell this does not model, or a foreign one, reads nothing.
func readShellCall(name string, args []shellArg) shellCall {
	return readShellCallOf(name, len(args), func(k int) shellArg { return args[k] })
}

// readShellCallOf is readShellCall over n words given one at a time: the grammar stops at the first operand, so the words after it are never read (shellLine asks it once per shell among
// a command's words, and reading every word behind each was quadratic).
func readShellCallOf(name string, n int, arg func(int) shellArg) shellCall {
	call := shellCall{read: true, bad: -1, line: -1}
	g, ok := shellGrammars[name]
	if !ok {
		call.read, call.bad = false, 0
		return call
	}
	fail := func(k int) shellCall { call.read, call.bad, call.line = false, k, -1; return call }
	for k := 0; k < n; k++ {
		a := arg(k)
		switch {
		case a.computed && a.lead == "":
			if call.hasC && k == n-1 {
				call.line = k
				return call
			}
			return fail(k)
		case a.lead == "--" && !a.computed, a.lead == "-" && !a.computed:
			if call.hasC && k+1 < n {
				call.line = k + 1
			}
			return call
		case a.lead == "" || a.lead[0] != '-' && a.lead[0] != '+':
			if call.hasC {
				call.line = k
			}
			return call
		case a.computed, a.lead[0] == '+', len(a.lead) < 2:
			return fail(k)
		case strings.HasPrefix(a.lead, "--"):
			if !slices.Contains(g.long, a.lead) {
				return fail(k)
			}
		default:
			owed := 0
			for at, r := range a.lead[1:] {
				switch {
				case r == 'c':
					call.hasC = true
				case strings.ContainsRune(g.named, r):
					if at != len(a.lead)-2 {
						return fail(k) // zsh and ksh take the rest of the word as the name (`-oexec`); bash takes the next word. Only a last letter reads alike.
					}
					owed++
				case !strings.ContainsRune(g.switches, r):
					return fail(k)
				}
			}
			for ; owed > 0; owed-- {
				if k+1 >= n {
					return call
				}
				k++
				if arg(k).computed {
					return fail(k) // `-o $X` may split into a name and an option
				}
			}
		}
	}
	return call
}

// shellArgsOf is the spelling reader's words as the grammar reads them.
func shellArgsOf(words []string) []shellArg {
	out := make([]shellArg, len(words))
	for i, word := range words {
		out[i].lead, out[i].computed = literalHead(word)
	}
	return out
}

// literalHead is the text a word comes to with its quotes off, up to the first part the shell computes: a `$` (outside single quotes, `$'…'` included), a backtick, a backslash, and an
// unquoted glob, brace or leading tilde. computed says there was one.
func literalHead(word string) (string, bool) {
	var b strings.Builder
	quote := byte(0)
	for i := 0; i < len(word); i++ {
		c := word[i]
		switch {
		case quote == '\'':
			if c == '\'' {
				quote = 0
			} else {
				b.WriteByte(c)
			}
		case c == '$' || c == '`' || c == '\\':
			return b.String(), true
		case quote == '"':
			if c == '"' {
				quote = 0
			} else {
				b.WriteByte(c)
			}
		case c == '\'' || c == '"':
			quote = c
		case strings.IndexByte("*?[{", c) >= 0 || c == '~' && i == 0:
			return b.String(), true
		default:
			b.WriteByte(c)
		}
	}
	return b.String(), false
}

// shellLine is the line a shell given these words runs, for the spelling reader: the line and the words after it (its `$0` and arguments, read too, so the classifier examines a little more
// than will run), and whether there is one this package can read. False for a word the grammar does not model, for no `-c`, and for a foreign shell.
func shellLine(name string, args []string) (string, bool) {
	call := readShellCallOf(name, len(args), func(k int) shellArg {
		lead, computed := literalHead(args[k])
		return shellArg{lead: lead, computed: computed}
	})
	if !call.read || !call.hasC || call.line < 0 {
		return "", false
	}
	return lineOf(args[call.line:]), true
}

// hidesAnUnreadShell reports whether a shell stands among a command's words (`docker exec c bash +c 'ls'`, `ssh h zsh -cO '…'`, `entr fish -c '…'`) with an option word the grammar does not
// model, or is a foreign shell, and a word after it reads as a command line (isCommandLine). A shell named as a plain argument (`grep bash -n f`, `apt install fish`) has no such word.
//
// Each word is read once (shellArgsOf, isCommandLine) for every shell among them, not once per shell before it: a line of shell names (`xargs bash-5.2 bash-5.2 … -c ls`) was quadratic.
func hidesAnUnreadShell(words []string) bool {
	var all []shellArg
	lineFrom := -1 // the last word that reads as a command line, so a shell before it has one behind it
	for i := len(words) - 1; i >= 0 && lineFrom < 0; i-- {
		if isCommandLine(words[i]) {
			lineFrom = i
		}
	}
	for i, word := range words {
		if i >= lineFrom {
			return false
		}
		shell, rest, ok := shellAmong(commandWord(removeQuotes(word)), words[i+1:])
		if !ok || describesItself(rest) {
			continue
		}
		if all == nil {
			all = shellArgsOf(words)
		}
		// shellOf hands back the words after the name, or after a busybox applet: the same tail of words either way.
		if call := readShellCall(shell, all[len(words)-len(rest):]); call.read {
			continue
		}
		return true
	}
	return false
}
