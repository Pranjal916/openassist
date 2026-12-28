package shell

import (
	"strings"

	"mvdan.cc/sh/v3/syntax"
)

// A LINE THAT ONLY LOOKS (Manual mode, policy `manual-asks`). Claude Code's `default` mode asks before every edit and every command but
// pure read-only inspection; OnlyInspects is that read, by the parser, never string-matched. It is an allowlist: a command it does not name
// asks, so a reader it misses costs a card and nothing else.
//
// Every command of the line, nested ones included (a pipeline, `$( )`, a function's body), runs one of `inspectors` by its bare literal
// name: no path, wrapper, leading assignment or redirection that writes. `find` is findOnlyReads with no `-exec`/`-execdir`, and `git`
// is `status`, `log`, `diff` or `show` with only the options `gitInspects` names. Neither takes a word the shell computes or globs, which
// could spell an option (`find *` with a file named `-delete`), and none sets a git setting (`git -c`, `GIT_CONFIG_*`), which would outrank
// the runner's. A repository's own config can name a program git runs (`diff.external`, `core.fsmonitor`, `filter.<d>.clean`): the runner
// forces the fixed keys, sets each per-driver one empty and passes `--no-ext-diff --no-textconv` (`core/runner/protocol.py`, GIT_FORCED;
// `core/runner/gitbin/git`), and a fetched tree never brings a `.git`
// (`core/runner/unpack.py`). No edits grant covers a write to `.git` or `.gitattributes` (policy workspaceWriteOnly): planting one is the
// commands case.

// inspectors are the programs that only print what they read, whatever their options: none writes a file or runs another program.
// `sort -o`, `uniq IN OUT`, `tree -o`, `file -C`, `rg --pre`, `less +!`, `printf -v` and `test -v` do, so they are not here.
var inspectors = map[string]bool{
	"ls": true, "cat": true, "head": true, "tail": true, "wc": true, "grep": true, "egrep": true, "fgrep": true, "stat": true,
	"md5sum": true, "sha1sum": true, "sha256sum": true, "du": true, "diff": true, "cut": true, "tr": true,
	"pwd": true, "echo": true, "true": true, "false": true, "cd": true, "which": true, "basename": true, "dirname": true, "realpath": true,
}

// gitInspects are the git subcommands that only read, and the long options they may take, each exactly as spelled (git accepts any
// unique abbreviation, so only whole names are safe to list: `--out` is `--output`). A value after `=` is text.
var gitInspects = map[string]bool{"status": true, "log": true, "diff": true, "show": true}

var gitLongOptions = map[string]bool{
	"oneline": true, "stat": true, "shortstat": true, "numstat": true, "name-only": true, "name-status": true, "short": true,
	"porcelain": true, "branch": true, "cached": true, "staged": true, "graph": true, "decorate": true, "all": true, "no-color": true,
	"color": true, "patch": true, "reverse": true, "follow": true, "format": true, "pretty": true, "max-count": true, "since": true,
	"until": true, "author": true, "untracked-files": true, "ignored": true, "word-diff": true, "abbrev-commit": true, "summary": true,
	"no-merges": true, "first-parent": true, "date": true,
}

// OnlyInspects reports whether every command of the line only reads and prints (above); false for a line it cannot read whole.
func OnlyInspects(cmd string) bool {
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) == 0 {
		return false
	}
	for _, seg := range segments {
		if len(seg.writeTargets()) > 0 || changesDangerousEnv(seg) || !inspects(seg) {
			return false
		}
	}
	return true
}

// inspects reports whether the segment's command only reads and prints, its redirections aside (Kinds reads one that writes as an edit).
func inspects(seg *segment) bool {
	if len(seg.words) == 0 {
		return true
	}
	name := seg.words[0]
	if seg.functions[strings.ToLower(name)] {
		return false
	}
	switch {
	case inspectors[name]:
		return true
	case name == "find":
		return plainWords(seg.words) && findOnlyReads(seg.words) && !findRuns(seg.words)
	case name == "git":
		return plainWords(seg.words) && gitOnlyReads(seg.words[1:])
	}
	return false
}

// findRuns reports whether a find runs any program: Manual lets only a find that prints through.
func findRuns(words []string) bool {
	for _, w := range words[1:] {
		if w == "-exec" || w == "-execdir" {
			return true
		}
	}
	return false
}

// gitOnlyReads reads git's words after its name: `--no-pager` or `-C <dir>` ahead of a reading subcommand, then options gitLongOptions
// names, short letters, `-<n>`, `--` and operands.
func gitOnlyReads(args []string) bool {
	for len(args) > 0 {
		if args[0] == "--no-pager" {
			args = args[1:]
		} else if args[0] == "-C" && len(args) > 1 {
			args = args[2:]
		} else {
			break
		}
	}
	if len(args) == 0 || !gitInspects[args[0]] {
		return false
	}
	for _, a := range args[1:] {
		switch {
		case a == "--":
		case strings.HasPrefix(a, "--"):
			name, _, _ := strings.Cut(a[2:], "=")
			if !gitLongOptions[name] {
				return false
			}
		case strings.HasPrefix(a, "-") && strings.Trim(a[1:], "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") != "":
			return false
		}
	}
	return true
}

// plainWords reports whether every word is the text it spells: nothing the shell computes, and no glob or brace outside quotes, so no
// word becomes another the line does not show.
func plainWords(words []string) bool {
	for _, w := range words {
		if computes(w) || globs(w) {
			return false
		}
	}
	return true
}

// globs reports whether a word holds a pattern or a brace outside quotes, which the shell expands into names it chooses.
func globs(word string) bool {
	var read []*syntax.Word
	err := syntax.NewParser(syntax.Variant(syntax.LangBash)).Words(strings.NewReader(word), func(w *syntax.Word) bool {
		read = append(read, w)
		return len(read) < 2
	})
	if err != nil || len(read) != 1 {
		return true
	}
	for _, part := range read[0].Parts {
		if lit, ok := part.(*syntax.Lit); ok && strings.ContainsAny(unescapedText(lit.Value), "*?[{") {
			return true
		}
	}
	return false
}

// unescapedText is a literal with every backslash-escaped character dropped: `\*` is a star, not a pattern.
func unescapedText(lit string) string {
	var out strings.Builder
	for i := 0; i < len(lit); i++ {
		if lit[i] == '\\' {
			i++
			continue
		}
		out.WriteByte(lit[i])
	}
	return out.String()
}
