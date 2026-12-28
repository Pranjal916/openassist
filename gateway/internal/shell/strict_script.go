package shell

import (
	"slices"
	"strings"
	"unicode"
)

// THE SCRIPT SLOT (docs/specs/shell-allowlist.md, "Scripts and a few special readings"). `sed` and `awk` take a program as a word, and the program can run commands (sed's `e` command and `s///e`, awk's `system`, a pipe, `getline`) or write files
// (sed's `w`). A small reader per language strips what cannot run anything (strings, regular expressions, comments) and refuses what can, and refuses what it does not know. A script
// that is computed, or comes from a file (`-f`), is not read at all.
//
// GNU and BSD tools end a regular expression differently when the delimiter stands inside a bracket expression (`s/[/]/x/`); a script on which the two readings disagree is refused.

func (r *strictReader) readScript(name string, kind scriptKind, res optResult) {
	if _, ok := res.val("-f", "--file"); ok || res.flags["-f"] || res.flags["--file"] {
		r.ask(ReasonScriptNotRead, name)
		return
	}
	var scripts []strictWord
	for _, v := range res.vals {
		if v.name == "-e" || v.name == "--expression" {
			scripts = append(scripts, v.value)
		}
	}
	// A parser that stops at the first operand (BSD sed) takes it for the script when no `-e` came before it, and the `-e` scripts after it for files; it is read as a script of its own.
	if len(scripts) > 0 && len(res.operands) > 0 && !slices.ContainsFunc(res.vals[:res.leadVals], func(v optVal) bool { return v.name == "-e" || v.name == "--expression" }) {
		r.readScript(name, kind, optResult{operands: res.operands[:1], flags: map[string]bool{}, ok: true})
	}
	// BSD sed takes `-l` for a flag, so the word after it is its script when no `-e` came first; and a bare `-i` takes the next word for the suffix, so the second operand is the script
	// (`sed -i p 'w /etc/x' f`). Those words are files or a line length to GNU sed, so they pause only when they reach a command that runs or writes.
	if kind == sedScript {
		var bsd []strictWord
		for _, v := range res.vals {
			if v.name == "-l" {
				bsd = append(bsd, v.value)
			}
		}
		if _, suffix := res.val("-i"); res.flags["-i"] && !suffix && len(res.operands) > 1 {
			bsd = append(bsd, res.operands[1])
		}
		for _, w := range bsd {
			if w.lit && sedMayRun(w.text) {
				r.ask(ReasonScriptNotRead, name)
				return
			}
		}
	}
	if len(scripts) == 0 && len(res.operands) > 0 {
		scripts = res.operands[:1]
		// BSD sed takes the in-place suffix as a separate word (`sed -i '' 's/a/b/' f`), which makes the script the second operand; both are read.
		if kind == sedScript && (res.flags["-i"] || res.flags["--in-place"]) && len(res.operands) > 1 && res.operands[0].lit && suffixLike(res.operands[0].text) {
			scripts = res.operands[:2]
		}
	}
	// A script is read as written, or, when a loop over literals or a name the line binds once builds it, as each text it can come to.
	variants := [][]string{nil}
	for _, s := range scripts {
		switch {
		case s.lit:
			for i := range variants {
				variants[i] = append(variants[i], s.text)
			}
		case s.oneField && len(s.known) > 0 && len(variants)*len(s.known) <= 32:
			var next [][]string
			for _, v := range variants {
				for _, k := range s.known {
					next = append(next, append(slices.Clone(v), k))
				}
			}
			variants = next
		default:
			r.bounce(ReasonComputedWord, name)
			return
		}
	}
	for _, texts := range variants {
		if len(texts) == 0 {
			continue
		}
		script := strings.Join(texts, "\n")
		if kind == sedScript && !sedReads(script) || kind == awkScript && !awkReads(script) {
			r.ask(ReasonScriptNotRead, name)
			return
		}
	}
}

// suffixLike reports whether a word could be a backup suffix: empty, or a dot and plain characters.
func suffixLike(s string) bool {
	if s == "" {
		return true
	}
	if s[0] != '.' {
		return false
	}
	for _, c := range s[1:] {
		if !(c == '.' || c == '_' || c == '~' || c == '-' || unicode.IsLetter(c) || unicode.IsDigit(c)) {
			return false
		}
	}
	return true
}

// skipDelimited returns the index just past the delimiter that ends a part opened before s[i], or -1. A backslash escapes the next byte. bracket: a bracket expression is skipped whole,
// as BSD tools read one.
func skipDelimited(s string, i int, delim byte, bracket bool) int {
	for i < len(s) {
		switch c := s[i]; {
		case c == '\\':
			i += 2
			continue
		case c == delim:
			return i + 1
		case bracket && c == '[':
			i++
			if i < len(s) && s[i] == '^' {
				i++
			}
			if i < len(s) && s[i] == ']' {
				i++
			}
			for i < len(s) && s[i] != ']' {
				if s[i] == '[' && i+1 < len(s) && strings.IndexByte(":.=", s[i+1]) >= 0 {
					end := strings.Index(s[i+2:], string(s[i+1])+"]")
					if end < 0 {
						return -1
					}
					i += end + 4
					continue
				}
				i++
			}
			if i >= len(s) {
				return -1
			}
		}
		i++
	}
	return -1
}

// regexEnd is skipDelimited read both ways: a regular expression whose end the two readings do not agree on is refused (-1).
func regexEnd(s string, i int, delim byte) int {
	a, b := skipDelimited(s, i, delim, false), skipDelimited(s, i, delim, true)
	if a != b {
		return -1
	}
	return a
}

// sedReads reports whether every command of a sed script is one that runs nothing and writes no file.
func sedReads(s string) bool {
	reads, _ := sedScan(s)
	return reads
}

// sedMayRun reports whether a word sed may take for its script reaches a command that runs or writes (`e`, `w`, `W`, an `s` flag it does not know) before it stops being a script:
// a word that is no script at all (`f`, `src/x.go`) makes BSD sed stop with an error before it runs anything, and so is no risk. It reads the words only BSD sed takes for the script
// (readScript), where a file name is the everyday case and must not pause.
func sedMayRun(s string) bool {
	reads, foreign := sedScan(s)
	return !reads && !foreign
}

// sedScan reads a sed script. foreign: it stopped at a byte that is no sed command, or at a part a sed would refuse to compile, and not at a command that runs or writes.
func sedScan(s string) (reads, foreign bool) {
	i, n := 0, len(s)
	skipSpace := func() {
		for i < n && (s[i] == ' ' || s[i] == '\t') {
			i++
		}
	}
	for i < n {
		for i < n && strings.IndexByte(" \t\n;", s[i]) >= 0 {
			i++
		}
		if i >= n {
			break
		}
		if s[i] == '#' {
			for i < n && s[i] != '\n' {
				i++
			}
			continue
		}
		if s[i] == '}' {
			i++
			continue
		}
		// addresses: ADDR[,ADDR]
		for range 2 {
			skipSpace()
			switch {
			case i < n && s[i] >= '0' && s[i] <= '9':
				for i < n && (s[i] >= '0' && s[i] <= '9' || s[i] == '~') {
					i++
				}
			case i < n && s[i] == '$':
				i++
			case i < n && (s[i] == '/' || s[i] == '\\' && i+1 < n):
				delim := byte('/')
				if s[i] == '\\' {
					delim = s[i+1]
					i++
				}
				if end := regexEnd(s, i+1, delim); end < 0 {
					return false, unterminated(s, i+1, delim)
				} else {
					i = end
				}
				for i < n && (s[i] == 'I' || s[i] == 'M') {
					i++
				}
			case i < n && (s[i] == '+' || s[i] == '~') && i > 0:
				i++
				for i < n && s[i] >= '0' && s[i] <= '9' {
					i++
				}
			}
			skipSpace()
			if i < n && s[i] == ',' {
				i++
				continue
			}
			break
		}
		skipSpace()
		for i < n && s[i] == '!' {
			i++
			skipSpace()
		}
		if i >= n {
			return false, true // an address with no command
		}
		cmd := s[i]
		i++
		switch cmd {
		case '{', '=', 'd', 'D', 'g', 'G', 'h', 'H', 'n', 'N', 'p', 'P', 'x', 'z', 'F':
		case 'l', 'q', 'Q', 'L':
			for i < n && s[i] >= '0' && s[i] <= '9' {
				i++
			}
		case 's':
			if i >= n || s[i] == '\\' || s[i] == '\n' || s[i] == ' ' {
				return false, true
			}
			delim := s[i]
			if end := regexEnd(s, i+1, delim); end < 0 {
				return false, unterminated(s, i+1, delim)
			} else if end = skipDelimited(s, end, delim, false); end < 0 {
				return false, true
			} else {
				i = end
			}
			for i < n && strings.IndexByte("gpiIMm0123456789", s[i]) >= 0 {
				i++
			}
			if i < n && strings.IndexByte(" \t\n;}", s[i]) < 0 {
				return false, false // `e` and `w` among them, or anything this reader does not know
			}
		case 'y':
			if i >= n || s[i] == '\\' || s[i] == '\n' {
				return false, true
			}
			delim := s[i]
			end := skipDelimited(s, i+1, delim, false)
			if end >= 0 {
				end = skipDelimited(s, end, delim, false)
			}
			if end < 0 {
				return false, true
			}
			i = end
		case 'a', 'i', 'c':
			// Text to the end of the line, a backslash and a newline continuing it.
			for i < n && s[i] != '\n' {
				if s[i] == '\\' {
					i++
				}
				i++
			}
		case 'r', 'R':
			for i < n && s[i] != '\n' {
				i++
			}
		case 'b', 't', 'T', ':':
			skipSpace()
			for i < n && (s[i] == '_' || unicode.IsLetter(rune(s[i])) || unicode.IsDigit(rune(s[i]))) {
				i++
			}
			if i < n && strings.IndexByte(" \t\n;}", s[i]) < 0 {
				return false, true
			}
		default: // `e`, `w`, `W` and anything else
			return false, strings.IndexByte("ewW", cmd) < 0
		}
	}
	return true, false
}

// unterminated reports whether a delimited part has no end in either the GNU or the BSD reading, which sed refuses to compile; a part the two readings end apart is not.
func unterminated(s string, i int, delim byte) bool {
	return skipDelimited(s, i, delim, false) < 0 && skipDelimited(s, i, delim, true) < 0
}

// awkWords are the identifiers that run a command or read one: `system`, and `getline`, which reads from a command with `|` and from a file with `<`.
var awkRefused = map[string]bool{"system": true, "getline": true}

// awkReads reports whether an awk program holds no command to run and no file to write: after its strings, regular expressions and comments are taken out it holds no `system`, no `getline`,
// no single `|` (a pipe to or from a command; `||` is `or`), no `@` (gawk's include, load and indirect call) and no redirection of a `print` or `printf` (`print > "f"`, awkRedirects).
// Where a `/` may open a regular expression or divide (awkSlash), the program is read both ways and must read clean in each (`n++ / 2; system("id"); y = 1 / 2`).
func awkReads(s string) bool {
	texts, ok := awkStrip(s)
	if !ok {
		return false
	}
	for _, text := range texts {
		if !awkTextReads(text) {
			return false
		}
	}
	return true
}

// awkReadings bounds the readings of one program: each `/` that may be either doubles them, and a program with more than this is refused rather than read.
const awkReadings = 64

// awkScan is the state of one reading: the program so far with strings, regular expressions and comments blanked, and the last significant byte and word, for telling a regex from a divide.
type awkScan struct {
	rest   []byte
	prev   byte
	word   string
	inWord bool
}

// awkStrip returns every reading of a program with its strings, regular expressions and comments blanked. ok is false when a string or a definite regular expression has no end, or the
// readings pass awkReadings.
func awkStrip(s string) (texts []string, ok bool) {
	walks := 0
	var walk func(i int, st awkScan) bool
	walk = func(i int, st awkScan) bool {
		if walks++; walks > awkReadings {
			return false
		}
		for ; i < len(s); i++ {
			c := s[i]
			switch {
			case c == '"':
				end := skipDelimited(s, i+1, '"', false)
				if end < 0 {
					return false
				}
				i = end - 1
				st.rest = append(st.rest, ' ')
				st.prev, st.word, st.inWord = '"', "", false
				continue
			case c == '#':
				for i < len(s) && s[i] != '\n' {
					i++
				}
				st.rest = append(st.rest, '\n')
				st.inWord = false
				continue
			case c == '/':
				switch awkSlash(st.prev, st.word) {
				case awkRegex:
					end := regexEnd(s, i+1, '/')
					if end < 0 {
						return false
					}
					i = end - 1
					st.rest = append(st.rest, ' ')
					st.prev, st.word, st.inWord = '/', "", false
					continue
				case awkEither:
					a, b := skipDelimited(s, i+1, '/', false), skipDelimited(s, i+1, '/', true)
					if a != b {
						return false
					}
					if a >= 0 { // the regex reading, then the divide reading below
						alt := awkScan{rest: append(append([]byte{}, st.rest...), ' '), prev: '/'}
						if !walk(a, alt) {
							return false
						}
					}
				}
			}
			switch {
			case c == ' ' || c == '\t' || c == '\n' || c == '\r':
				st.rest = append(st.rest, c)
				st.inWord = false
			case c == '_' || unicode.IsLetter(rune(c)) || unicode.IsDigit(rune(c)):
				st.rest = append(st.rest, c)
				if !st.inWord {
					st.word = ""
				}
				st.inWord = true
				st.word += string(c)
				st.prev = 'a'
			default:
				st.rest = append(st.rest, c)
				st.inWord = false
				st.prev, st.word = c, ""
			}
		}
		texts = append(texts, string(st.rest))
		return true
	}
	if !walk(0, awkScan{}) {
		return nil, false
	}
	return texts, true
}

type awkSlashKind int

const (
	awkDivide awkSlashKind = iota
	awkRegex
	awkEither
)

// awkSlash tells what a `/` is from what stands before it. A regex after an operator, a bracket, the start of a statement, `$` and a keyword that takes an expression; a divide after a
// number, a name and `]`. After `)`, `+` and `-` (a postfix `n++`), a string, a `/` and the names `and` and `or` (gawk's keywords, other awks' variables) it may be either, and both are read.
func awkSlash(prev byte, word string) awkSlashKind {
	switch prev {
	case 0, '(', ',', '{', ';', '\n', '=', '!', '~', '&', '|', '<', '>', '*', '%', '^', '?', ':', '}', '$':
		return awkRegex
	case ')', '+', '-', '"', '/':
		return awkEither
	case 'a':
		switch word {
		case "print", "printf", "return", "in", "else", "do", "case":
			return awkRegex
		case "and", "or":
			return awkEither
		}
	}
	return awkDivide
}

// awkTextReads holds the checks of awkReads against one reading, its strings and regular expressions blanked.
func awkTextReads(text string) bool {
	if strings.Contains(text, "@") || awkRedirects(text) {
		return false
	}
	for i := 0; i < len(text); i++ {
		if text[i] == '|' {
			if i+1 < len(text) && text[i+1] == '|' {
				i++
				continue
			}
			return false
		}
	}
	for _, word := range strings.FieldsFunc(text, func(r rune) bool { return !(r == '_' || unicode.IsLetter(r) || unicode.IsDigit(r)) }) {
		if awkRefused[word] {
			return false
		}
	}
	return true
}

// awkRedirects reports whether a `print` or `printf` of a program, its strings and regular expressions already taken out, ends in `>` or `>>`: a write to a file (`print "p" > "/etc/x"`).
// The same byte compares two values anywhere else (`$1 > 5`, `print ($1 > 5)`), and awk reads it as a redirection only in the print statement's own list, outside brackets: so a `>` is
// refused when it stands at the bracket depth of a `print` the statement has not ended. A statement ends at `;`, `{`, `}` and a newline that no `,`, `&&`, `||` or backslash continues, and a
// bracket that closes below the print's depth ends it too. `>=` is no redirection. A newline kept too long can only refuse more.
func awkRedirects(text string) bool {
	depth, printDepth := 0, -1 // printDepth: the bracket depth of the print statement being read, or -1 when none is
	var last byte              // the last byte that was no blank
	for i := 0; i < len(text); i++ {
		c := text[i]
		switch {
		case c == '_' || unicode.IsLetter(rune(c)):
			start := i
			for i+1 < len(text) && (text[i+1] == '_' || unicode.IsLetter(rune(text[i+1])) || unicode.IsDigit(rune(text[i+1]))) {
				i++
			}
			if word := text[start : i+1]; word == "print" || word == "printf" {
				printDepth = depth
			}
			last = text[i]
			continue
		case c == '(' || c == '[':
			depth++
		case c == ')' || c == ']':
			depth--
			if depth < printDepth {
				printDepth = -1
			}
		case c == ';' || c == '{' || c == '}':
			printDepth = -1
		case c == '\n':
			if last != ',' && last != '&' && last != '|' && last != '\\' {
				printDepth = -1
			}
		case c == '>' && printDepth >= 0 && depth == printDepth:
			if i+1 < len(text) && text[i+1] == '=' {
				i++
				continue
			}
			return true
		}
		if c != ' ' && c != '\t' && c != '\n' && c != '\r' {
			last = c
		}
	}
	return false
}
