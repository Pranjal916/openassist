package shell

import (
	"path"
	"slices"
	"strings"
)

// linkMakers are the commands that make a link at a path they are given: `ln` (symbolic or hard), `link`, and their GNU names on a BSD
// system. `cp` makes one when asked (cpMakesLinks).
var linkMakers = map[string]bool{"ln": true, "gln": true, "link": true, "glink": true}

// maxLinkOperands bounds the words of one link maker this reader places against each other; past it the line's links are not placed.
const maxLinkOperands = 16

// LinkPlaces are the places the links a command line makes may point at or be made in, resolved, and whether every one could be placed.
// What the line does next to a link's name it does where the link points, which the line decides after any check that runs before it:
// `ln -s /etc x && rm -rf x/` destroys /etc although every operand of the `rm` is in the workspace. Which word of a link maker is
// the target is not asked: each operand is read as both, and a relative one is resolved as a link resolves it, against the directory
// the link is made in, and as a hard link or `ln -r` reads it, against the call's cwd. False for a link maker fed its words (`xargs ln`),
// an operand or option the shell computes (`ln -s "$D" x`, `find -exec ln -s /etc {}`), a relative operand on a line that changes
// directory or has no cwd, and a line that cannot be read. Any word that names a link maker is read as one (`busybox ln`, `strace ln`),
// which over-reads a word that only mentions one; the cost is a place outside the workspace that asks.
func LinkPlaces(cmd, cwd string) (places []string, ok bool) {
	segments, why := readSegments(cmd, 0)
	if why != "" {
		return nil, !slices.ContainsFunc(unreadableWords(cmd), isLinkMakerWord)
	}
	moved := changesDirectory(segments)
	for _, seg := range segments {
		fed := false
		for i, word := range seg.words {
			name := strings.ToLower(commandWord(removeQuotes(word)))
			fed = fed || feeders[name]
			args := seg.words[i+1:]
			if !linkMakers[name] && !((name == "cp" || name == "gcp") && cpMakesLinks(args)) {
				continue
			}
			if fed {
				return nil, false
			}
			got, placed := linkOperandPlaces(args, cwd, moved)
			if !placed {
				return nil, false
			}
			places = append(places, got...)
		}
	}
	return uniquePaths(places), true
}

// isLinkMakerWord reports whether a word of an unreadable line names a link maker.
func isLinkMakerWord(word string) bool {
	name := strings.ToLower(commandWord(removeQuotes(word)))
	return linkMakers[name] || name == "cp" || name == "gcp"
}

// cpMakesLinks reports whether cp's options ask it to make links instead of copies: `-s`/`--symbolic-link` or `-l`/`--link`, in a cluster
// before a letter that takes a value (`-S SUFFIX`, `-t DIR`), or as an unambiguous abbreviation. A word the line builds that may be an
// option (`cp $O a b`, `cp -$X a b`) may be either.
func cpMakesLinks(args []string) bool {
	for _, arg := range args {
		word := removeQuotes(arg)
		head, computed := literalHead(arg)
		switch {
		case word == "--":
			return false
		case computed && (head == "" || strings.HasPrefix(head, "-")):
			return true
		case !strings.HasPrefix(word, "-") || word == "-":
			continue
		case strings.HasPrefix(word, "--"):
			long, _, _ := strings.Cut(word, "=")
			if len(long) > 3 && strings.HasPrefix("--symbolic-link", long) || len(long) > 2 && strings.HasPrefix("--link", long) {
				return true
			}
		default:
			for _, letter := range word[1:] {
				if letter == 's' || letter == 'l' {
					return true
				}
				if letter == 'S' || letter == 't' {
					break
				}
			}
		}
	}
	return false
}

// linkOperandPlaces are the places one link maker's words may name, read as linkPlaces says. The value of `-S`/`--suffix` is a backup
// suffix and not read; every other word that is not an option is an operand, the directory of `-t`/`--target-directory` included.
func linkOperandPlaces(args []string, cwd string, moved bool) ([]string, bool) {
	var operands []string
	options := true
	for k := 0; k < len(args); k++ {
		arg := args[k]
		word := removeQuotes(arg)
		if !options || !strings.HasPrefix(word, "-") || word == "-" {
			operands = append(operands, arg)
			continue
		}
		if strings.ContainsAny(arg, "$`") {
			return nil, false
		}
		switch {
		case word == "--":
			options = false
		case strings.HasPrefix(word, "--"):
			long, value, valued := strings.Cut(word, "=")
			switch {
			case len(long) > 2 && strings.HasPrefix("--target-directory", long) && valued:
				operands = append(operands, value)
			case len(long) > 3 && strings.HasPrefix("--suffix", long) && !valued:
				k++
			}
		default:
			for j := 1; j < len(word); j++ {
				if word[j] == 't' && j+1 < len(word) {
					operands = append(operands, word[j+1:])
					break
				}
				if word[j] == 'S' {
					if j+1 == len(word) {
						k++
					}
					break
				}
			}
		}
	}
	if len(operands) > maxLinkOperands {
		return nil, false
	}
	// Each operand alone: absolute, or against the cwd. A computed one cannot be placed, nor a relative one with nothing to place it by.
	alone := make([]string, len(operands))
	relative := make([]bool, len(operands))
	for i, op := range operands {
		text, computed := literalHead(op)
		if computed || text == "" {
			return nil, false
		}
		if relative[i] = !path.IsAbs(text); relative[i] {
			if moved || !path.IsAbs(cwd) {
				return nil, false
			}
			text = path.Join(cwd, text)
		}
		alone[i] = path.Clean(text)
	}
	// A relative operand read as a link's target resolves against the directory that link is made in: beside another operand, or in it.
	out := slices.Clone(alone)
	for i, op := range operands {
		if !relative[i] {
			continue
		}
		text, _ := literalHead(op)
		for j, other := range alone {
			if j != i {
				out = append(out, path.Join(path.Dir(other), text), path.Join(other, text))
			}
		}
	}
	return out, true
}
