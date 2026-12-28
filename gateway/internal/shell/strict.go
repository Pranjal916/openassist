package shell

import (
	"slices"
	"strings"

	"openassist/gateway/internal/childenv"

	"mvdan.cc/sh/v3/syntax"
)

// THE STRICT READER (docs/specs/shell-allowlist.md). The reader in shell.go asks "does this line hold a spelling I know is bad?" and every review finds one more. This one asks
// "can I name every program this line runs and every option it gives them?". If yes the rails apply as before; if no the line pauses, so a spelling nobody thought of lands on "no"
// by default with no code change.
//
// It is a closed-world walk over the parse tree: each node type is handled or pauses, and so does each word that is neither literal nor provably an operand (strict_words.go), each
// program the table does not list (strict_table.go), and each option a listed program is not known to take. Both products this borrows from say command-text rules are no security
// boundary; neither is this, and on a bare host the cost of a pause is a tap.
//
// It is rolled out in phases (docs/specs/shell-allowlist.md, "What ships today: shadow"): first beside today's reader with its verdict only recorded, then asked as well, and only then is the spelling code in
// shell.go deleted. This file has no caller of its own and changes no decision.

// StrictAction is who answers a pause (docs/specs/shell-allowlist.md, "What a pause says"): a computed word is bounced to the agent to be written plainly, anything else asks the owner.
type StrictAction string

const (
	StrictAsk    StrictAction = "ask"
	StrictBounce StrictAction = "bounce"
)

// The reasons a line pauses. They are written to the audit row, so each is a stable id.
const (
	ReasonComputedName   = "computed-name"
	ReasonComputedWord   = "computed-word"
	ReasonUnknownOption  = "unknown-option"
	ReasonExecOption     = "exec-option"
	ReasonComputedLine   = "computed-line"
	ReasonScriptNotRead  = "script-not-read"
	ReasonArithName      = "arith-name"
	ReasonUnknownProgram = "unknown-program"
	ReasonNotOnLine      = "program-not-on-line"
	ReasonEnvName        = "env-name"
	ReasonUnreadable     = "unreadable"
)

// bounced are the reasons answered to the agent: each has a respelling that reads as a fully read line.
var bounced = map[string]string{
	ReasonComputedName: "write the program's name out instead of building it",
	ReasonComputedWord: "write the value on the line, or give it a literal prefix such as ./ or origin/, or put -- before it",
	ReasonComputedLine: "write the command line out instead of building it",
	ReasonArithName:    "use a number, or a name this line sets to a number",
}

// StrictVerdict is what the reader made of a line. The zero value is a line read to the end.
type StrictVerdict struct {
	Paused  bool
	Action  StrictAction
	Reason  string // one of the Reason ids
	Program string // the program's name, and for an unknown option or subcommand that word; never an argument's value
	// What the whole line says, whichever pause came first (a verdict keeps only the first, and a command the reader pauses on may stand ahead of the one that matters). The live backstop
	// (strict_backstop.go) reads these three and nothing else of them:
	//
	//	Builds      some word of the line is built by the line itself (a name it expands that the line binds, a positional or array parameter, a default or slice, a substitution), not looked up in
	//	            the environment. An answer about the line and not the word that paused, so it errs toward true (`x=$(date); git pull origin "$b"`).
	//	GitWord     a computed word of git paused somewhere in the line.
	//	Unreadable  the line could not be read somewhere (a panic in the read, a node the walk does not know, no fixed point in eight passes).
	Builds     bool
	GitWord    bool
	Unreadable bool
}

// ID is the reason and the program in one string, the form the audit row carries: `computed-word:git`, `unknown-program:gh`.
func (v StrictVerdict) ID() string {
	if !v.Paused {
		return ""
	}
	if v.Program == "" {
		return v.Reason
	}
	return v.Reason + ":" + v.Program
}

// Class is `pass`, `ask` or `bounce`: the column a shadow comparison groups by.
func (v StrictVerdict) Class() string {
	if !v.Paused {
		return "pass"
	}
	return string(v.Action)
}

// Hint is the respelling an agent is told when a pause is bounced, and empty for one the owner is asked.
func (v StrictVerdict) Hint() string {
	if v.Paused && v.Action == StrictBounce {
		return bounced[v.Reason]
	}
	return ""
}

// StrictOptions are what the caller knows that the line does not.
type StrictOptions struct {
	// Env answers for the names the child's environment gives (childenv.Env.Lookup). A name it answers is known, as long as the line never binds it.
	Env func(string) (string, bool)
	// Learned are the rows the owner taught: a literal program name and subcommand prefix, each remaining word literal or operand-proven (LearnedAllows).
	Learned [][]string
}

// ReadStrictInChild is ReadStrict against the environment a child of this process is given: the names that environment gives are known, and no others.
func ReadStrictInChild(line string) StrictVerdict {
	return ReadStrict(line, StrictOptions{Env: childenv.Child().Lookup})
}

// ReadStrict reads a line and says whether every program, option and word of it was read. A panic anywhere in it is a line not read.
func ReadStrict(line string, o StrictOptions) (verdict StrictVerdict) {
	defer func() {
		if recover() != nil {
			verdict = StrictVerdict{Paused: true, Action: StrictAsk, Reason: ReasonUnreadable, Unreadable: true}
		}
	}()
	st := &strictState{deny: map[string]bool{}}
	// Which names are known depends on every binding of the line, nested lines included, and which nested lines can be read depends on which names are known: so the walk is repeated
	// with the names it found unfit struck out until a walk strikes nothing more (each pass can only add to what is struck, so this ends).
	for range maxStrictPasses {
		st.begin()
		r := &strictReader{o: o, st: st, values: map[string][]string{}, funcs: map[string]bool{}}
		r.line(line, 0, false)
		r.checkArithNames()
		st.builds = st.nonPlain
		for name := range st.uses {
			st.builds = st.builds || st.sites[name] != nil
		}
		changed := false
		for name, site := range st.sites {
			if !site.knowable() && !st.deny[name] {
				st.deny[name], changed = true, true
			}
		}
		if site := st.sites["IFS"]; site != nil && !st.ifs {
			st.ifs, changed = true, true
		}
		if st.sawTaint && !st.tainted {
			st.tainted, changed = true, true
		}
		if !changed {
			if st.verdict != nil {
				v := *st.verdict
				v.Builds, v.GitWord, v.Unreadable = st.builds, st.sawGitWord, st.sawUnreadable
				return v
			}
			return StrictVerdict{}
		}
	}
	return StrictVerdict{Paused: true, Action: StrictAsk, Reason: ReasonUnreadable, Unreadable: true}
}

const maxStrictPasses = 8

// strictState is what one pass, and every nested line of it, shares.
type strictState struct {
	deny    map[string]bool // names that are never known: more than one binding, or a binding that is no plain literal
	ifs     bool            // IFS is bound somewhere: no unquoted expansion is one field
	tainted bool            // a binding names its target by computation (a nameref, `read "$n"`): no name is known

	sites      map[string]*bindSite
	arithNames []string // names an arithmetic expression reads, checked against every binding once the pass is over
	verdict    *StrictVerdict
	sawTaint   bool

	// What a pass saw of where its words' values come from (StrictVerdict.Builds): the plain names it expanded, checked against the bindings once the pass is over (a function body reads a name
	// the line binds after it), and whether it expanded anything but a plain name.
	uses     map[string]bool
	nonPlain bool
	builds   bool
	// Every pause of a pass is noted here, the first of them or not (StrictVerdict.GitWord, StrictVerdict.Unreadable).
	sawGitWord    bool
	sawUnreadable bool
}

func (st *strictState) begin() {
	st.sites, st.arithNames, st.verdict, st.sawTaint = map[string]*bindSite{}, nil, nil, false
	st.uses, st.nonPlain, st.builds = map[string]bool{}, false, false
	st.sawGitWord, st.sawUnreadable = false, false
}

// bindSite counts the places a name is bound.
type bindSite struct {
	n        int
	plainLit bool // the one binding is `name=literal` as a statement of its own
	forLit   bool // the one binding is a `for` over literals
	ints     int  // how many bindings give an integer
}

func (s *bindSite) knowable() bool { return s.n == 1 && (s.plainLit || s.forLit) }

// strictReader is the walk over one line. A nested line (`bash -c`, `eval`) gets a reader of its own over the same state, so a binding anywhere counts against a name everywhere.
type strictReader struct {
	o      StrictOptions
	st     *strictState
	values map[string][]string // names known at this point of this line
	funcs  map[string]bool     // functions this line defined at statement level
	depth  int
	// tailUnknown: the command being read is the tail of a wrapper that appends words from standard input (xargs).
	tailUnknown bool
}

// pause records the first reason the line cannot be read; the walk goes on, so every binding is still counted.
func (r *strictReader) pause(action StrictAction, reason, program string) {
	switch {
	case reason == ReasonUnreadable:
		r.st.sawUnreadable = true
	case reason == ReasonComputedWord && (program == "git" || strings.HasPrefix(program, "git ")):
		r.st.sawGitWord = true
	}
	if r.st.verdict == nil {
		if reason != ReasonEnvName { // an env name is one of the closed lists (envLabel), whose upper case is not a secret's
			program = auditLabel(program)
		}
		r.st.verdict = &StrictVerdict{Paused: true, Action: action, Reason: reason, Program: program}
	}
}

func (r *strictReader) bounce(reason, program string) { r.pause(StrictBounce, reason, program) }
func (r *strictReader) ask(reason, program string)    { r.pause(StrictAsk, reason, program) }

// bind counts a binding of name, and holds one of the names that pick which code a program runs.
func (r *strictReader) bind(name string, plainLit, forLit, isInt bool) {
	r.checkEnv(name, "$")
	r.record(name, plainLit, forLit, isInt)
}

// record counts a binding of name. A computed target taints every name.
func (r *strictReader) record(name string, plainLit, forLit, isInt bool) {
	site := r.st.sites[name]
	if site == nil {
		site = &bindSite{}
		r.st.sites[name] = site
	}
	site.n++
	site.plainLit, site.forLit = plainLit, forLit
	if isInt {
		site.ints++
	}
}

func (r *strictReader) taint() { r.st.sawTaint = true }

// line reads one command line: the top level of a call, or a nested line a shell, `eval` or `watch` was handed. shared: an `eval`, which runs in this shell, so what is known here is known there.
func (r *strictReader) line(text string, depth int, shared bool) {
	if depth > maxNestDepth {
		r.ask(ReasonUnreadable, "")
		return
	}
	if strings.ContainsAny(text, "\r\x00") || len(text) > maxLineBytes || strings.Count(text, "(") > maxParens || nestsTooDeep(text) {
		r.ask(ReasonUnreadable, "")
		return
	}
	file, err := parseLine(text)
	if err != nil || badComment(file, text) {
		r.ask(ReasonUnreadable, "")
		return
	}
	inner := r
	if depth > 0 {
		inner = &strictReader{o: r.o, st: r.st, values: map[string][]string{}, funcs: map[string]bool{}, depth: depth}
		if shared {
			inner.values, inner.funcs = r.values, r.funcs
		}
	}
	defer func() {
		if recover() != nil { // a node the walk does not know is a line not read
			r.ask(ReasonUnreadable, "")
		}
	}()
	inner.stmts(file.Stmts, true)
}

// maxNestOpeners bounds, before the parser sees a line, how many of each opener the line may hold: `{` (a block, `${`), `!` (a negation, in `[[` and in arithmetic) and each keyword that
// opens a compound command. The parser recurses once per level, so its stack grows with the nesting, and a Go stack overflow is fatal to the process. The size bound alone leaves about
// 30,000 levels (measured: 64 MB of stack at the size bound, against a 1 GB limit); the count caps the depth at this, as maxParens does for parentheses. It counts every spelling, a
// quoted one included, so it can only pause more.
const maxNestOpeners = 4096

var nestKeywords = map[string]bool{"if": true, "while": true, "until": true, "for": true, "select": true, "case": true}

// nestsTooDeep reports whether a line holds more than maxNestOpeners of any one opener.
func nestsTooDeep(text string) bool {
	if strings.Count(text, "{") > maxNestOpeners || strings.Count(text, "!") > maxNestOpeners {
		return true
	}
	keywords, start := 0, -1
	for i := 0; i <= len(text); i++ {
		if i < len(text) && text[i] >= 'a' && text[i] <= 'z' {
			if start < 0 {
				start = i
			}
			continue
		}
		if start >= 0 && nestKeywords[text[start:i]] {
			keywords++
		}
		start = -1
	}
	return keywords > maxNestOpeners
}

// badComment reports a comment a shell and the parser may not end at the same place (the rule parse.go keeps for the old reader).
func badComment(file *syntax.File, src string) bool {
	bad := false
	syntax.Walk(file, func(n syntax.Node) bool {
		if c, ok := n.(*syntax.Comment); ok {
			at := int(c.Hash.Offset())
			if strings.Contains(c.Text, "\\\n") || at > 0 && at <= len(src) && !strings.ContainsRune(" \t\n", rune(src[at-1])) {
				bad = true
			}
		}
		return !bad
	})
	return bad
}

func (r *strictReader) stmts(list []*syntax.Stmt, top bool) {
	for _, s := range list {
		r.stmt(s, top)
	}
}

// stmt reads one statement. top: it is a statement of the line's own list (or the left of an && chain there), which runs in this shell in the order written; a function defined there is
// one the line may call by name.
func (r *strictReader) stmt(s *syntax.Stmt, top bool) {
	for _, redir := range s.Redirs {
		r.redirect(redir)
	}
	if s.Background || s.Coprocess {
		top = false
	}
	switch c := s.Cmd.(type) {
	case nil:
	case *syntax.CallExpr:
		r.call(c, s, top)
	case *syntax.BinaryCmd:
		left := top && (c.Op == syntax.AndStmt || c.Op == syntax.OrStmt)
		r.stmt(c.X, left)
		r.stmt(c.Y, false)
	case *syntax.Subshell:
		r.stmts(c.Stmts, false)
	case *syntax.Block:
		r.stmts(c.Stmts, top)
	case *syntax.IfClause:
		for ic := c; ic != nil; ic = ic.Else {
			r.stmts(ic.Cond, false)
			r.stmts(ic.Then, false)
		}
	case *syntax.WhileClause:
		r.stmts(c.Cond, false)
		r.stmts(c.Do, false)
	case *syntax.ForClause:
		r.forClause(c)
	case *syntax.CaseClause:
		r.scan(c.Word)
		for _, item := range c.Items {
			for _, p := range item.Patterns {
				r.scan(p)
			}
			r.stmts(item.Stmts, false)
		}
	case *syntax.FuncDecl:
		r.stmt(c.Body, false)
		if c.Name != nil && top {
			r.funcs[c.Name.Value] = true
		}
	case *syntax.ArithmCmd:
		r.arith(c.X)
	case *syntax.LetClause:
		for _, e := range c.Exprs {
			r.arith(e)
		}
	case *syntax.TestClause:
		r.test(c.X)
	case *syntax.DeclClause:
		r.decl(c)
	case *syntax.TimeClause:
		if c.Stmt != nil {
			r.stmt(c.Stmt, false)
		}
	case *syntax.CoprocClause:
		if c.Name != nil {
			r.bindWord(c.Name, "coproc")
		} else {
			r.bind("COPROC", false, false, false)
		}
		if c.Stmt != nil {
			r.stmt(c.Stmt, false)
		}
	default: // a node this reader does not know (TestDecl, anything a parser upgrade adds) is a line not read
		r.ask(ReasonUnreadable, "")
	}
}

// bindWord binds the name a word spells, or taints every name when the word is computed.
func (r *strictReader) bindWord(w *syntax.Word, program string) {
	if sw := r.classify(w); sw.lit && isName(sw.text) {
		r.bind(sw.text, false, false, false)
		return
	}
	r.taint()
	r.bounce(ReasonComputedWord, program)
}

// redirect reads what a redirection computes. Where it writes is the write rail's question and stays there.
func (r *strictReader) redirect(rd *syntax.Redirect) {
	if rd.N != nil && strings.HasPrefix(rd.N.Value, "{") { // `exec {fd}>f` binds fd
		r.bind(strings.Trim(rd.N.Value, "{}"), false, false, true)
	}
	if rd.Word != nil {
		r.scan(rd.Word)
	}
	if rd.Hdoc != nil {
		r.scan(rd.Hdoc)
	}
}

// scan reads the commands and expressions inside a word: a substitution is a line of its own, an arithmetic expansion is read by the arithmetic rule.
func (r *strictReader) scan(n syntax.Node) {
	if w, ok := n.(*syntax.Word); n == nil || ok && w == nil { // an absent part of an expansion (`${c//x/}` has no replacement) is a nil *Word inside a non-nil Node
		return
	}
	syntax.Walk(n, func(x syntax.Node) bool {
		switch p := x.(type) {
		case *syntax.CmdSubst:
			r.sub(p.Stmts)
			return false
		case *syntax.ProcSubst:
			r.sub(p.Stmts)
			return false
		case *syntax.ArithmExp:
			r.arith(p.X)
			return false
		case *syntax.ParamExp:
			r.param(p)
			return false
		}
		return true
	})
}

// sub reads a substitution's commands. They run in a subshell, so nothing in them is statement level.
func (r *strictReader) sub(stmts []*syntax.Stmt) {
	r.depth++
	defer func() { r.depth-- }()
	if r.depth > maxNestDepth {
		r.ask(ReasonUnreadable, "")
		return
	}
	r.stmts(stmts, false)
}

// param reads an expansion's own machinery: an indirect name or `@P` evaluates its value as text, a subscript, offset and length are arithmetic, `:=` binds.
func (r *strictReader) param(p *syntax.ParamExp) {
	if p.Excl {
		r.bounce(ReasonArithName, "")
	}
	if p.Exp != nil {
		switch p.Exp.Op {
		case syntax.AssignUnset, syntax.AssignUnsetOrNull:
			if p.Param != nil {
				r.bind(p.Param.Value, false, false, false)
				r.checkEnv(p.Param.Value, "")
			}
		case syntax.OtherParamOps:
			if p.Exp.Word == nil || !strings.ContainsAny(p.Exp.Word.Lit(), "QEaAUuLKk") || len(p.Exp.Word.Lit()) != 1 {
				r.bounce(ReasonArithName, "") // `${x@P}` runs a command held in the value
			}
		}
		if p.Exp.Word != nil {
			r.scan(p.Exp.Word)
		}
	}
	if p.Repl != nil {
		r.scan(p.Repl.Orig)
		r.scan(p.Repl.With)
	}
	if p.Slice != nil {
		r.arith(p.Slice.Offset)
		r.arith(p.Slice.Length)
	}
	if w, ok := p.Index.(*syntax.Word); ok && (w.Lit() == "@" || w.Lit() == "*") {
		return
	}
	r.arith(p.Index)
}

// forClause binds the loop name. Over literal items its values are known inside the body, and only there.
func (r *strictReader) forClause(c *syntax.ForClause) {
	switch loop := c.Loop.(type) {
	case *syntax.CStyleLoop:
		r.arith(loop.Init)
		r.arith(loop.Cond)
		r.arith(loop.Post)
		r.stmts(c.Do, false)
	case *syntax.WordIter:
		name := loop.Name.Value
		var vals []string
		allLit, allInt := !c.Select && len(loop.Items) > 0, len(loop.Items) > 0
		for _, item := range loop.Items {
			r.scan(item)
			w := r.classify(item)
			allLit = allLit && w.lit
			allInt = allInt && w.lit && isInteger(w.text)
			vals = append(vals, w.text)
		}
		r.bind(name, false, allLit, allInt)
		if allLit {
			r.values[name] = vals
		}
		r.stmts(c.Do, false)
		delete(r.values, name)
	default:
		r.ask(ReasonUnreadable, "")
	}
}

func isInteger(s string) bool {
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

// call reads a simple command: its assignments, then what it runs.
func (r *strictReader) call(c *syntax.CallExpr, s *syntax.Stmt, top bool) {
	pure := len(c.Args) == 0
	plain := pure && len(s.Redirs) == 0 && !s.Negated
	for _, a := range c.Assigns {
		r.assign(a, plain)
	}
	if pure {
		return
	}
	for _, w := range c.Args {
		r.scan(w)
	}
	r.command(c.Args)
}

// assign reads one NAME=value. A prefix assignment binds for one command; it is a binding all the same.
func (r *strictReader) assign(a *syntax.Assign, plain bool) {
	if a.Value != nil {
		r.scan(a.Value)
	}
	if a.Array != nil {
		for _, e := range a.Array.Elems {
			r.arith(e.Index)
			if e.Value != nil {
				r.scan(e.Value)
			}
		}
	}
	r.arith(a.Index)
	if a.Name == nil {
		return
	}
	name := a.Name.Value
	var value strictWord
	if a.Value != nil {
		value = r.classify(a.Value)
	}
	if value.lit || a.Value == nil {
		r.checkEnv(name, value.text)
	} else {
		r.checkEnv(name, "$") // a computed value is never a known-inert program
	}
	literal := plain && !a.Append && a.Index == nil && a.Array == nil && a.Value != nil && value.lit
	r.record(name, literal, false, a.Value != nil && !a.Append && a.Index == nil && r.integerWord(a.Value))
	if literal {
		r.values[name] = []string{value.text}
	}
}

// integerWord reports whether a word is an integer by its form: digits, `$((…))`, `${#x}`, `$?`, or one of the three command forms that print one number.
func (r *strictReader) integerWord(w *syntax.Word) bool {
	if len(w.Parts) != 1 {
		return false
	}
	switch p := w.Parts[0].(type) {
	case *syntax.Lit:
		return isInteger(p.Value)
	case *syntax.ArithmExp:
		return true
	case *syntax.ParamExp:
		return p.Length || p.Param != nil && intSpecials[p.Param.Value] && p.Exp == nil && p.Index == nil
	case *syntax.CmdSubst:
		return integerCommand(p.Stmts)
	}
	return false
}

// integerCommand: `$(… | wc -l)`, `$(wc -l < f)` and `$(date +%s)` print one integer.
func integerCommand(stmts []*syntax.Stmt) bool {
	if len(stmts) != 1 {
		return false
	}
	words := func(c syntax.Command) []string {
		call, ok := c.(*syntax.CallExpr)
		if !ok || len(call.Assigns) > 0 {
			return nil
		}
		var out []string
		for _, w := range call.Args {
			if !plainWord(w) {
				return nil
			}
			out = append(out, w.Lit())
		}
		return out
	}
	s := stmts[0]
	switch c := s.Cmd.(type) {
	case *syntax.BinaryCmd:
		return c.Op == syntax.Pipe && c.Y.Cmd != nil && len(c.Y.Redirs) == 0 && slices.Equal(words(c.Y.Cmd), []string{"wc", "-l"})
	case *syntax.CallExpr:
		w := words(c)
		if slices.Equal(w, []string{"date", "+%s"}) && len(s.Redirs) == 0 {
			return true
		}
		return slices.Equal(w, []string{"wc", "-l"}) && len(s.Redirs) == 1 && s.Redirs[0].Op == syntax.RdrIn
	}
	return false
}

// checkEnv holds a binding of a name that picks which code a program runs (envchange.go keeps the list, and `PS4` and `GIT_DIR` are added here; docs/specs/shell-allowlist.md, "What it still does not close"). A command-valued name may be given a program that runs nothing.
func (r *strictReader) checkEnv(name, value string) {
	if dangerousStrictName(name) {
		if isCommandEnvVar(name) && inertPrograms[value] {
			return
		}
		r.ask(ReasonEnvName, envLabel(name))
	}
}

// envLabel is a held name as the audit row says it: a name from the closed lists, or the prefix of the family `GIT_CONFIG_*` and not the rest of the name, which the line chose.
func envLabel(name string) string {
	for prefix := range dangerousEnvPrefixes {
		if strings.HasPrefix(name, prefix) {
			return prefix
		}
	}
	return name
}

func dangerousStrictName(name string) bool {
	return isDangerousEnvVar(name) || isCommandEnvVar(name) || name == "PS4" || name == "GIT_DIR"
}

// decl reads `declare`, `local`, `export`, `readonly` and `typeset`: every assigned name is a binding. A name with a subscript evaluates the subscript, `-i` evaluates every value as
// arithmetic, and `-n` makes a name a reference to another, which is a binding this reader cannot follow: each pauses.
func (r *strictReader) decl(c *syntax.DeclClause) {
	program := c.Variant.Value
	for _, a := range c.Args {
		switch {
		case a.Name != nil && a.Naked:
			r.record(a.Name.Value, false, false, false)
		case a.Name != nil:
			r.assign(a, false)
		case a.Value == nil:
		default:
			// An option (`-x`), or a word that is quoted so that the parser did not read it as an assignment (`declare "PATH=/e"`).
			r.scan(a.Value)
			w := r.classify(a.Value)
			if !w.lit {
				r.taint()
				r.bounce(ReasonComputedWord, program)
				continue
			}
			if strings.HasPrefix(w.text, "-") {
				if strings.HasPrefix(w.text, "--") {
					continue
				}
				if strings.Contains(w.text, "n") && program != "export" && program != "readonly" {
					r.taint()
					r.ask(ReasonUnknownOption, program+" -n")
				}
				if strings.Contains(w.text, "i") && program != "export" && program != "readonly" {
					r.ask(ReasonUnknownOption, program+" -i")
				}
				continue
			}
			key, value, has := strings.Cut(w.text, "=")
			if !isName(key) {
				r.bounce(ReasonArithName, program) // a subscript is evaluated
				continue
			}
			if has {
				r.checkEnv(key, value)
			}
			r.record(key, false, false, false)
		}
	}
}
