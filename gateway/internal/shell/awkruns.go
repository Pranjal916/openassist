package shell

import "strings"

// AN AWK PROGRAM THAT RUNS A COMMAND OR WRITES A FILE IS A SCRIPT, NOT A READ. `awk 'BEGIN{system("rm -rf x")}'` named no pattern on the
// list and ran with no card, while `sh -c 'rm -rf x'` paused. The program is read with the strict reader's own
// awkReads (strict_script.go), which refuses `system`, `getline`, a pipe, gawk's `@` and a redirected print; a program on a file (`-f`),
// gawk's include, load and source options, mawk's `-W` options, a program word that is not plain text and a line with no program are all unread, so they pause.

// awkNames are the awk spellings the strict table reads (strict_table.go).
var awkNames = map[string]bool{"awk": true, "gawk": true, "mawk": true, "nawk": true}

// awkValueFlags take the next word as their value; `-Fx` and `-vx=y` carry it in the same word.
var awkValueFlags = map[string]bool{"-F": true, "-v": true, "--field-separator": true, "--assign": true}

// runsAnAwkProgram reports whether an awk invocation's program does more than read: see the comment above.
func runsAnAwkProgram(name string, args []string) bool {
	if !awkNames[name] {
		return false
	}
	for i := 0; i < len(args); i++ {
		a := args[i]
		switch {
		case a == "--":
			return i+1 >= len(args) || !awkProgramReads(args[i+1])
		case a == "--version" || a == "--help":
			return false
		case strings.HasPrefix(a, "-W"):
			// mawk's `-W exec file` reads its program from a file; only `-W version` is known to read nothing.
			if a == "-Wversion" || a == "-Wv" || (a == "-W" && i+1 < len(args) && (args[i+1] == "version" || args[i+1] == "v")) {
				return false
			}
			return true
		case awkValueFlags[a]:
			i++
		case strings.HasPrefix(a, "--field-separator=") || strings.HasPrefix(a, "--assign="):
		case strings.HasPrefix(a, "-f") || strings.HasPrefix(a, "--file") || strings.HasPrefix(a, "-i") || strings.HasPrefix(a, "--include") ||
			strings.HasPrefix(a, "-l") || strings.HasPrefix(a, "--load") || strings.HasPrefix(a, "-E") || strings.HasPrefix(a, "--exec") ||
			strings.HasPrefix(a, "-e") || strings.HasPrefix(a, "--source"):
			return true
		case strings.HasPrefix(a, "-F") || strings.HasPrefix(a, "-v") || (strings.HasPrefix(a, "-") && len(a) > 1):
		default:
			return !awkProgramReads(a)
		}
	}
	// No program on the line: it is read from somewhere this parser cannot see.
	return true
}

// awkProgramReads is awkReads over one program word, its outer quotes taken off; a word still holding a quote, `$` or backquote is
// computed by the shell and is not read.
func awkProgramReads(word string) bool {
	if len(word) >= 2 && (word[0] == '\'' && word[len(word)-1] == '\'' || word[0] == '"' && word[len(word)-1] == '"') {
		inner := word[1 : len(word)-1]
		if word[0] == '"' && strings.ContainsAny(inner, "$`\\") {
			return false
		}
		return awkReads(inner)
	}
	if strings.ContainsAny(word, "'\"$`\\") {
		return false
	}
	return awkReads(word)
}
