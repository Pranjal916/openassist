package shell

import (
	"slices"
	"strings"

	"mvdan.cc/sh/v3/syntax"
)

// THE ROWS (docs/specs/shell-allowlist.md, "The table: six kinds of row"). A program is on the table or it pauses. A row is one of six kinds:
//
//	data      no option of the program runs a command: any word may follow.
//	options   some option runs a command or a script: a literal option must be on the row's list, a computed word must be operand-proven, a listed exec option pauses.
//	wrapper   runs the command given after its own options and operands: the rest is read as a command by this same rule.
//	line      carries a command line in one word: the word is parsed and read by this same rule.
//	program   runs code that is not on the line: it pauses unless it only describes itself.
//	git       `git`: its own options, then a subcommand looked up in a table of data and options rows (strict_gitsubs.go).
type rowKind uint8

const (
	kData rowKind = iota + 1
	kOptions
	kWrapper
	kLine
	kProgram
	kGit
)

type strictRow struct {
	kind rowKind
	set  *optSet
	// options: the program takes a script as an operand or as -e, read by a small checker.
	script scriptKind
	// options: tar's first word may be a cluster of letters with no dash.
	oldStyle bool
	// wrapper: the operands that stand between its options and the command, whether `NAME=value` words do, and whether more words reach the command from standard input.
	operands    int
	assigns     bool
	unknownTail bool
	// pass and pause are lines the row is checked against at build (strict_table_test.go): the examples a reviewer weighs the row by.
	pass, pause []string
}

type scriptKind uint8

const (
	noScript scriptKind = iota
	sedScript
	awkScript
)

// command reads one command whose words have been scanned: the name, then the rest by the name's row.
func (r *strictReader) command(words []*syntax.Word) {
	if len(words) == 0 {
		return
	}
	tailUnknown := r.tailUnknown
	r.tailUnknown = false
	nw := r.classify(words[0])
	if isBracketWord(words[0]) {
		nw = strictWord{lit: true, text: "[", proven: true, oneField: true} // the test command; a lone `[` is no glob
	}
	if !nw.lit || nw.text == "" {
		r.bounce(ReasonComputedName, "")
		r.noteUnreadGit(words, false)
		return
	}
	name, rest := nw.text, words[1:]
	if r.funcs[name] {
		return
	}
	if strings.Contains(name, "/") {
		if isUnreadableProgramPath(name) {
			r.ask(ReasonNotOnLine, "path")
			return
		}
		name = name[strings.LastIndex(name, "/")+1:]
	}
	row := strictTable[name]
	if row == nil {
		if !r.learnedAllows(name, words) {
			r.ask(ReasonUnknownProgram, safeLabel(name, ""))
			r.noteUnreadGit(rest, false)
		}
		return
	}
	if tailUnknown && row.kind != kData {
		r.bounce(ReasonComputedWord, name) // xargs hands this program words from standard input that no line shows
		return
	}
	switch row.kind {
	case kData:
		r.data(name, rest)
	case kOptions:
		r.optionsRow(name, row, rest)
	case kWrapper:
		r.wrapper(name, row, rest)
	case kLine:
		r.lineRow(name, rest)
	case kProgram:
		r.program(name, rest)
	case kGit:
		r.git(rest)
	}
}

// isBracketWord reports whether a word is exactly an unquoted `[`, the name of the test command.
func isBracketWord(w *syntax.Word) bool {
	if len(w.Parts) != 1 {
		return false
	}
	lit, ok := w.Parts[0].(*syntax.Lit)
	return ok && lit.Value == "["
}

// data reads a data row. The few builtins that bind or evaluate a name take it as a literal identifier.
func (r *strictReader) data(name string, words []*syntax.Word) {
	switch name {
	case "read":
		r.readNames(name, words, "pnNdtui", "a")
	case "mapfile", "readarray":
		r.readNames(name, words, "dnOsucC", "")
	case "getopts":
		if len(words) >= 2 {
			r.bindWord(words[1], name)
		}
		r.bind("OPTARG", false, false, false)
		r.bind("OPTIND", false, false, true)
	case "unset":
		for _, w := range words {
			if sw := r.classify(w); sw.lit && strings.HasPrefix(sw.text, "-") {
				if strings.Contains(sw.text, "n") {
					r.taint()
				}
				continue
			}
			r.bindWord(w, name)
		}
	case "printf":
		// `-v NAME` binds NAME. A first word that may be `-v` and is computed binds a name nobody can name.
		for i, w := range words {
			sw := r.classify(w)
			if !sw.lit && !sw.proven {
				r.taint()
				r.bounce(ReasonComputedWord, name)
				break
			}
			if !sw.lit || !strings.HasPrefix(sw.text, "-v") {
				break
			}
			if sw.text != "-v" {
				r.bind(sw.text[2:], false, false, false)
			} else if i+1 < len(words) {
				r.bindWord(words[i+1], name)
			}
			break
		}
	case "test", "[":
		for i, w := range words {
			if sw := r.classify(w); sw.lit && (sw.text == "-v" || sw.text == "-R") && i+1 < len(words) {
				if nw := r.classify(words[i+1]); !nw.lit || !isName(nw.text) {
					r.bounce(ReasonArithName, name)
				}
			}
		}
	case "wait":
		for _, w := range words {
			if sw := r.classify(w); sw.lit && strings.Contains(sw.text, "p") && strings.HasPrefix(sw.text, "-") {
				r.taint() // `wait -p NAME` binds NAME
			}
		}
	}
}

// readNames binds the names a `read` or `mapfile` is given: the operands, the option that names an array, and REPLY or MAPFILE when none is named. withValue are the short options that
// take a value; arrayOpt the one whose value is a name; mapfile's -C names a command to run.
func (r *strictReader) readNames(name string, words []*syntax.Word, withValue, arrayOpt string) {
	named := false
	for i := 0; i < len(words); i++ {
		w := r.classify(words[i])
		if w.lit && strings.HasPrefix(w.text, "-") && len(w.text) > 1 {
			for at := 1; at < len(w.text); at++ {
				c := w.text[at : at+1]
				if name != "read" && c == "C" {
					r.ask(ReasonExecOption, safeLabel(name, "-C"))
					return
				}
				if strings.Contains(arrayOpt, c) {
					if at+1 < len(w.text) {
						r.bind(w.text[at+1:], false, false, false)
					} else if i+1 < len(words) {
						i++
						r.bindWord(words[i], name)
					}
					named = true
					break
				}
				if strings.Contains(withValue, c) {
					if at+1 == len(w.text) {
						i++
					}
					break
				}
			}
			continue
		}
		r.bindWord(words[i], name)
		named = true
	}
	if !named {
		if name == "read" {
			r.bind("REPLY", false, false, false)
		} else {
			r.bind("MAPFILE", false, false, false)
		}
	}
}

// optionsRow reads an options row: its options, then its script.
func (r *strictReader) optionsRow(name string, row *strictRow, words []*syntax.Word) {
	if row.oldStyle && len(words) > 0 {
		if first := r.classify(words[0]); first.lit && !dashes(first.text) && isName(first.text) {
			words = slices.Clone(words)
			words[0] = &syntax.Word{Parts: []syntax.WordPart{&syntax.Lit{Value: "-" + first.text}}}
		}
	}
	res := r.options(name, row.set, words, false)
	if !res.ok {
		return
	}
	if row.script != noScript {
		r.readScript(name, row.script, res)
	}
}

// wrapper reads a wrapper row: its own options and operands, then the command behind them.
func (r *strictReader) wrapper(name string, row *strictRow, words []*syntax.Word) {
	res := r.options(name, row.set, words, true)
	if !res.ok {
		r.noteUnreadGit(words, false)
		return
	}
	if line, ok := res.val("-c", "--command"); ok { // flock and su carry a line instead of a command
		text, read := r.lineText([]strictWord{line})
		if !read {
			r.bounce(ReasonComputedLine, name)
			r.noteUnreadGit(words, true)
			return
		}
		r.line(text, r.depth+1, false)
		return
	}
	switch name {
	case "command":
		if res.flags["-v"] || res.flags["-V"] {
			return // it only describes a name
		}
	}
	rest := res.rest
	for n := row.operands; n > 0 && len(rest) > 0; n-- {
		if w := r.classify(rest[0]); !w.proven {
			r.bounce(ReasonComputedWord, name)
			r.noteUnreadGit(rest, false)
			return
		}
		rest = rest[1:]
	}
	if row.assigns {
		for len(rest) > 0 {
			w := r.classify(rest[0])
			head := w.text
			if !w.lit {
				head = w.prefix
			}
			key, value, found := strings.Cut(head, "=")
			if !found || !isName(key) {
				break
			}
			if !w.lit {
				value = "$"
			}
			r.checkEnv(key, value)
			r.record(key, false, false, false)
			rest = rest[1:]
		}
	}
	if name == "flock" && len(rest) >= 1 { // `flock LOCK -c LINE`
		if w := r.classify(rest[0]); w.lit && (w.text == "-c" || w.text == "--command") {
			text, read := r.lineText([]strictWord{r.classify(rest[min(1, len(rest)-1)])})
			if !read || len(rest) < 2 {
				r.bounce(ReasonComputedLine, name)
				r.noteUnreadGit(rest, true)
				return
			}
			r.line(text, r.depth+1, false)
			return
		}
	}
	if len(rest) == 0 {
		if name == "su" {
			r.ask(ReasonNotOnLine, name) // `su user` starts the user's shell
		}
		return
	}
	r.tailUnknown = row.unknownTail
	r.command(rest)
	r.tailUnknown = false
}

// lineText is the text of a command line carried in words: each word literal, or one-field and known to be one text.
func (r *strictReader) lineText(words []strictWord) (string, bool) {
	var parts []string
	for _, w := range words {
		switch {
		case w.lit:
			parts = append(parts, w.text)
		case w.oneField && len(w.known) == 1:
			parts = append(parts, w.known[0])
		default:
			return "", false
		}
	}
	return strings.Join(parts, " "), true
}

// lineRow reads the programs that take a command line in a word: a shell's -c, eval, trap, watch.
func (r *strictReader) lineRow(name string, words []*syntax.Word) {
	switch name {
	case "eval":
		if len(words) == 0 {
			return
		}
		var ws []strictWord
		for _, w := range words {
			ws = append(ws, r.classify(w))
		}
		text, ok := r.lineText(ws)
		if !ok {
			r.bounce(ReasonComputedLine, name)
			r.noteUnreadGit(words, true)
			return
		}
		r.line(text, r.depth+1, true)
	case "trap":
		r.trap(words)
	case "watch":
		res := r.options(name, watchSet, words, true)
		if !res.ok || len(res.rest) == 0 {
			return
		}
		if res.flags["-x"] || res.flags["--exec"] {
			r.command(res.rest)
			return
		}
		var ws []strictWord
		for _, w := range res.rest {
			ws = append(ws, r.classify(w))
		}
		text, ok := r.lineText(ws)
		if !ok {
			r.bounce(ReasonComputedLine, name)
			r.noteUnreadGit(res.rest, true)
			return
		}
		r.line(text, r.depth+1, false)
	default: // a shell
		r.shell(name, words)
	}
}

// shell reads `bash [options] -c LINE [name args…]` by the closed grammar both readers share (readShellCall). A shell with no -c reads a program that is not on the line. An option the grammar
// does not model asks, and every word of the call that is no literal option is then read as a line all the same (`bash -rcfile x -c LINE`, `zsh -cO LINE`, `bash -c -$X LINE`): the ask is the
// verdict, and the reads note what the line does (a git word it builds), which the backstop holds. A call whose options were not all read never returns with nothing said.
func (r *strictReader) shell(name string, words []*syntax.Word) {
	if len(words) == 1 {
		if c := r.classify(words[0]); c.lit && (c.text == "--version" || c.text == "--help") {
			return
		}
	}
	args := make([]shellArg, len(words))
	for i, w := range words {
		if c := r.classify(w); c.lit {
			args[i] = shellArg{lead: c.text}
		} else {
			args[i] = shellArg{lead: c.prefix, computed: true}
		}
	}
	call := readShellCall(name, args)
	switch {
	case !call.read:
		switch a := args[min(call.bad, len(args)-1)]; {
		case len(args) == 0 || !a.computed && !dashes(a.lead):
			r.ask(ReasonUnknownOption, name)
		case a.computed:
			r.bounce(ReasonComputedWord, name) // an option the line builds (`-$X`, `-x$EMPTY`, `-[c]`): the agent can write it plainly
		default:
			r.ask(ReasonUnknownOption, safeLabel(name, a.lead))
		}
		for i, w := range words {
			if a := args[i]; a.computed || !dashes(a.lead) {
				r.readLineWord(name, w)
			}
		}
	case !call.hasC:
		r.ask(ReasonNotOnLine, name)
	case call.line < 0:
		r.ask(ReasonNotOnLine, name) // `bash -c` with no line: the shell reports it, and a reader that found none says so
	default:
		r.readLineWord(name, words[call.line])
	}
}

// trap reads `trap [-lp] [--] ACTION SIGNAL…`. A trap that only lists (`-l`, `-p`), resets (`trap - EXIT`) or ignores (an empty body) runs nothing. One with a body sets a command line that runs
// later, on a signal or on every command (`DEBUG`, `ERR`), and not where the line that sets it is: the write rail reads the redirections of the line and sees a quoted body as one word
// (`trap 'echo p >> /etc/x' EXIT`). So it pauses as a command line the reader cannot vouch for. A body that is written out asks the owner, who is shown the body on the card; the
// agent has nothing to respell, so a bounce would be a dead end. A body the line builds is bounced as every computed line is. The body is read all the same, so that a name it binds and a git
// word it builds are noted as they are in any other nested line.
func (r *strictReader) trap(words []*syntax.Word) {
	rest := words
	if len(rest) > 0 {
		switch sw := r.classify(rest[0]); {
		case sw.lit && (sw.text == "-l" || sw.text == "-p"):
			return // they describe the traps
		case sw.lit && sw.text == "--":
			rest = rest[1:]
		}
	}
	if len(rest) == 0 {
		return
	}
	body := r.classify(rest[0])
	if body.lit && (body.text == "-" || body.text == "" || len(rest) == 1 && signalName(body.text) || unsignedInt(body.text)) {
		return // a reset, or an ignore: `trap - EXIT`, `trap '' INT`, a lone condition (`trap EXIT`), or a first word that is a signal number (`trap 0`, `trap 2 3`), which bash and POSIX read as resets
	}
	text, ok := r.lineText([]strictWord{body})
	if !ok {
		r.bounce(ReasonComputedLine, "trap")
		r.noteUnreadGit(rest[:1], true)
		return
	}
	r.ask(ReasonComputedLine, "trap")
	r.line(text, r.depth+1, false)
}

// readLineWord reads one word as a shell's nested line, as shell does: written out it is read, built by the line it is bounced and its git words noted.
func (r *strictReader) readLineWord(name string, word *syntax.Word) {
	text, ok := r.lineText([]strictWord{r.classify(word)})
	if !ok {
		r.bounce(ReasonComputedLine, name)
		r.noteUnreadGit([]*syntax.Word{word}, true)
		return
	}
	r.line(text, r.depth+1, false)
}

// program reads the programs that run code that is not on the line: they pause unless the line only asks one to describe itself.
func (r *strictReader) program(name string, words []*syntax.Word) {
	described := len(words) > 0
	inline := false
	for _, w := range words {
		sw := r.classify(w)
		switch {
		case sw.lit && slices.Contains([]string{"--version", "-V", "--help", "-version", "-h"}, sw.text):
		case sw.lit && slices.Contains([]string{"-c", "-e", "-p", "--eval", "--print", "-r", "eval"}, sw.text):
			described, inline = false, true
		default:
			described = false
		}
	}
	switch {
	case described:
	case inline:
		r.ask(ReasonScriptNotRead, name)
	default:
		r.ask(ReasonNotOnLine, name)
	}
}

// learnedAllows reports whether the owner taught a row for this command: the program and subcommand prefix, then words that are literal or operand-proven. A row never makes a
// wrapper, a shell or an interpreter readable, and a line that names one among its words still pauses (`uv run python x.py`).
func (r *strictReader) learnedAllows(name string, words []*syntax.Word) bool {
	if len(r.o.Learned) == 0 {
		return false
	}
	var cls []strictWord
	for _, w := range words {
		cls = append(cls, r.classify(w))
	}
	for _, row := range r.o.Learned {
		if len(row) == 0 || row[0] != name || len(cls) < len(row) {
			continue
		}
		match := true
		for i, want := range row {
			match = match && cls[i].lit && cls[i].text == want
		}
		if !match {
			continue
		}
		fine := true
		for _, w := range cls {
			if w.lit && namesAProgramThatRunsCode(w.text) || !w.lit && !w.proven {
				fine = false
			}
		}
		if fine {
			return true
		}
	}
	return false
}

// namesAProgramThatRunsCode reports whether a word is a shell, an interpreter or a wrapper by name.
func namesAProgramThatRunsCode(word string) bool {
	if i := strings.LastIndex(word, "/"); i >= 0 {
		word = word[i+1:]
	}
	row := strictTable[word]
	return row != nil && (row.kind == kLine || row.kind == kProgram || row.kind == kWrapper)
}

// LearnedRowFits reports whether a prefix may be taught: a program (not a path, wrapper, shell or interpreter) and plain words.
func LearnedRowFits(prefix []string) bool {
	if len(prefix) == 0 || len(prefix) > 4 {
		return false
	}
	for _, w := range prefix {
		if w == "" || len(w) > 64 || strings.ContainsAny(w, " \t\n$`\\\"'*?[]{}()<>|&;#~") || namesAProgramThatRunsCode(w) {
			return false
		}
	}
	return !strings.Contains(prefix[0], "/") && !strings.HasPrefix(prefix[0], "-") && strictTable[prefix[0]] == nil
}

// signalName reports whether a word reads as a trap condition (`EXIT`, `SIGINT`, `RTMIN+1`, `2`) and not as a command.
func signalName(s string) bool {
	if s == "" || s[0] < 'A' || s[0] > 'Z' {
		return unsignedInt(s)
	}
	for _, c := range s {
		if !(c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '+' || c == '-') {
			return false
		}
	}
	return true
}

// unsignedInt reports whether a word is a run of decimal digits.
func unsignedInt(s string) bool {
	if s == "" {
		return false
	}
	for _, c := range s {
		if c < '0' || c > '9' {
			return false
		}
	}
	return true
}
