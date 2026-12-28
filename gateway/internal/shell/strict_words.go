package shell

import (
	"strings"

	"mvdan.cc/sh/v3/syntax"
)

// THE STRICT READER'S WORDS (docs/specs/shell-allowlist.md, "Three kinds of word"). A word is one of three kinds, decided from the parse tree and never from text:
//
//	literal         plain and quoted text only: no `$`, backtick, glob, brace, `~` or `$'…'`.
//	operand-proven  computed, but provably one field that is no option: it opens with a literal that is not `-` or `+` and holds no unquoted expansion
//	                (`"origin/$b"`, `"./$d"`, `src/*.go`), or every name in it is KNOWN and its text opens with neither.
//	computed        everything else: `"$@"` and `"${a[@]}"` anywhere in it (they make new fields even inside quotes), a word that opens with an empty quote, `*?[` or `{`.
//
// Whether a word may stand after `--` or as an option's value is the caller's question, since a word there is data whatever it is.

type strictWord struct {
	// lit: a literal; text is what the shell hands the program. For any other word text is only a best reading.
	lit  bool
	text string
	// proven: operand-proven by either rule (a literal is proven).
	proven bool
	// oneField: the shell makes exactly one word of it: no unquoted expansion, glob or brace, and no `"$@"`.
	oneField bool
	// known: every expansion in it is a known name, and these are the texts it can come to (one, unless a loop over literals binds a name).
	known []string
	// prefix is the literal text before the first part that is not literal, for a glued option (`--depth="$n"`).
	prefix string
}

// dashes reports whether a text opens like an option.
func dashes(text string) bool { return strings.HasPrefix(text, "-") || strings.HasPrefix(text, "+") }

// isName reports whether text is a plain shell identifier.
func isName(text string) bool {
	if text == "" {
		return false
	}
	for i := 0; i < len(text); i++ {
		c := text[i]
		if c == '_' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || i > 0 && c >= '0' && c <= '9' {
			continue
		}
		return false
	}
	return true
}

// hasGlob reports whether an unquoted literal holds an unescaped glob character.
func hasGlob(raw string) bool {
	for i := 0; i < len(raw); i++ {
		switch raw[i] {
		case '\\':
			i++
		case '*', '?', '[':
			return true
		}
	}
	return false
}

// classify reads one word. It splits brace expansions first (the parser leaves them as text), which rewrites the word in place.
func (r *strictReader) classify(w *syntax.Word) strictWord {
	syntax.SplitBraces(w)
	var (
		lit      = true
		multi    bool   // "$@"-like: new fields even inside quotes
		glob     bool   // an unquoted glob or brace: the result may be several fields
		unknown  bool   // an unquoted expansion whose value the line does not know: cut into fields at run time
		expands  bool   // any unquoted expansion, known or not
		known    = true // every expansion is a known name
		opening  byte   // the first character, when a literal one is certain
		first    = true
		prefix   strings.Builder
		inPrefix = true
		text     strings.Builder
		texts    = []string{""}
	)
	head := func(s string) { // called for the word's first part only
		if first && s != "" {
			opening = s[0]
		}
		first = false
	}
	add := func(s string) {
		text.WriteString(s)
		if inPrefix {
			prefix.WriteString(s)
		}
		for i := range texts {
			texts[i] += s
		}
	}
	computed := func() { lit, known, inPrefix = false, false, false; head("") }

	var visit func(parts []syntax.WordPart, dq bool)
	visit = func(parts []syntax.WordPart, dq bool) {
		for i, part := range parts {
			switch p := part.(type) {
			case *syntax.Lit:
				if !dq && hasGlob(p.Value) {
					head(p.Value)
					lit, glob, known, inPrefix = false, true, false, false
					continue
				}
				v := unescape(p.Value, dq)
				if !dq && i == 0 && first && strings.HasPrefix(v, "~") {
					lit, known, inPrefix = false, false, false // a tilde is an expansion; it opens with `~`, which is no option
				}
				head(v)
				add(v)
			case *syntax.SglQuoted:
				if p.Dollar {
					computed()
					continue
				}
				head(p.Value)
				add(p.Value)
			case *syntax.DblQuoted:
				if p.Dollar {
					computed()
					continue
				}
				if len(p.Parts) == 0 {
					head("") // an empty quote at the head leaves nothing literal to open the word with
					continue
				}
				visit(p.Parts, true)
			case *syntax.ParamExp:
				head("")
				lit, inPrefix = false, false
				r.noteUse(p)
				if dq && r.multiField(p) {
					multi = true
				}
				vals, ok := r.knownValues(p)
				if !dq {
					expands = true
					unknown = unknown || !ok
				}
				if !ok || len(texts)*len(vals) > 32 {
					known = false
					continue
				}
				next := make([]string, 0, len(texts)*len(vals))
				for _, t := range texts {
					for _, v := range vals {
						next = append(next, t+v)
					}
				}
				texts = next
			case *syntax.ProcSubst:
				// `<(cmd)` is one path, `/dev/fd/N`: no option, one field.
				if first {
					opening, first = '/', false
				}
				lit, known, inPrefix = false, false, false
			case *syntax.CmdSubst, *syntax.ArithmExp:
				computed()
				r.st.nonPlain = true
				if !dq {
					expands, unknown = true, true
				}
			case *syntax.BraceExp:
				// Every word it spells opens with what stands before it; what stands inside decides whether it expands.
				head("")
				lit, known, inPrefix, glob = false, false, false, true
				for _, elem := range p.Elems {
					if !plainWord(elem) {
						expands, unknown = true, true
					}
				}
			default: // an extended glob
				computed()
				glob = true
			}
		}
	}
	visit(w.Parts, false)

	out := strictWord{lit: lit, text: text.String(), prefix: prefix.String()}
	out.oneField = !multi && !glob && !unknown
	if lit {
		out.proven, out.oneField = true, !multi
		return out
	}
	spaced := func(t string) bool { return strings.ContainsAny(t, " \t\n*?[") }
	if known && !glob && expands {
		for _, t := range texts {
			if spaced(t) || r.st.ifs {
				out.oneField = false
			}
		}
	}
	switch {
	case multi:
	case opening != 0 && opening != '-' && opening != '+' && !strings.ContainsRune("*?[{", rune(opening)) && !expands:
		out.proven = true // a literal opens it, and no unquoted expansion can cut it into fields
	case known && !glob:
		out.proven = !r.st.ifs || !expands
		for _, t := range texts {
			if t == "" || dashes(t) || expands && spaced(t) {
				out.proven = false
			}
		}
		if out.proven {
			out.text = texts[0]
		}
	}
	if known && !glob {
		out.known = texts
	}
	return out
}

// plainWord reports whether a word is literal text only.
func plainWord(w *syntax.Word) bool {
	for _, part := range w.Parts {
		switch p := part.(type) {
		case *syntax.Lit:
			if hasGlob(p.Value) {
				return false
			}
		case *syntax.SglQuoted:
			if p.Dollar {
				return false
			}
		case *syntax.DblQuoted:
			if p.Dollar {
				return false
			}
			for _, inner := range p.Parts {
				if _, ok := inner.(*syntax.Lit); !ok {
					return false
				}
			}
		default:
			return false
		}
	}
	return true
}

// multiField reports whether a quoted expansion still makes more than one word: `"$@"`, `"${a[@]}"`, `"${@:2}"` and the prefix-name forms.
func (r *strictReader) multiField(p *syntax.ParamExp) bool {
	if p.Param != nil && p.Param.Value == "@" || p.Names == syntax.NamesPrefixWords {
		return true
	}
	if w, ok := p.Index.(*syntax.Word); ok && w.Lit() == "@" {
		return true
	}
	return false
}

// noteUse records where an expansion's value comes from (StrictVerdict.Builds): a plain `$name` is a name to look up once the pass is over, and anything else (`$@`, `$1`, `${a[@]}`, `${c:--c}`, a
// slice, a replacement) is built by the line. The shapes that count as plain are the ones knownValues reads.
func (r *strictReader) noteUse(p *syntax.ParamExp) {
	plain := p.Param != nil && p.Flags == nil && !p.Excl && !p.Length && !p.Width && !p.IsSet && p.Index == nil && p.Slice == nil && p.Repl == nil && p.Names == 0 && p.Exp == nil && p.NestedParam == nil
	switch {
	case plain && intSpecials[p.Param.Value]:
	case plain && isName(p.Param.Value):
		if r.st.uses == nil { // a reader built by a test, outside ReadStrict's passes
			r.st.uses = map[string]bool{}
		}
		r.st.uses[p.Param.Value] = true
	default:
		r.st.nonPlain = true
	}
}

// intSpecials are the parameters that are always a non-negative integer.
var intSpecials = map[string]bool{"?": true, "#": true, "$": true, "!": true}

// knownValues is what a simple expansion (`$b`, `${b}`) is worth when the line gives it values; ok is false for anything else.
func (r *strictReader) knownValues(p *syntax.ParamExp) ([]string, bool) {
	if p.Param == nil || p.Flags != nil || p.Excl || p.Length || p.Width || p.IsSet || p.Index != nil || p.Slice != nil || p.Repl != nil || p.Names != 0 || p.Exp != nil || p.NestedParam != nil {
		return nil, false
	}
	if intSpecials[p.Param.Value] {
		return []string{"0"}, true
	}
	return r.valuesOf(p.Param.Value)
}

// valuesOf is the value set of a known name: a single binding the line made (a literal assignment at statement level before this point, or a `for` over literals around it), or the child
// environment's own when the line never binds the name.
func (r *strictReader) valuesOf(name string) ([]string, bool) {
	if r.st.tainted || r.st.deny[name] {
		return nil, false
	}
	if vals, ok := r.values[name]; ok {
		return vals, true
	}
	if r.st.sites[name] != nil {
		return nil, false
	}
	if name == "PWD" {
		return []string{"/pwd"}, true // the shell sets it to the working directory, which is absolute
	}
	if r.o.Env != nil {
		if v, ok := r.o.Env(name); ok {
			return []string{v}, true
		}
	}
	return nil, false
}
