package shell

import (
	"path"
	"slices"
	"strings"
)

// A COMMAND PREFIX, READ BY THE PARSER, NEVER STRING-MATCHED: "don't ask again for `uv pip install`" (docs/decisions.md, decision 13, "Allow for
// this chat"). A prefix is the program's name and the plain words after it up to the first option or the PrefixWords bound. A grant on one
// covers a later line only when EVERY command of that line starts with a granted prefix, every word is literal, and nothing is written by a
// redirection: `uv pip install x && curl y` is not covered by `uv pip install`, and neither is `uv pip install x > ~/.bashrc`.

// PrefixWords bounds a prefix: the program and at most two subcommand words (`uv pip install`, `git status`).
const PrefixWords = 3

// Prefixes is the prefix of each command of the line, once each, in order; false for a line it cannot read whole, a computed or
// hidden command word, a program by path, a word that is not literal, or a redirection that writes.
func Prefixes(cmd string) ([]string, bool) {
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) == 0 {
		return nil, false
	}
	var out []string
	seen := map[string]bool{}
	for _, segment := range segments {
		words, ok := segmentPrefix(segment)
		if !ok {
			return nil, false
		}
		if p := strings.Join(words, " "); !seen[p] {
			seen[p] = true
			out = append(out, p)
		}
	}
	return out, true
}

// CoveredByPrefixes reports whether every command of the line starts, word for word, with one of `granted`.
func CoveredByPrefixes(cmd string, granted []string) bool {
	if len(granted) == 0 {
		return false
	}
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) == 0 {
		return false
	}
	for _, segment := range segments {
		if _, ok := segmentPrefix(segment); !ok {
			return false
		}
		name, args, _ := commandOf(segment)
		words := append([]string{strings.ToLower(removeQuotes(name))}, args...)
		covered := false
		for _, g := range granted {
			want := strings.Fields(g)
			if len(want) > 0 && len(want) <= len(words) && equalWords(want, words[:len(want)]) {
				covered = true
				break
			}
		}
		if !covered {
			return false
		}
	}
	return true
}

func equalWords(a, b []string) bool {
	for i := range a {
		if a[i] != removeQuotes(b[i]) && !(i == 0 && a[i] == strings.ToLower(removeQuotes(b[i]))) {
			return false
		}
	}
	return true
}

// segmentPrefix is one segment's prefix, or false when the segment cannot carry one.
func segmentPrefix(segment *segment) ([]string, bool) {
	if len(segment.writeTargets()) > 0 || changesDangerousEnv(segment) || callsALineFunction(segment) {
		return nil, false
	}
	for _, w := range segment.words {
		if !literalWord(w) {
			return nil, false
		}
	}
	name, args, isPath := commandOf(segment)
	if name == "" || name == wrapperUnresolved || isPath || computedName(name) || sourcingBuiltins[strings.ToLower(name)] {
		return nil, false
	}
	words := []string{strings.ToLower(removeQuotes(name))}
	if operandsOnly[words[0]] {
		return words, true
	}
	for _, a := range args {
		if len(words) == PrefixWords || strings.HasPrefix(a, "-") || strings.ContainsAny(a, "/=.") {
			break
		}
		words = append(words, removeQuotes(a))
	}
	return words, true
}

// operandsOnly are programs that take no subcommand, so the word after the name is an operand and not part of the prefix: "don't ask
// again for `mkdir`", never for `mkdir notes`.
var operandsOnly = map[string]bool{
	"mkdir": true, "touch": true, "cp": true, "mv": true, "ln": true, "chmod": true, "sleep": true, "echo": true, "cat": true, "tee": true,
	"head": true, "tail": true, "wc": true, "sort": true, "grep": true, "sed": true, "rm": true, "rmdir": true, "unlink": true,
}

// destroyers are the commands DestroysOnlyUnder reads the operands of: each takes its targets as its plain operands.
var destroyers = map[string]bool{"rm": true, "rmdir": true, "unlink": true, "mv": true}

// bringsNoLink are the commands a destroy's line may run besides it and still have its operands read through slashes: none makes a
// link from data. An extraction, a clone or checkout, a tree copy or a move can (`tar -xf a.tar`, `cp -a src dst`, `mv a b`), and the
// link is there only once the line runs, past the sentinel's check and the runner's. The links `ln` makes are read where they point
// (LinkPlaces).
var bringsNoLink = map[string]bool{
	"rm": true, "rmdir": true, "unlink": true, "mkdir": true, "touch": true, "ln": true, "gln": true, "link": true, "glink": true,
	"echo": true, "printf": true, "true": true, "false": true, ":": true, "test": true, "[": true, "pwd": true, "ls": true, "cat": true, "sleep": true, "cd": true, "pushd": true, "popd": true,
	"export": true, "declare": true, "typeset": true, "local": true, "readonly": true, "unset": true, "set": true,
}

// bringsLink says whether a segment may make a link from data: a command bringsNoLink does not name and that does more than read and
// print (inspects: `find . -name x | head -5`), or a program named by a path. A bare assignment (`X=1`) runs nothing.
func bringsLink(seg *segment) bool {
	name, _, isPath := commandOf(seg)
	return isPath || name != "" && !bringsNoLink[strings.ToLower(name)] && !inspects(seg) || name == "" && !assignsOnly(seg)
}

// assignsOnly says whether every word of the segment is an assignment.
func assignsOnly(seg *segment) bool {
	for _, w := range seg.words {
		if eq := strings.IndexByte(w, '='); eq <= 0 || strings.ContainsAny(w[:eq], "$`\"'") {
			return false
		}
	}
	return len(seg.words) > 0
}

// DestroysOnlyUnder reports whether every command of the line that IsIrreversible would hold is an `rm`, `rmdir`, `unlink` or `mv` whose every
// operand is a literal path that lands under `root` from `cwd`, on a line that changes no directory and runs nothing else the hold stops. A
// destroy inside the run's own workspace is mode-controlled (Auto lets it through); anywhere else it is never. Spelled under `root` is not
// enough: `within` answers where the operand lands on disk (the caller's resolver), so `rm -rf ws/link/` with the link pointing out asks.
// On a line that runs a command bringsNoLink does not name, a link may arrive from data before the destroy (`tar -xf a.tar && rm -rf x/`
// with `x -> /etc` in the archive), so only an `rm`, `rmdir` or `unlink` of a bare name in the cwd counts, which follows no link: `tar
// -xzf a.tgz && rm a.tgz` is the workspace's own cleanup, and `rm -rf x/` or `rm -rf x/y` on that line asks.
func DestroysOnlyUnder(cmd, cwd, root string, patterns []string, within func(target string) bool) bool {
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) == 0 || !path.IsAbs(cwd) || !path.IsAbs(root) || len(DirectoriesEntered(cmd, cwd)) > 0 {
		return false
	}
	root = path.Clean(root)
	bringsLinks := false
	for _, segment := range segments {
		bringsLinks = bringsLinks || len(segments) > 1 && bringsLink(segment)
	}
	destroyed := false
	for _, segment := range segments {
		if !heldFor(segment.text(), patterns, true) {
			continue
		}
		if len(segment.writeTargets()) > 0 || changesDangerousEnv(segment) || callsALineFunction(segment) {
			return false
		}
		name, args, isPath := commandOf(segment)
		if isPath || !destroyers[strings.ToLower(name)] {
			return false
		}
		operands := 0
		for _, a := range args {
			if !literalWord(a) {
				return false
			}
			if a == "--" || strings.HasPrefix(a, "-") {
				continue
			}
			target := removeQuotes(a)
			// `..` is climbed by the shell after a link is followed, and by path.Clean before: `ws/link/../x` is not `ws/x`.
			if strings.HasPrefix(target, "~") || slices.Contains(strings.Split(target, "/"), "..") {
				return false
			}
			// `mv` follows a link its last operand names, and a slash follows the one before it.
			if bringsLinks && (strings.Contains(target, "/") || strings.EqualFold(name, "mv")) {
				return false
			}
			if !path.IsAbs(target) {
				target = path.Join(cwd, target)
			}
			target = path.Clean(target)
			if target == root || !strings.HasPrefix(target, root+"/") || within == nil || !within(target) {
				return false
			}
			operands++
		}
		if operands == 0 {
			return false
		}
		destroyed = true
	}
	return destroyed
}

// OnlyDescribesWorkspacePrograms reports whether the line runs only the workspace's own programs (OnlyRunsWorkspaceCode) and asks each of
// them only what it is (`demo-env/bin/python --version`, `./tool --help`): code nobody read, run in the runner's workspace, handed no
// work. It is the unread-code case a permission mode may let through; a workspace program given anything else to do still asks.
func OnlyDescribesWorkspacePrograms(cmd string, patterns []string) bool {
	if !OnlyRunsWorkspaceCode(cmd, patterns) {
		return false
	}
	segments, why := readSegments(cmd, 0)
	if why != "" {
		return false
	}
	for _, segment := range segments {
		if _, code := segmentRunsCode(segment); !code {
			continue
		}
		if _, args, _ := commandOf(segment); !describesItself(args) && !interpreterDescribesItself(args) {
			return false
		}
	}
	return true
}

// BringsLinks reports whether a line of more than one command runs one that may bring a link from data (an extraction, a clone, a copy:
// anything bringsNoLink does not name), so a write or destroy after it on the same line may land through a link no pre-run check saw.
// False for a line it cannot read: the caller's other rules hold that one.
func BringsLinks(cmd string) bool {
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) < 2 {
		return false
	}
	for _, segment := range segments {
		if bringsLink(segment) {
			return true
		}
	}
	return false
}
