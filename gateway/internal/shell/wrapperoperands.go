package shell

import (
	"slices"
	"strings"
)

// wrapperGrammar is how one wrapper's own words stand ahead of the command it runs: options, the value an option takes, and the operands it takes before the command
// (`timeout`'s duration, `taskset`'s mask). `peel` reads exactly that much, so the word after it is the real command and every question asked of a command is asked of it
// (`timeout 5 bash x.sh` is a shell handed a file; `timeout 30 grep -r bash .` is `grep`). The words are the shell's (quotes in one word stay in it, and are taken off before an option is
// read). A word the grammar cannot place with certainty stops the peel: an option or a missing operand it does not carry hands every word behind the wrapper back to be scanned, and
// an expansion the shell would split in two (`$T`, `$(…)`: `T='5 sh'` makes `timeout $T -c …` a shell) is handed back as the command word, which the computed-name rule stops.
type wrapperGrammar struct {
	// switches and valued are short option letters. A valued letter takes the rest of its cluster as its value (`-k5`) or else the next word (`-k 5`).
	switches, valued string
	// longSwitches and longValued are long option names, each also read as any prefix of its name. A valued one takes `=value` or the next word.
	longSwitches, longValued []string
	// number: `-5`, a dash and digits, is an option (`nice -5`).
	number bool
	// dash: a lone `-` is an option (`env -`, the old `-i`).
	dash bool
	// operands are the words the wrapper takes after its options and before the command. duration: the first of them must be a duration.
	operands int
	duration bool
	// plain: the wrapper is also a command with options of its own (`busybox --list`), so where the peel stops it is read as that command with its words as arguments
	// (CommandOf), not handed back to be scanned.
	plain bool
}

// wrapperGrammars is read by CommandOf. `sudo` has its own table (sudo.go). A wrapper left out (`nohup`, `time`, `xargs`, `doas`, `nsenter`, `unshare`, `systemd-run`) peels only
// when the word after it is plain, and hands back every word when it is not.
var wrapperGrammars = map[string]wrapperGrammar{
	"timeout":  timeoutGrammar,
	"gtimeout": timeoutGrammar,
	"nice":     {valued: "n", longValued: []string{"adjustment"}, number: true},
	// `env -S STRING` and `--split-string=STRING` are NOT in this grammar. env splits the string itself, reads the words as options again, ends it at a `#` word and at `\c`, and breaks
	// a word at an unquoted `\_`; each rule found another way past a reader of it. The peel stops at the option and holdsSplitString holds the line on both rails: a plain
	// `env -S 'FOO=1 ls'` pauses too, which is the accepted cost.
	"env":    {switches: "i0v", valued: "uC", longSwitches: []string{"ignore-environment", "null", "debug"}, longValued: []string{"unset", "chdir"}, dash: true},
	"stdbuf": {valued: "ioe", longValued: []string{"input", "output", "error"}},
	// `ionice -p PID` and `-P`, `-u` act on a process that already runs; no command follows, so they stop the peel.
	"ionice": {switches: "t", valued: "cn", longSwitches: []string{"ignore"}, longValued: []string{"class", "classdata"}},
	// `taskset -p` reads a pid, not a command: only the mask or list form peels.
	"taskset": {switches: "ac", longSwitches: []string{"cpu-list", "all-tasks"}, operands: 1},
	"setsid":  {switches: "cfw", longSwitches: []string{"ctty", "fork", "wait"}},
	// `busybox APPLET args` runs the applet as a command, so a computed applet is a computed command.
	"busybox": {plain: true},
}

var timeoutGrammar = wrapperGrammar{
	switches: "fpv", valued: "ks", longSwitches: []string{"foreground", "preserve-status", "verbose"}, longValued: []string{"kill-after", "signal"}, operands: 1, duration: true,
}

// peel returns the words from the command on, and false when a word of the wrapper's own is one the grammar does not carry or is missing.
func (g wrapperGrammar) peel(args []string) ([]string, bool) {
	i := 0
options:
	for ; i < len(args); i++ {
		if splits(args[i]) {
			return args[i:], true
		}
		arg := removeQuotes(args[i])
		takes := false // the next word is the value of this option
		switch {
		case arg == "--":
			i++
			break options
		case arg == "-" && g.dash:
		case !strings.HasPrefix(arg, "-") || arg == "-":
			break options
		case strings.HasPrefix(arg, "--"):
			name, _, hasValue := strings.Cut(arg[2:], "=")
			switch {
			case hasPrefixOf(g.longValued, name):
				takes = !hasValue
			case !hasPrefixOf(g.longSwitches, name):
				return nil, false
			}
		default:
			letter, glued, ok := g.cluster(arg[1:])
			switch {
			case !ok:
				return nil, false
			case letter != 0 && glued == "":
				takes = true
			}
		}
		if takes {
			if i++; i >= len(args) {
				return nil, false
			}
			if splits(args[i]) {
				return args[i:], true
			}
		}
	}
	args = args[i:]
	for n := 0; n < g.operands; n++ {
		switch {
		case len(args) == 0:
			return nil, false
		case splits(args[0]):
			return args, true
		case n == 0 && g.duration && !isDuration(args[0]):
			return nil, false
		}
		args = args[1:]
	}
	return args, true
}

// cluster reads one short-option word (without its dash): ok is false for a letter the grammar does not know. letter is the valued option the cluster ends in, 0 when it holds
// none, and glued the value written on to it; with no glued value the next word is the value.
func (g wrapperGrammar) cluster(letters string) (letter rune, glued string, ok bool) {
	if g.number && strings.Trim(letters, "0123456789") == "" {
		return 0, "", true
	}
	for at, r := range letters {
		switch {
		case strings.ContainsRune(g.switches, r):
		case strings.ContainsRune(g.valued, r):
			return r, letters[at+1:], true
		default:
			return 0, "", false
		}
	}
	return 0, "", true
}

// holdsSplitString reports whether a command's words hold an `env` followed, later in the words, by a `-S` in any spelling: `-S'…'`, `-S …`, a cluster ending in it (`-iS`), `--split-string`
// or a prefix of it. The `env` is any word that spells it once its quoting is taken off (`ENV`, `/usr/bin/env`, `'env'`, `e'n'v`, `e\nv`), wherever it stands: first, after a wrapper whose own options this package does not read (`sudo -p prompt
// env -S …`, `xargs -n1 env -S …`, `nsenter …`) or behind a command it does not peel (`chroot / env -S …`). The line is held: env splits the string itself, ends it at `#` and `\c`, and reads it as
// options again, so no reading of it here is one to trust. A `-S` with no `env` before it is another command's (`tar -S x`, `sudo -S ls`). A word the shell computes (`$e`, `$(command -v env)`) is not
// read here: behind a command that runs its operands a computed word in front of a `-S` is stopped for (computedShellAmong).
func holdsSplitString(words []string) bool {
	for i, word := range words {
		if strings.ToLower(commandWord(removeQuotes(word))) != "env" {
			continue
		}
		if hasSplitFlag(words[i+1:]) {
			return true
		}
	}
	return false
}

// hasSplitFlag reports whether any of these words spells env's `-S` or `--split-string`.
func hasSplitFlag(words []string) bool {
	return slices.ContainsFunc(words, isSplitFlag)
}

// isSplitFlag reports whether a word spells env's `-S` or `--split-string`.
func isSplitFlag(word string) bool {
	arg := removeQuotes(word)
	if long, ok := strings.CutPrefix(arg, "--"); ok {
		name, _, _ := strings.Cut(long, "=")
		return name != "" && strings.HasPrefix("split-string", name)
	}
	if !strings.HasPrefix(arg, "-") {
		return false
	}
	for _, r := range arg[1:] {
		if r == 'S' {
			return true
		}
		if !strings.ContainsRune("i0v", r) { // a letter env has no `S` after (`-uFOO_S` is a value, `-DX_S` is not env's)
			break
		}
	}
	return false
}

// hasPrefixOf reports whether name is a prefix of one of the long options. getopt refuses a prefix that fits two (`env --i`); this takes it, which only reads more.
func hasPrefixOf(longs []string, name string) bool {
	for _, long := range longs {
		if name != "" && strings.HasPrefix(long, name) {
			return true
		}
	}
	return false
}

// isDuration reports whether a word is what `timeout` takes for its time: a number with an optional unit (`5`, `1.5m`, `2h`), or one double-quoted expansion (`"$T"`), which is a
// duration or a refusal and runs nothing either way. An expansion outside quotes never reaches here (splits).
func isDuration(word string) bool {
	if computes(word) {
		return true
	}
	word = strings.Trim(word, `"'`)
	digits := strings.TrimRight(word, "smhd")
	return digits != "" && strings.Trim(digits, "0123456789.") == "" && strings.ContainsAny(digits, "0123456789")
}
