package shell

import (
	"strings"
	"sync"

	"mvdan.cc/sh/v3/expand"
	"mvdan.cc/sh/v3/syntax"
)

// A WORD IS READ BY THE SAME PARSER AS THE LINE IT CAME FROM. The words a segment holds are printed as the parser read them, quotes kept, and three questions are asked of one
// all over this package: what a builtin receives of it (the quotes off, ONE level, `$'…'` decoded), whether the shell computes part of it (`$x`, `$(…)`, `` `…` ``, `$'…'`), and whether
// the shell may cut the result into several words (an expansion outside double quotes). The parser answers each from the word's parts, so a quote, an escape and a nested
// expansion mean here what they mean to bash. A text that is not exactly one word is read conservatively: unchanged, and computed.

// wordInfo is what is asked of a word.
type wordInfo struct {
	// text is the word as a builtin receives it, ONE level: the quotes taken off, a backslash undone before the character it escapes, and what a quote holds kept as written,
	// because that is an inner line's own quoting (`eval 'echo "a b"'` runs `echo "a b"`; `export\ PATH=/e` and `export' 'PATH=/e` are both `export PATH=/e`).
	text string
	// computes: part of the word is an expansion the shell performs, outside single quotes.
	computes bool
	// splits: such an expansion stands outside double quotes, where its result is cut into words (`T='5 sh'` makes `timeout $T …` a shell).
	splits bool
}

// maxWordCache bounds what is remembered, so a hostile line of distinct words costs its length and no more.
const maxWordCache = 4096

var words = struct {
	sync.Mutex
	seen map[string]wordInfo
}{seen: map[string]wordInfo{}}

func infoOf(word string) wordInfo {
	words.Lock()
	info, ok := words.seen[word]
	words.Unlock()
	if ok {
		return info
	}
	info = readWord(word)
	words.Lock()
	if len(words.seen) >= maxWordCache {
		clear(words.seen)
	}
	words.seen[word] = info
	words.Unlock()
	return info
}

func readWord(word string) wordInfo {
	conservative := wordInfo{text: word, computes: strings.ContainsAny(word, "$`"), splits: strings.ContainsAny(word, "$`")}
	var read []*syntax.Word
	err := syntax.NewParser(syntax.Variant(syntax.LangBash)).Words(strings.NewReader(word), func(w *syntax.Word) bool {
		read = append(read, w)
		return len(read) < 2
	})
	if err != nil || len(read) != 1 {
		return conservative
	}
	info := wordInfo{}
	var text strings.Builder
	var visit func(parts []syntax.WordPart, double bool)
	visit = func(parts []syntax.WordPart, double bool) {
		for _, part := range parts {
			switch p := part.(type) {
			case *syntax.Lit:
				text.WriteString(unescape(p.Value, double))
			case *syntax.SglQuoted:
				if p.Dollar {
					// `$'\x53'` is the one letter `S` to bash before any command sees it, so the text is what bash makes of it (ANSI-C quoting, decoded by the parser's own expander): a
					// flag spelled `-$'S'` or `$'-S'` is read as the flag it is. The word stays computed, which keeps every rule that stops on a name or a word bash builds at run time.
					info.computes = true
					if decoded, err := expand.Literal(&expand.Config{}, &syntax.Word{Parts: []syntax.WordPart{p}}); err == nil {
						text.WriteString(decoded)
						continue
					}
					text.WriteString("$")
				}
				text.WriteString(p.Value)
			case *syntax.DblQuoted:
				if p.Dollar {
					info.computes = true
				}
				visit(p.Parts, true)
			default:
				info.computes = true
				info.splits = info.splits || !double
				text.WriteString(word[part.Pos().Offset():part.End().Offset()])
			}
		}
	}
	visit(read[0].Parts, false)
	info.text = text.String()
	return info
}

// unescape takes the backslash off what it escapes: before any character outside quotes, and before only `$`, a backtick, `"`, `\` and a newline inside double quotes.
func unescape(lit string, double bool) string {
	if !strings.Contains(lit, `\`) {
		return lit
	}
	var out strings.Builder
	for i := 0; i < len(lit); i++ {
		if lit[i] == '\\' && i+1 < len(lit) && (!double || strings.IndexByte("$`\"\\\n", lit[i+1]) >= 0) {
			i++
		}
		out.WriteByte(lit[i])
	}
	return out.String()
}

// removeQuotes is a word as a builtin receives it, ONE level (wordInfo.text).
func removeQuotes(word string) string { return infoOf(word).text }

// computes reports whether a word holds an expansion the shell performs outside single quotes.
func computes(word string) bool { return infoOf(word).computes }

// splits reports whether the shell may cut a word into several: it holds an expansion (`$T`, `${T}`, `$(…)`, a backtick) outside double quotes. `T='5 sh'` makes `timeout $T -c …`
// a shell, so no such word is an operand or an option's value. An expansion inside double quotes (`"$T"`, `--signal="$SIG"`) cannot split.
func splits(word string) bool { return infoOf(word).splits }
