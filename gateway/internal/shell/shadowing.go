package shell

import (
	"regexp"
	"slices"
	"strings"
)

// THREE WAYS A LINE RUNS SOMETHING ITS WORDS DO NOT SHOW.
//
// A find run by a feeder (xargs, parallel) is given more words than the line holds: its input, a list file, or parallel's `:::` arguments, each appended to find's own. One of them may be
// `-delete` or `-exec sh -c '…' ;`, so what the find does is not on the line (`echo -delete | xargs find a -exec ls {} \;`), and the line asks.
//
// `enable -f FILE NAME` loads a shared object into the running bash as a builtin, as ksh's `builtin -f` and zsh's `zmodload` load theirs: code the line does not show runs in this
// shell, and the line asks. A find whose words the shell computes into several (`$(…)`, `"$@"`, an array) may be given a primary the line does not show, and asks too.
//
// A function the line defines runs in place of the command of its name, so a later `find` or `git` on the same line is not the program this reader reads it as (`find() { …; }; find a.d -exec
// ls {} \;`): a segment that names a function the line defines asks. An alias that rebinds a name already asks (changesDangerousEnv).

// fedFind reports whether a segment runs find behind a feeder, so find's words are not all on the line.
// Past maxWriterWords feeders on one segment the rest are not read one by one (each read walks the words after it): a find named after them asks.
func fedFind(words []string) bool {
	namesFind := slices.ContainsFunc(words, func(w string) bool { return strings.ToLower(commandWord(removeQuotes(w))) == "find" })
	if !namesFind {
		return false
	}
	seen := 0
	for i, word := range words {
		feeder := strings.ToLower(commandWord(removeQuotes(word)))
		if !feeders[feeder] {
			continue
		}
		if seen++; seen > maxWriterWords {
			return true
		}
		rest := words[i+1:]
		if at, known := feederCommand(feeder, rest); known {
			if at >= len(rest) {
				continue
			}
			name, args, _ := commandOf(&segment{words: rest[at:]})
			if name = strings.ToLower(name); name != wrapperUnresolved {
				if name == "find" {
					return true
				}
				continue
			}
			rest = args
		}
		// A feeder whose options are not all known, or a wrapper whose own options hide its command: any word that names find is taken for the command it runs.
		if slices.ContainsFunc(rest, func(w string) bool { return strings.ToLower(commandWord(removeQuotes(w))) == "find" }) {
			return true
		}
	}
	return false
}

// loadsABuiltin reports whether a command loads compiled code into the running shell: bash's `enable` or ksh's `builtin` given `-f` (in any cluster, before a `--`) or an option the
// shell computes, and zsh's `zmodload` given any module or a computed word. name and args are CommandOf's; words are the segment's own, since `builtin -f` hides its command from CommandOf.
func loadsABuiltin(name string, args, words []string) bool {
	switch strings.ToLower(name) {
	case "enable":
		return loadsByF(args)
	case "zmodload":
		for _, arg := range args {
			if computes(arg) || !strings.HasPrefix(removeQuotes(arg), "-") {
				return true
			}
		}
		return false
	}
	for i, word := range words {
		if strings.ToLower(commandWord(removeQuotes(word))) == "builtin" && loadsByF(words[i+1:]) {
			return true
		}
	}
	return false
}

// loadsByF reports whether a builtin's leading options hold `-f`, or a word the shell computes, quoted or not (`o=-f; enable "$o" ./x.so x`), which may be `-f` and is read as one
// before it could be taken for the first operand.
func loadsByF(args []string) bool {
	for _, arg := range args {
		word := removeQuotes(arg)
		if computes(arg) {
			return true
		}
		if word == "--" || !strings.HasPrefix(word, "-") {
			return false
		}
		if strings.Contains(word[1:], "f") {
			return true
		}
	}
	return false
}

// findArgsComputed reports whether a find's words hold a word find may read as a primary (`-delete`, `-exec … ;`, `-fprint`) that the line does not show: a
// command substitution, `"$@"` or `$*`, an array or an expansion the shell splits into words (`find . $(cat args)`); an unquoted glob, which the folder's names fill in (`find . *`
// with a file named `-delete` there, `-ex*`); and, anywhere but as the value of a primary that takes one (`-name "$n"`), an ANSI-C or locale string (`$'-delete'`) or a quoted
// expansion of a name the line itself sets (`d=-delete; find . "$d"`, `set -- -delete; find . "$1"`). Each line runs in a fresh `sh -c`, so a name the line does not set holds the
// runner's own value, and `find "$dir" -type f` is read as before.
func findArgsComputed(args []string, sets lineSets) bool {
	for i, arg := range args {
		if slices.ContainsFunc(globPieces(arg, false), func(p globPiece) bool { return p.kind != 0 }) {
			return true
		}
		info := infoOf(arg)
		if !info.computes {
			continue
		}
		if info.splits || strings.Contains(arg, "$(") || strings.Contains(arg, "`") || strings.Contains(arg, "$@") || strings.Contains(arg, "$*") ||
			strings.Contains(arg, "${@") || strings.Contains(arg, "${*") || strings.Contains(arg, "[@]") || strings.Contains(arg, "[*]") || strings.Contains(arg, "${!") {
			return true
		}
		if i > 0 && findValuePrimaries[removeQuotes(args[i-1])] {
			continue // one word, the primary's value
		}
		if strings.Contains(arg, "$'") || strings.Contains(arg, "$\"") || sets.anyOf(arg) {
			return true
		}
	}
	return false
}

// findValuePrimaries are find's primaries that take the next word as their value, never as a primary.
var findValuePrimaries = map[string]bool{
	"-name": true, "-iname": true, "-path": true, "-ipath": true, "-wholename": true, "-iwholename": true, "-regex": true, "-iregex": true, "-lname": true,
	"-ilname": true, "-type": true, "-xtype": true, "-newer": true, "-anewer": true, "-cnewer": true, "-samefile": true, "-mtime": true, "-atime": true,
	"-ctime": true, "-mmin": true, "-amin": true, "-cmin": true, "-size": true, "-user": true, "-group": true, "-uid": true, "-gid": true, "-perm": true,
	"-links": true, "-inum": true, "-maxdepth": true, "-mindepth": true, "-fstype": true, "-used": true, "-context": true,
}

// lineSets is what a line assigns: the names it sets (an assignment word anywhere, `read`, `printf -v`, `for`, `mapfile`, a `${x:=…}`), whether it sets the positional
// parameters (`set`, `shift`), and whether it sets a name it computes (`declare "$n=…"`), which may be any.
type lineSets struct {
	names            map[string]bool
	positional, any_ bool
}

func lineSetsOf(segments []*segment) lineSets {
	out := lineSets{names: map[string]bool{}}
	note := func(word string) {
		name, computed := targetName(word)
		if computed {
			out.any_ = true
			return
		}
		out.names[name] = true
	}
	for _, seg := range segments {
		for _, word := range seg.words {
			if name, _, ok := cutAssignment(word); ok {
				note(name)
			}
		}
		at := pastPrefixes(seg.words, 0)
		if at >= len(seg.words) {
			continue
		}
		command := commandWord(removeQuotes(seg.words[at]))
		if command == "set" || command == "shift" {
			out.positional = true
		}
		if assigned, ok := namesAssigned[command]; ok {
			for _, word := range assigned(seg.words[at+1:]) {
				note(word)
			}
		}
	}
	return out
}

// referencedName finds the names a word expands: `$d`, `${d}`, `${d:-x}`, `$1`.
var referencedName = regexp.MustCompile(`\$\{?#?([A-Za-z_][A-Za-z0-9_]*|[0-9])`)

// anyOf reports whether a word expands a name the line sets.
func (s lineSets) anyOf(word string) bool {
	for _, m := range referencedName.FindAllStringSubmatch(word, -1) {
		if s.any_ || s.names[m[1]] || s.positional && m[1][0] >= '0' && m[1][0] <= '9' {
			return true
		}
	}
	return false
}

// callsALineFunction reports whether a segment names, among its words, a function the line defines by the name of a command this reader reads specially (specialCommand;
// segment.functions holds the line's function names): the command it runs may be the function. A function of a name the reader gives no reading of its own (`f() { …; }; f`) is read
// by its body, as any line is.
func callsALineFunction(seg *segment) bool {
	if len(seg.functions) == 0 {
		return false
	}
	for _, word := range seg.words {
		if name := strings.ToLower(commandWord(removeQuotes(word))); seg.functions[name] && specialCommand(name) {
			return true
		}
	}
	return false
}

// specialCommands are the names this reader reads by a rule of their own and that no table below lists.
var specialCommands = map[string]bool{
	"find": true, "git": true, "tar": true, "gtar": true, "bsdtar": true, "dd": true, "unzip": true, "enable": true, "command": true, "builtin": true, "exec": true, "eval": true,
	"env": true, "sudo": true, "doas": true, "export": true, "alias": true, "unalias": true, "hash": true, "set": true, "shopt": true, "trap": true, "let": true, "test": true, "[": true,
	"rm": true, "rmdir": true, "mv": true, "cp": true, "ln": true, "chmod": true, "chown": true, "uv": true, "uvx": true, "make": true,
}

// specialCommand reports whether a name is one this reader reads specially: by its own rule, or as a writer, a wrapper, a feeder, a shell, an interpreter, a reader a find may run,
// or a program the strict reader has a row for. A function by that name would run in its place.
func specialCommand(name string) bool {
	if specialCommands[name] || fileWriters[name] || inPlaceEditors[name] || feeders[name] || shellWrappers[name] || operandWrappers[name] || commandFlagWrappers[name] ||
		sourcingBuiltins[name] || awkNames[name] || inlineInterpreters[name] || foreignShells[name] || directoryChangers[name] || fannedOut[name] {
		return true
	}
	_, row := writeRows[name]
	_, wrapper := wrapperGrammars[name]
	_, reader := findReaders[name]
	_, shell := shellGrammars[name]
	_, assigns := namesAssigned[name]
	_, program := programRows[name]
	_, line := lineRows[name]
	_, wraps := wrapperRows[name]
	return row || wrapper || reader || shell || assigns || program || line || wraps || envWriteOptions[name] != nil || programOptionVars[name] != nil
}
