package shell

import (
	"strings"

	"openassist/gateway/internal/childenv"
)

// THE LIVE BACKSTOP. While `shell_reader` is `shadow` the spelling reader in shell.go decides, and there are lines it passes that git runs as options of the line's own making: a name
// the line binds as an array, with `for` or `set --`, glued to other text or to an empty quote (`"$c$d"`, `"${c}c"`, `"$c"”`), which its bare-variable check does not follow. The strict reader
// pauses every one of them, so Classify, where the spelling reader says what it could not read, asks the strict reader as well and holds the two answers named below. It is not the
// enforcement of docs/specs/shell-allowlist.md, "What ships today: shadow": every other pause stays a shadow row and decides nothing, which is what the shadow rows measure.
//
// The strict verdict names only the first pause of a line, and a command the reader pauses on and the spelling reader passes (`npm test`, `gh issue view 12`, `make`) may stand ahead of the
// git line, so the backstop reads what the whole line did (StrictVerdict.GitWord, Builds and Unreadable) and never the verdict's own reason. It holds:
//
//   - a computed word of git, anywhere in the line, when the line builds a word (Builds: a name it binds, an array, the positional parameters `set --` sets, a default, a substitution).
//     `git pull origin "$b"` and `git clone "$url" "$dir"` with the name bound nowhere on the line stay as they are today, because the spelling reader's own controls pass them
//     (TestAGitWordTheLineBuildsIsHeld) and how many such lines there are is what the shadow rows count.
//   - a line the strict reader could not read, when it runs git. A reader that failed (a panic in it, a node it does not know, no fixed point) has said nothing about the line, and the spelling
//     reader's pass is no answer to that. Scoped to git so that a line with no git on it is decided as it is today; "runs git" is read from the text with its quotes and backslashes off
//     (`g”it`), since the reader that failed cannot be asked.
//
// The reasons carry nothing of the line: they ride on a card a person is asked about and on the audit row.
const (
	backstopGitWord       = "a word of this git command is built by the line (a variable, an array, the positional parameters, a default or a substitution) and may be an option that runs a program, so what git runs cannot be read from here"
	backstopUnreadableGit = "this line runs git and could not be read to the end, so what git runs cannot be read from here"
)

// StrictBackstop reports whether the strict reader's answer about a line is one the spelling reader's rails hold on their own account, and says why in words that carry nothing of the line.
func StrictBackstop(line string) (why string, held bool) {
	return strictBackstopWith(line, StrictOptions{Env: childenv.Child().Lookup})
}

// strictBackstopWith is StrictBackstop against the environment o gives. ReadStrict recovers a panic of its own into an unreadable verdict, and so does this.
func strictBackstopWith(line string, o StrictOptions) (why string, held bool) {
	v := ReadStrict(line, o)
	switch {
	case v.GitWord && v.Builds:
		return backstopGitWord, true
	case (v.Unreadable || v.Reason == ReasonUnreadable) && runsGit(line):
		return backstopUnreadableGit, true
	}
	return "", false
}

// runsGit reports whether a line may run git: the word `git` stands in it with its quotes and backslashes off, as a word of its own or at the end of a path (`/usr/bin/git`). It is a
// superset of the lines that run git (`echo git` is one), which is the side a hold errs on.
func runsGit(line string) bool {
	text := strings.ToLower(strings.NewReplacer(`'`, "", `"`, "", `\`, "").Replace(line))
	for from := 0; ; {
		at := strings.Index(text[from:], "git")
		if at < 0 {
			return false
		}
		at += from
		before, after := byte(' '), byte(' ')
		if at > 0 {
			before = text[at-1]
		}
		if end := at + 3; end < len(text) {
			after = text[end]
		}
		if !isWordByte(before) && !isWordByte(after) {
			return true
		}
		from = at + 3
	}
}

// isWordByte reports whether c can be part of a program's name: `git-lfs`, `gitk` and `github` are not git.
func isWordByte(c byte) bool {
	return c == '_' || c == '-' || c == '.' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9'
}
