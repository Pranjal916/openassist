package shell

import (
	"fmt"
	"slices"
	"strings"

	"mvdan.cc/sh/v3/expand"
	"mvdan.cc/sh/v3/syntax"
)

// THE LINE IS READ BY A SHELL PARSER, NOT BY THIS PACKAGE. `mvdan.cc/sh/v3/syntax` (BSD-3, the parser behind shfmt) reads the line as bash does: quotes, line
// continuations, comments, `{fd}>` and every other redirection, `$( )`, `<( )`, `$(( ))`, `${…}`, `[[ ]]` and here-documents are its to decide, so no spelling of them
// can be read one way here and another way by the shell. What this file keeps is the walk: each simple command of the line, wherever it stands (a pipeline, a list, a
// loop body, a substitution inside a word), as the words it runs and the redirections it carries. Everything past that (wrappers, patterns, environment changes) is this
// package's own policy over those words.
//
// A line the parser cannot read is a line nothing here can say anything of: the caller pauses it. So is one past the bounds below, which cost a hostile line its length and
// keep a deeply nested one off the parser's stack (a megabyte of `(` overflows it, and a stack overflow is not recoverable).
const (
	maxLineBytes = 1 << 16
	maxParens    = 4096
	// maxBraceWords bounds the words one word's brace expansion spells out, and four times it the words of one command, whatever the sequences (`{1..99999}`) ask for.
	maxBraceWords = 256
	// maxBraces bounds the braces in one word that is split for brace expansion.
	maxBraces = 64
	// maxOperandHopBytes bounds the bytes of sg and sem lines one line reads at their own level (readLine): past it each further link is a level deeper, as a nested shell is.
	maxOperandHopBytes = 16 << 10
)

// redirection is one redirection of a command: the descriptor it opens with (`2`, or `{fd}` for bash's named descriptor), its operator and the word it names.
type redirection struct {
	fd, op, target string
}

// words are the redirection as a ceiling and a path reader see it: `2>&1` is one word, an operator with a separate target is two.
func (r redirection) words() []string {
	if (r.op == ">&" || r.op == "<&") && (r.target == "-" || strings.Trim(r.target, "0123456789") == "") {
		return []string{r.fd + r.op + r.target}
	}
	return []string{r.fd + r.op, r.target}
}

// writes reports whether the redirection can put bytes in a file: an output redirection, an append, a clobber, `&>`, `<>` (which creates), and `>&word` that names a
// file rather than a descriptor.
func (r redirection) writes() bool {
	switch r.op {
	case ">", ">>", ">|", "&>", "&>>", "<>":
		return true
	case ">&":
		return r.target != "-" && strings.Trim(r.target, "0123456789") != ""
	}
	return false
}

// segment is one simple command: its words (leading assignments first, then the command word and its arguments, each as one printed word, quotes kept) and its
// redirections. A compound command's own redirections (`{ ls; } > out`) are a segment with no words.
type segment struct {
	words  []string
	redirs []redirection
	// redirTargets are the tree words of the redirections' targets, in order, kept until the brace expansion has been spelled out.
	redirTargets []*syntax.Word
	// functions are the names of the functions the whole line defines, folded (callsALineFunction), shared by every segment of the line.
	functions map[string]bool
	// unordered: the line defines a function, runs a loop or runs commands at once (a `&` job, a coproc, a pipeline, a process substitution), so its segments
	// may run in another order than written, or more than once (movesAfterLink).
	unordered bool
}

// text is the segment on one line, for the readers of raw text (array subscripts and `${…}` in a word).
func (s *segment) text() string {
	parts := slices.Clone(s.words)
	for _, r := range s.redirs {
		parts = append(parts, r.words()...)
	}
	return strings.Join(parts, " ")
}

// writeTargets are the files the segment's redirections can write, as written, devices that discard what they are given left out.
func (s *segment) writeTargets() []string {
	var out []string
	for _, r := range s.redirs {
		if r.writes() && !isDiscardSink(r.target) {
			out = append(out, strings.Trim(r.target, `"'`))
		}
	}
	return out
}

// redirectionWords are every redirection of the segment as words, in order.
func (s *segment) redirectionWords() []string {
	var out []string
	for _, r := range s.redirs {
		out = append(out, r.words()...)
	}
	return out
}

// readSegments returns every simple command the line runs, nested ones included: those in substitutions, in `-c` strings and in `eval`, read the same way, to maxNestDepth. The
// second return is empty when the line was read, and otherwise says in words why it was not: a parse error, a line past a bound, nesting past maxNestDepth. The caller fails closed.
func readSegments(cmd string, depth int) ([]*segment, string) {
	facts := &lineFacts{parallelBudget: maxParallelBytes}
	segments, why := readLine(cmd, depth, facts)
	if why == "" && facts.deferred && facts.evaluates {
		return nil, "a word holds an array subscript with a command substitution that the shell leaves as text, and the line evaluates strings as arithmetic or as variable names, which runs the substitution, so what it runs cannot be read from the line"
	}
	if len(facts.functions) > 0 || facts.repeats || facts.concurrent {
		for _, seg := range segments {
			seg.functions, seg.unordered = facts.functions, true
		}
	}
	return segments, why
}

// lineFacts are what a whole line is found to hold, its nested lines (`-c` strings, `eval`) included, because the text and the evaluation may be on either side of the nesting.
type lineFacts struct {
	// deferred: a word or a here-document body holds, as text the shell does not expand (single quotes, an escape, ANSI-C quoting), a name with a subscript that carries a `$(` or a
	// backtick: `'a[$(rm -rf y)]'`. Nothing has run it yet.
	deferred bool
	// evaluates: the line evaluates a string as arithmetic or as a variable reference, which expands the subscript and runs what it holds: `$((x))`, `((x))`, `let`, `${a[x]}`, `${!x}`,
	// `a[x]=1`, `[[ x -eq 1 ]]`, and the builtins that take a name with a subscript (`declare`, `typeset`, `local`, `unset`, `printf -v`, `read`, `test -v`).
	evaluates bool
	// parallelBudget is the bytes of parallel lines the reading of the whole line may still build (parallelLinesWithin), shared across the nesting.
	parallelBudget int
	// operandHops is how many sg and sem operands the reading of the whole line has read at their own level (readLine), bounded by maxWrapperChain.
	operandHops, operandHopBytes int
	// functions are the names the line defines a function by, at any depth of its nesting (callsALineFunction).
	functions map[string]bool
	// repeats: the line runs a loop at some depth, so a segment may run again after those written below it.
	repeats bool
	// concurrent: the line runs commands at once at some depth, so a segment may run after those written below it: a `&` job (`(sleep 2; cd evil;
	// echo k >> authorized_keys) & tar -xf a.tar`), a coproc, the sides of a pipeline and a process substitution, none of which the next command waits for.
	concurrent bool
}

// readLine is readSegments for one line of a nest, sharing the facts of the whole.
func readLine(cmd string, depth int, facts *lineFacts) (segments []*segment, why string) {
	// A node the walk or the printer does not know panics, and a panic in the process that authorises every tool call is a refusal nobody can tell from an outage: it is a line not read.
	defer func() {
		if recover() != nil {
			segments, why = nil, "this gateway's shell parser failed on the command line, so what it runs cannot be read from here"
		}
	}()
	if depth > maxNestDepth {
		return nil, "the command nests shells more deeply than this parser follows, so what it runs cannot be read from the line"
	}
	// A carriage return is a line ending to the parser and a character of a word to bash (`echo a\<CR><LF>rm x` runs `rm`, which the parser reads as a continuation), and a NUL
	// is no byte of a command line: neither is read.
	if strings.ContainsAny(cmd, "\r\x00") {
		return nil, "the command line holds a carriage return or a NUL, which a shell and this parser do not read alike, so what it runs cannot be read from the line"
	}
	if len(cmd) > maxLineBytes || strings.Count(cmd, "(") > maxParens {
		return nil, "the command line is longer or more deeply nested than this parser reads, so what it runs cannot be read from the line"
	}
	file, err := parseLine(cmd)
	if err != nil {
		return nil, "the command line is not one this gateway's shell parser can read (" + err.Error() + "), so what it runs cannot be read from here"
	}
	rd := &reader{printer: syntax.NewPrinter(syntax.Minify(true)), src: cmd, facts: facts}
	var stack []syntax.Node
	subshells := 0
	syntax.Walk(file, func(n syntax.Node) bool {
		if n == nil {
			top := stack[len(stack)-1]
			stack = stack[:len(stack)-1]
			if isSubstitution(top) {
				subshells--
			}
			return true
		}
		stack = append(stack, n)
		if isSubstitution(n) {
			subshells++
			if depth+subshells > maxNestDepth {
				rd.why = "the command nests substitutions more deeply than this parser follows, so what it runs cannot be read from the line"
			}
		}
		rd.visit(n)
		return rd.why == ""
	})
	if rd.why != "" {
		return nil, rd.why
	}
	rd.expandBraces()
	if rd.why != "" {
		return nil, rd.why
	}
	segments = rd.segments
	// What a nested shell or `eval` is given is a line of its own, read in the same way.
	for _, seg := range slices.Clone(segments) {
		name, args, _ := commandOf(seg)
		inner, ok := nestedCommandLine(name, args, &facts.parallelBudget)
		if facts.parallelBudget < 0 {
			return nil, "parallel builds more command lines from this line, its nested lines included, than this reader reads, so what it runs cannot be read from the line"
		}
		if ok {
			next := depth + 1
			// An sg or sem operand is the next link of a wrapper chain (`strace sem strace sem … cp a x`), not a shell nested in a shell: it is read at this level, up to
			// maxWrapperChain links and maxOperandHopBytes of their lines for the whole line, so a chain of nine is read as one of two is, and only one past both bounds gives up.
			if facts.operandHops < maxWrapperChain && facts.operandHopBytes+len(inner) <= maxOperandHopBytes && name == wrapperUnresolved && len(operandLines(args)) > 0 {
				facts.operandHops++
				facts.operandHopBytes += len(inner)
				next = depth
			}
			more, why := readLine(inner, next, facts)
			if why != "" {
				return nil, why
			}
			segments = append(segments, more...)
		}
	}
	return segments, ""
}

func isSubstitution(n syntax.Node) bool {
	switch n.(type) {
	case *syntax.CmdSubst, *syntax.ProcSubst:
		return true
	}
	return false
}

// parseLine is the parser, bash dialect, with a panic turned into an error: a line it cannot read is a line that pauses.
func parseLine(cmd string) (file *syntax.File, err error) {
	defer func() {
		if recover() != nil {
			file, err = nil, fmt.Errorf("the parser failed")
		}
	}()
	return syntax.NewParser(syntax.Variant(syntax.LangBash), syntax.KeepComments(true)).Parse(strings.NewReader(cmd), "")
}

// reader collects the segments of one parse. A segment's words are printed as they are collected, before the brace expansion below mutates the tree.
type reader struct {
	printer  *syntax.Printer
	src      string
	segments []*segment
	braced   []braced
	facts    *lineFacts
	why      string
}

// braced is a segment with a word that holds a brace expansion, kept with the tree words so the expansion can be spelled out once the walk is over.
type braced struct {
	seg   *segment
	words []*syntax.Word // the words of seg, in order, a nil for one that is no tree word (an `in` or a `[[`)
}

func (rd *reader) print(n syntax.Node) string {
	var sb strings.Builder
	rd.printer.Print(&sb, n)
	return strings.TrimSuffix(sb.String(), "\n")
}

func (rd *reader) add(seg *segment, tree []*syntax.Word) {
	if len(seg.words) == 0 && len(seg.redirs) == 0 {
		return
	}
	for _, w := range seg.words {
		if subscriptBuiltins[strings.ToLower(commandWord(removeQuotes(w)))] {
			rd.facts.evaluates = true
		}
	}
	rd.segments = append(rd.segments, seg)
	if tree != nil || len(seg.redirTargets) > 0 {
		rd.braced = append(rd.braced, braced{seg, tree})
	}
}

// visit turns one node of the walk into the segments it stands for.
func (rd *reader) visit(n syntax.Node) {
	switch x := n.(type) {
	case *syntax.Stmt:
		if x.Background || x.Coprocess || x.Disown {
			rd.facts.concurrent = true
		}
		rd.statement(x)
	case *syntax.ForClause, *syntax.WhileClause:
		rd.facts.repeats = true
	case *syntax.CoprocClause, *syntax.ProcSubst:
		rd.facts.concurrent = true
	case *syntax.BinaryCmd:
		if x.Op == syntax.Pipe || x.Op == syntax.PipeAll {
			rd.facts.concurrent = true
		}
	case *syntax.FuncDecl:
		if rd.facts.functions == nil {
			rd.facts.functions = map[string]bool{}
		}
		rd.facts.functions[strings.ToLower(x.Name.Value)] = true
	case *syntax.Word:
		if deferredSubscript(inertText(x)) {
			rd.facts.deferred = true
		}
	case *syntax.ArithmExp:
		// `$((x))` assigns too, and is read as the `let` it is.
		rd.add(&segment{words: []string{"let", rd.arith(x.X)}}, nil)
	case *syntax.ParamExp:
		// `${!x}` takes the value of x as a name, subscript and all, and `${x@P}` expands the prompt escapes of x's value, which include a command substitution in text the shell left
		// alone. A subscript, an offset and a length are arithmetic (arith).
		if x.Excl {
			rd.facts.evaluates = true
		}
		if x.Exp != nil && x.Exp.Op == syntax.OtherParamOps && x.Exp.Word != nil && rd.print(x.Exp.Word) == "P" {
			rd.why = "a ${…@P} expansion runs the command substitutions in the text of a variable, which this parser cannot read from the line"
		}
		// `${PATH:=x}` and `${PATH=x}` assign PATH when it is unset, which `unset PATH` makes it; an offset, a length and a subscript are arithmetic (`${x:PATH=0}`, `${a[PATH=0]}`).
		if x.Param != nil && x.Exp != nil && (x.Exp.Op == syntax.AssignUnset || x.Exp.Op == syntax.AssignUnsetOrNull) {
			rd.add(&segment{words: []string{x.Param.Value + "="}}, nil)
		}
		if x.Slice != nil {
			rd.arithmetic(x.Slice.Offset)
			rd.arithmetic(x.Slice.Length)
		}
		rd.arithmetic(x.Index)
	case *syntax.Assign:
		rd.arithmetic(x.Index)
	case *syntax.Comment:
		// A comment hides the rest of its line, so one the parser and bash might not agree on hides a command: bash ends a comment at its newline whatever stands before it (the
		// parser carries `# c \<newline>rm x` on into the next line), and opens one only at the start of a word, which the parser does not always ask after `)` (`arr=(a)#x; rm x`).
		// Neither is told apart here, so a comment that holds a backslash-newline, or that does not follow whitespace, is a line not read.
		at := int(x.Hash.Offset())
		if strings.Contains(x.Text, "\\\n") || at > 0 && at <= len(rd.src) && !strings.ContainsRune(" \t\n", rune(rd.src[at-1])) {
			rd.why = "a comment follows a word or an operator without a space, or holds a backslash-newline, and a shell and this parser may not end it at the same place, so what follows it cannot be read from the line"
		}
	}
}

// arithmetic reads an expression the shell evaluates as arithmetic (a subscript, an offset, a length), as the `let` it is.
func (rd *reader) arithmetic(e syntax.ArithmExpr) {
	if e != nil {
		rd.add(&segment{words: []string{"let", rd.arith(e)}}, nil)
	}
}

// arith is an arithmetic expression as it was written, cut from the source by its positions: the printer takes none outside a command.
func (rd *reader) arith(e syntax.ArithmExpr) string {
	// The shell evaluates the expression, and a word in it that is single-quoted or escaped text holding a `$(` or a backtick is expanded by the evaluation: `$(( 'a[$(rm -rf y)]' ))` runs it.
	rd.facts.evaluates = true
	syntax.Walk(e, func(n syntax.Node) bool {
		if w, ok := n.(*syntax.Word); ok && holdsSubstitution(inertText(w)) {
			rd.why = "an arithmetic expression holds a command substitution that the shell leaves as text and evaluates, so what it runs cannot be read from the line"
		}
		return rd.why == ""
	})
	start, end := int(e.Pos().Offset()), int(e.End().Offset())
	if start < 0 || end > len(rd.src) || start > end {
		return ""
	}
	return strings.TrimSpace(rd.src[start:end])
}

func (rd *reader) statement(s *syntax.Stmt) {
	seg := &segment{}
	for _, r := range s.Redirs {
		seg.redirs = append(seg.redirs, redirection{fd: rd.fd(r), op: r.Op.String(), target: rd.print(r.Word)})
		seg.redirTargets = append(seg.redirTargets, r.Word)
	}
	var tree []*syntax.Word
	word := func(w *syntax.Word) {
		seg.words = append(seg.words, rd.print(w))
		tree = append(tree, w)
	}
	text := func(s string) {
		seg.words = append(seg.words, s)
		tree = append(tree, nil)
	}
	switch c := s.Cmd.(type) {
	case *syntax.CallExpr:
		for _, a := range c.Assigns {
			seg.words = append(seg.words, rd.print(a))
			tree = append(tree, assignWord(a))
		}
		for _, w := range c.Args {
			word(w)
		}
	case *syntax.DeclClause:
		text(c.Variant.Value)
		for _, a := range c.Args {
			seg.words = append(seg.words, rd.print(a))
			tree = append(tree, assignWord(a))
		}
	case *syntax.LetClause:
		text("let")
		for _, e := range c.Exprs {
			text(rd.arith(e))
		}
	case *syntax.ArithmCmd:
		text("let")
		text(rd.arith(c.X))
	case *syntax.TestClause:
		text("[[")
		rd.testWords(c.X, word, text)
		text("]]")
	case *syntax.CoprocClause:
		if c.Name != nil {
			text("coproc")
			text(rd.print(c.Name))
		}
	case *syntax.ForClause:
		rd.forClause(c, seg, text, word)
	}
	rd.add(seg, tree)
}

// assignWord is the tree word an assignment's brace expansion lives in, when it has one: a naked assignment (`export PA{TH,}=/e`) is a word, and so is the value of a named one.
func assignWord(a *syntax.Assign) *syntax.Word {
	if a.Naked || a.Name == nil {
		return a.Value
	}
	return nil
}

func (rd *reader) fd(r *syntax.Redirect) string {
	if r.N == nil {
		return ""
	}
	return r.N.Value
}

// forClause is `for NAME in WORDS` (and `select`), which assigns NAME in the current shell, and a C-style loop's three expressions, which are arithmetic.
func (rd *reader) forClause(c *syntax.ForClause, seg *segment, text func(string), word func(*syntax.Word)) {
	switch loop := c.Loop.(type) {
	case *syntax.WordIter:
		if c.Select {
			text("select")
		} else {
			text("for")
		}
		text(loop.Name.Value)
		if loop.InPos.IsValid() {
			text("in")
		}
		for _, w := range loop.Items {
			word(w)
		}
	case *syntax.CStyleLoop:
		for _, e := range []syntax.ArithmExpr{loop.Init, loop.Cond, loop.Post} {
			if e != nil {
				rd.add(&segment{words: []string{"let", rd.arith(e)}}, nil)
			}
		}
	}
}

// testWords are the operands and operators of a `[[ ]]` in order, for the readers that look at the words of a test (`[[ 1 -eq PATH=0 ]]` assigns).
func (rd *reader) testWords(e syntax.TestExpr, word func(*syntax.Word), text func(string)) {
	switch x := e.(type) {
	case *syntax.Word:
		word(x)
	case *syntax.BinaryTest:
		rd.testWords(x.X, word, text)
		text(x.Op.String())
		rd.testWords(x.Y, word, text)
		switch x.Op.String() { // an arithmetic comparison evaluates both operands
		case "-eq", "-ne", "-lt", "-le", "-gt", "-ge":
			rd.facts.evaluates = true
		}
	case *syntax.UnaryTest:
		text(x.Op.String())
		rd.testWords(x.X, word, text)
		if op := x.Op.String(); op == "-v" || op == "-R" { // a variable test takes a name with a subscript
			rd.facts.evaluates = true
		}
	case *syntax.ParenTest:
		rd.testWords(x.X, word, text)
	}
}

// expandBraces adds, for each segment with a brace expansion in a word or in the target of a redirection, the segment spelled out: `export PA{TH,}=/e` also runs as
// `export PATH=/e PA=/e`, and `echo x > polic{y..y}.json` writes policy.json (bash expands a redirection's target too; a target that expands to several words is an ambiguous redirect it
// refuses, and each is read all the same). The words are the shell's own, so both are read. A command whose expansions pass maxBraceWords is not read.
func (rd *reader) expandBraces() {
	for _, b := range rd.braced {
		var words []string
		expanded := false
		for i, w := range b.words {
			variants, ok := rd.bracesOf(w, b.seg.words[i], len(words))
			if rd.why != "" {
				return
			}
			if !ok {
				words = append(words, b.seg.words[i])
				continue
			}
			expanded = true
			words = append(words, variants...)
		}
		redirs := make([]redirection, 0, len(b.seg.redirs))
		for i, r := range b.seg.redirs {
			variants, ok := rd.bracesOf(b.seg.redirTargets[i], r.target, len(redirs))
			if rd.why != "" {
				return
			}
			if !ok {
				redirs = append(redirs, r)
				continue
			}
			expanded = true
			for _, variant := range variants {
				redirs = append(redirs, redirection{fd: r.fd, op: r.op, target: variant})
			}
		}
		if expanded {
			rd.segments = append(rd.segments, &segment{words: words, redirs: redirs})
		}
	}
}

// bracesOf is the words one tree word spells out under brace expansion, and whether it holds one. `already` is how many words the command has spelled out so far.
func (rd *reader) bracesOf(w *syntax.Word, printed string, already int) ([]string, bool) {
	// A word with no `{` and a comma or `..` has no expansion, and splitting a word with hundreds of braces is quadratic in the parser, so one is not read.
	if w == nil || !strings.Contains(printed, "{") || !strings.Contains(printed, ",") && !strings.Contains(printed, "..") {
		return nil, false
	}
	if strings.Count(printed, "{") > maxBraces {
		rd.why = "a word holds more braces than this parser expands, so what it runs cannot be read from the line"
		return nil, false
	}
	if !hasBraces(w) {
		return nil, false
	}
	var out []string
	for variant, err := range expand.BracesSeq(nil, w) {
		if err != nil || len(out) >= maxBraceWords || already+len(out) > 4*maxBraceWords {
			rd.why = "the command's brace expansions spell out more words than this parser follows, so what it runs cannot be read from the line"
			return nil, false
		}
		out = append(out, rd.print(variant))
	}
	return out, true
}

// hasBraces reports whether a word holds a brace expansion, splitting it into its parts first (the parser leaves braces as text).
func hasBraces(w *syntax.Word) bool {
	syntax.SplitBraces(w)
	for _, part := range w.Parts {
		if _, ok := part.(*syntax.BraceExp); ok {
			return true
		}
	}
	return false
}

// subscriptBuiltins are the builtins that take a name with a subscript and expand it: `declare 'a[$(rm -rf y)]=1'`, `unset 'a[$(rm -rf y)]'`, `read 'a[$(rm -rf y)]'` run the substitution
// (checked in bash 3.2 and 5.2: `export` and `readonly` do not, and a `printf -v` or `test -v` does in 5.2 and is no builtin there before). `printf` and `test` are asked by name, whatever
// their flags, as is `[`.
var subscriptBuiltins = map[string]bool{
	"declare": true, "typeset": true, "local": true, "unset": true, "read": true, "printf": true, "test": true, "[": true, "let": true,
}

// inertText is the text of a word that the shell does not expand: its literals with the backslashes undone, what single quotes hold, an ANSI-C string decoded, and an expansion as a
// single control character. A `$(` in it is not a substitution the parser found; it is text an evaluator may expand later.
func inertText(w *syntax.Word) string {
	var sb strings.Builder
	var parts func(ps []syntax.WordPart, double bool)
	parts = func(ps []syntax.WordPart, double bool) {
		for _, part := range ps {
			switch p := part.(type) {
			case *syntax.Lit:
				sb.WriteString(unescape(p.Value, double))
			case *syntax.SglQuoted:
				if p.Dollar {
					if decoded, err := expand.Literal(&expand.Config{}, &syntax.Word{Parts: []syntax.WordPart{p}}); err == nil {
						sb.WriteString(decoded)
						continue
					}
				}
				sb.WriteString(p.Value)
			case *syntax.DblQuoted:
				parts(p.Parts, true)
			default:
				sb.WriteByte(1)
			}
		}
	}
	parts(w.Parts, false)
	return sb.String()
}

func holdsSubstitution(text string) bool {
	return strings.Contains(text, "$(") || strings.Contains(text, "`")
}

// deferredSubscript reports whether text holds a subscript with a substitution in it: a `[` with a `$(` or a backtick after it.
func deferredSubscript(text string) bool {
	at := strings.IndexByte(text, '[')
	return at >= 0 && holdsSubstitution(text[at:])
}
