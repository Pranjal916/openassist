package shell

import (
	"strings"

	"mvdan.cc/sh/v3/syntax"
)

// THE OPTION GRAMMAR. A row's options are a list, not a pattern: an option the row does not name pauses (`unknown-option`), one it marks as running something pauses louder (`exec-option`),
// and a word that is computed where an option could stand pauses (`computed-word`), because `"$c"` may be `-c`. The list is written as one string per program:
//
//	-n          a short flag (a cluster `-nq` is read letter by letter)
//	-e=         a short option with a value, glued (`-efoo`) or the next word
//	-i?         a short option whose value, if any, is glued
//	--color     a long flag (`--color=always` is read as a flag with a glued value)
//	--regexp=   a long option with a value, after `=` or the next word
//	-name=      a single-dash long option (find's), the whole word; the row then has no clusters
//	+x          a plus flag (a shell's `+e`); a row with none reads `+x` as an operand (`date +%s`)
//	!-I=        an option that runs a command: a pause whatever stands after it; a long one is also held by any abbreviation of it
//	>-exec      an option that carries a command up to a literal `;` or `+`, which is read as a command of its own (find)
//	--          the program honours `--`: what follows is operands
type optKind uint8

const (
	optFlag optKind = iota + 1
	optValue
	optOptional
)

type optSet struct {
	opts     map[string]optKind
	exec     map[string]bool
	runs     map[string]bool
	plus     map[string]optKind
	dashdash bool
	clusters bool
}

// spec parses a row's option list.
func spec(s string) *optSet {
	set := &optSet{opts: map[string]optKind{}, exec: map[string]bool{}, runs: map[string]bool{}, clusters: true}
	for _, tok := range strings.Fields(s) {
		kind := optFlag
		execTok, runTok := false, false
		if strings.HasPrefix(tok, "!") {
			execTok, tok = true, tok[1:]
		} else if strings.HasPrefix(tok, ">") {
			runTok, tok = true, tok[1:]
		}
		switch {
		case strings.HasSuffix(tok, "="):
			kind, tok = optValue, strings.TrimSuffix(tok, "=")
		case strings.HasSuffix(tok, "?"):
			kind, tok = optOptional, strings.TrimSuffix(tok, "?")
		}
		switch {
		case tok == "--":
			set.dashdash = true
		case strings.HasPrefix(tok, "+"):
			if set.plus == nil {
				set.plus = map[string]optKind{}
			}
			set.plus[tok] = kind
		default:
			set.opts[tok] = kind
			if execTok {
				set.exec[tok] = true
			}
			if runTok {
				set.runs[tok] = true
			}
			if !strings.HasPrefix(tok, "--") && len(tok) > 2 && !execTok {
				set.clusters = false
			}
		}
	}
	return set
}

// optVal is a valued option the engine read.
type optVal struct {
	name  string
	value strictWord
}

// optResult is what the engine read of a word list.
type optResult struct {
	operands []strictWord
	vals     []optVal
	flags    map[string]bool
	rest     []*syntax.Word // in stop mode: the words from the first operand on
	ok       bool           // false: the line was paused
	// leadVals is how many valued options came before the first operand, which is where an option parser that does not permute (BSD getopt) stops: `sed -n 'w /x' -e p f` is a script
	// and three files to BSD sed and a file and a script to GNU sed (readScript).
	leadVals int
}

func (res *optResult) val(names ...string) (strictWord, bool) {
	for _, v := range res.vals {
		for _, n := range names {
			if v.name == n {
				return v.value, true
			}
		}
	}
	return strictWord{}, false
}

// maxLabel bounds each word of an audit label. The longest program names a room runs are about twenty-two characters (`docker-credential-pass`); a key or a token is longer, or it does not
// read as a name (labelFits).
const maxLabel = 24

// safeLabel is a program and an option name for an audit row: names only, so no argument's value rides along. A program or option that is no name (a word that could be a secret, one past
// maxLabel, one with a character a name does not have) is `other`, or left off.
func safeLabel(prog, opt string) string {
	opt, _, _ = strings.Cut(opt, "=")
	if auditLabel(prog) != prog {
		return "other"
	}
	if opt == "" || !labelFits(opt) {
		return prog
	}
	return prog + " " + opt
}

// auditLabel is a label as it may stand on the audit row: each space-separated word must be a name, or the whole label is `other`. The one place a verdict is made applies it
// (strictReader.pause), so a caller that forgets safeLabel still cannot put a word of the line on the row.
func auditLabel(label string) string {
	if label == "" {
		return ""
	}
	for _, word := range strings.Split(label, " ") {
		if !labelFits(word) {
			return "other"
		}
	}
	return label
}

// labelFits reports whether a word is a program, subcommand or option name: letters, digits and `-+_.`, at most maxLabel of them, and nothing a secret looks like. A name is lower case
// with a few digits; a key is not: it mixes upper case and digits, alternates letters and digits the way a random string does, or is a long run of hex. The row's writer applies
// digest.HasSecretShape on top (policy/shell_reader.go), which knows the providers' prefixes.
func labelFits(s string) bool {
	if s == "" || len(s) > maxLabel {
		return false
	}
	const none, letter, digit = 0, 1, 2
	kind := func(c byte) int {
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z':
			return letter
		case c >= '0' && c <= '9':
			return digit
		}
		return none
	}
	var upper, digits, flips int
	hex := true
	for i := 0; i < len(s); i++ {
		c, k := s[i], kind(s[i])
		switch {
		case k == none && !strings.ContainsRune("-+_.", rune(c)):
			return false
		case c >= 'A' && c <= 'Z':
			upper++
		case k == digit:
			digits++
		}
		if k == letter && (c|0x20) > 'f' {
			hex = false
		}
		if i > 0 && kind(s[i-1]) != none && k != none && kind(s[i-1]) != k {
			flips++
		}
	}
	return !(upper > 0 && digits > 0) && flips < 4 && !(len(s) >= 12 && hex && digits > 0)
}

// isExec reports whether a long option name, or an abbreviation of two or more letters of one, is an option that runs a command.
func (set *optSet) isExec(name string) bool {
	for e := range set.exec {
		if name == e || strings.HasPrefix(e, "--") && strings.HasPrefix(name, "--") && len(name) > 2 && strings.HasPrefix(e, name) {
			return true
		}
	}
	return false
}

// optParser is one reading of a word list against a row's options.
type optParser struct {
	r     *strictReader
	prog  string
	set   *optSet
	words []*syntax.Word
	stop  bool // a wrapper's: end at the first operand
	i     int
	res   optResult
}

// options reads words against a row's option list. In stop mode (a wrapper's) it ends at the first operand and hands back the words from there on.
func (r *strictReader) options(prog string, set *optSet, words []*syntax.Word, stop bool) optResult {
	p := &optParser{r: r, prog: prog, set: set, words: words, stop: stop, res: optResult{flags: map[string]bool{}, ok: true}}
	afterDash := false
	for ; p.i < len(words) && p.res.ok; p.i++ {
		w := r.classify(words[p.i])
		if afterDash {
			p.addOperand(w)
			continue
		}
		done, dash := p.word(w)
		afterDash = afterDash || dash
		if done {
			break
		}
	}
	return p.res
}

func (p *optParser) fail(action StrictAction, reason, label string) {
	p.r.pause(action, reason, label)
	p.res.ok = false
}

// operand takes a word that is no option; in stop mode it ends the options.
func (p *optParser) operand(w strictWord) (done bool) {
	if p.stop {
		p.res.rest = p.words[p.i:]
		return true
	}
	p.addOperand(w)
	return false
}

func (p *optParser) addOperand(w strictWord) {
	if len(p.res.operands) == 0 {
		p.res.leadVals = len(p.res.vals)
	}
	p.res.operands = append(p.res.operands, w)
}

// word reads one word. done: the options ended here; dash: `--` was read, and what follows is operands.
func (p *optParser) word(w strictWord) (done, dash bool) {
	plus := p.set.plus != nil
	headed := func(s string) bool {
		return strings.HasPrefix(s, "-") || plus && strings.HasPrefix(s, "+") && len(s) > 1
	}
	if w.lit {
		switch {
		case w.text == "--" && p.set.dashdash:
			if p.stop {
				p.res.rest = p.words[p.i+1:]
				return true, true
			}
			return false, true
		case w.text == "-" || !headed(w.text):
			return p.operand(w), false
		}
	} else if !headed(w.prefix) {
		if !w.proven {
			p.fail(StrictBounce, ReasonComputedWord, p.prog)
			return true, false
		}
		return p.operand(w), false
	}
	text := w.text
	if !w.lit {
		text = w.prefix // a glued option: only the literal head is known
		if !w.oneField {
			p.fail(StrictBounce, ReasonComputedWord, p.prog) // an unquoted expansion may be several options
			return true, false
		}
	}
	if strings.HasPrefix(text, "--") {
		p.long(w, text)
	} else {
		p.dash(w, text)
	}
	return !p.res.ok, false
}

// long reads `--name`, `--name=value` and `--name value`.
func (p *optParser) long(w strictWord, text string) {
	name, glued, hasValue := strings.Cut(text, "=")
	if !w.lit && !hasValue {
		p.fail(StrictBounce, ReasonComputedWord, p.prog) // the option's own name is computed
		return
	}
	if p.set.isExec(name) {
		p.fail(StrictAsk, ReasonExecOption, safeLabel(p.prog, name))
		return
	}
	kind, known := p.set.opts[name]
	if !known {
		p.fail(StrictAsk, ReasonUnknownOption, safeLabel(p.prog, name))
		return
	}
	p.res.flags[name] = true
	switch {
	case hasValue && w.lit:
		p.res.vals = append(p.res.vals, optVal{name, strictWord{lit: true, text: glued, proven: true, oneField: true}})
	case kind == optValue && !hasValue:
		p.next(name)
	}
}

// next takes the following word as an option's value: any one-field word, which is data whatever it spells.
func (p *optParser) next(opt string) {
	if p.i+1 >= len(p.words) {
		return // the program reports the missing value
	}
	v := p.r.classify(p.words[p.i+1])
	if !v.oneField {
		p.fail(StrictBounce, ReasonComputedWord, p.prog)
		return
	}
	p.i++
	p.res.vals = append(p.res.vals, optVal{opt, v})
}

// dash reads a word that opens with one dash, or with a plus a row reads: a single-dash long option, an option that carries a command, or a cluster of short ones.
func (p *optParser) dash(w strictWord, text string) {
	set := p.set
	// An option that runs a command is held by its prefix (`-TT`, `-delete`).
	for e := range set.exec {
		if !strings.HasPrefix(e, "--") && strings.HasPrefix(text, e) && len(e) > 2 {
			p.fail(StrictAsk, ReasonExecOption, safeLabel(p.prog, e))
			return
		}
	}
	if set.runs[text] && w.lit { // find -exec CMD ... ;
		p.res.flags[text] = true
		end := p.i + 1
		for end < len(p.words) {
			// A `;`, or a `+` right after a `{}`: any other `+` is an argument (findActionEnd).
			if t := p.r.classify(p.words[end]); t.lit && (t.text == ";" || !findAsks(text) && t.text == "+" && end > p.i+1 && p.r.classify(p.words[end-1]).text == "{}") {
				break
			}
			end++
		}
		if tail := p.words[p.i+1 : end]; len(tail) > 0 {
			p.r.command(tail)
		}
		p.i = end
		return
	}
	if !set.clusters {
		name, glued, hasValue := strings.Cut(text, "=")
		kind, known := set.opts[name]
		if !known {
			p.fail(StrictAsk, ReasonUnknownOption, safeLabel(p.prog, name))
			return
		}
		p.res.flags[name] = true
		switch {
		case hasValue && w.lit:
			p.res.vals = append(p.res.vals, optVal{name, strictWord{lit: true, text: glued, proven: true, oneField: true}})
		case kind == optValue && !hasValue:
			p.next(name)
		}
		return
	}
	sign, letters := text[:1], text[1:]
	for at := 0; at < len(letters); at++ {
		key := sign + letters[at:at+1]
		if sign == "-" && set.exec[key] {
			p.fail(StrictAsk, ReasonExecOption, safeLabel(p.prog, key))
			return
		}
		var kind optKind
		var known bool
		if sign == "+" {
			kind, known = set.plus[key]
		} else {
			kind, known = set.opts[key]
		}
		if !known {
			p.fail(StrictAsk, ReasonUnknownOption, safeLabel(p.prog, key))
			return
		}
		p.res.flags[key] = true
		if kind == optFlag {
			continue
		}
		// The rest of the cluster, glued computed text included, is the value; with nothing left a valued option takes the next word.
		if rest := letters[at+1:]; rest != "" || !w.lit {
			if rest != "" || w.lit {
				p.res.vals = append(p.res.vals, optVal{key, strictWord{lit: w.lit, text: rest, proven: true, oneField: w.oneField}})
			}
		} else if kind == optValue {
			p.next(key)
		}
		return
	}
	if !w.lit {
		p.fail(StrictBounce, ReasonComputedWord, p.prog) // a computed letter after the flags: `-q"$x"` may be `-c`
	}
}
