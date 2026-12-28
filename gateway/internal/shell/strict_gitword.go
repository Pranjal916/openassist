package shell

import (
	"strings"

	"mvdan.cc/sh/v3/syntax"
)

// A GIT WORD BEHIND A COMMAND THE READER STOPS AT (StrictVerdict.GitWord). The git row notes a computed word of git itself (strict_git.go), but a verdict keeps one pause, and the reader does not
// read the words behind a program it does not know (`caffeinate git clone "$c$d"`, `uv run git …`), behind a name it cannot spell (`{git,clone} "$c$d"`), behind a wrapper that pauses on its own
// option or operand (`timeout -x 5 git …`), or in a line it cannot build (`watch git clone "$c$d"`, `eval "git clone $c$d"`). The git line is there all the same, and the live backstop
// (strict_backstop.go) holds a git word the line builds only if the verdict says one paused. So each of those stops asks the same question of the words it did not read.
//
// Only the words from the git word on count: a computed word ahead of it (`timeout "$t" git status`) is the wrapper's own operand and git never sees it, and an options row that merely names
// git (`rg git "$dir"`) is not one of these stops at all. Every word is classified, which is also what records the names the line expands (StrictVerdict.Builds) for a command the reader never
// went on to read.

// noteUnreadGit records a git word behind a command the reader did not read. line: the words carry a command line (`eval`, `watch`, a shell's `-c`), so a computed word that holds git's name
// is a git line whatever stands beside it.
func (r *strictReader) noteUnreadGit(words []*syntax.Word, line bool) {
	gitAt, computedAfter, lineGit := -1, false, false
	for i, w := range words {
		sw := r.classify(w)
		switch {
		case gitAt < 0 && spellsGit(w, sw):
			gitAt = i
		case gitAt >= 0 && !sw.proven:
			computedAfter = true
		}
		lineGit = lineGit || line && !sw.lit && runsGit(wordSource(w))
	}
	if gitAt >= 0 && computedAfter || lineGit {
		r.st.sawGitWord = true
	}
}

// spellsGit reports whether a word may be the program git: the literal `git` or a path ending in it, a name the line gives that value, or a brace expansion with such a word among its
// alternatives (`{git,clone}`, `g{it,}`). Its quotes and backslashes are taken off first, as runsGit does.
func spellsGit(w *syntax.Word, sw strictWord) bool {
	if sw.lit {
		return isGitName(sw.text)
	}
	for _, known := range sw.known {
		if isGitName(known) {
			return true
		}
	}
	text := wordSource(w)
	if strings.ContainsAny(text, " \t\n") { // a sentence or a substitution is a line, not a program's name
		return false
	}
	if isGitName(strings.NewReplacer("{", "", "}", "", ",", "").Replace(text)) {
		return true
	}
	for _, token := range strings.FieldsFunc(strings.ToLower(text), func(c rune) bool { return strings.ContainsRune("{},/=:", c) }) {
		if token == "git" {
			return true
		}
	}
	return false
}

// isGitName reports whether a text, its quotes and backslashes off, is `git` or ends in `/git`.
func isGitName(text string) bool {
	text = strings.ToLower(strings.NewReplacer(`'`, "", `"`, "", `\`, "").Replace(text))
	return text == "git" || strings.HasSuffix(text, "/git")
}

// wordSource is a word as it is written, quotes and backslashes included. The printer does not know a brace expansion (it fails on the node classify splits a word into), so those parts, and
// the quotes round them, are written here, and an expansion that holds code is written by the printer on its own.
func wordSource(w *syntax.Word) string {
	var b strings.Builder
	writeParts(&b, w.Parts)
	return b.String()
}

func writeParts(b *strings.Builder, parts []syntax.WordPart) {
	for _, part := range parts {
		switch p := part.(type) {
		case *syntax.Lit:
			b.WriteString(p.Value)
		case *syntax.SglQuoted:
			b.WriteString("'" + p.Value + "'")
		case *syntax.DblQuoted:
			b.WriteByte('"')
			writeParts(b, p.Parts)
			b.WriteByte('"')
		case *syntax.BraceExp:
			b.WriteByte('{')
			for i, elem := range p.Elems {
				if i > 0 {
					b.WriteByte(',')
				}
				writeParts(b, elem.Parts)
			}
			b.WriteByte('}')
		default:
			if err := syntax.NewPrinter().Print(b, part); err != nil {
				b.WriteByte('$')
			}
		}
	}
}
