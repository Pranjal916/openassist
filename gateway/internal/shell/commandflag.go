package shell

import (
	"path"
	"strings"
)

// commandFlagAt is the index of a shell's command flag among the options that open `words` (up to the first word that is not one, or a `--`), or -1: `-c`, a cluster of
// letters and digits ending in `c` (`-ec`, `-lc`, and zsh's `-dc`, `-yc`, which takes nearly every letter), or in `c` and the names it asks for (`-co`), `-c` with its line
// glued on (`-c'…'`), `--command` and the long spellings getopt takes by prefix (isLongCommandFlag). A long option that is no such flag (`--login`, `--norc`), a redirection with its
// and the name an `o` or `O` takes (`-o pipefail`) are stepped over, unless that word is itself the command flag (zsh's `-O` is a switch). `-c:v`, `-ctime` after a name,
// `-czf` and `-aes-256-cbc` are not.
func commandFlagAt(words []string) int { return commandFlagIn(words, false) }

// commandFlagIn is commandFlagAt, and with wide it reads any cluster of option letters holding a `c` as the command flag (`-cx`, `-ceu`, `-ceuo pipefail`), and a glob class of any letter beside one
// (`-c[x]`, `-[e]c`). Only a caller that knows the word is a shell asks it: a `c` among other letters is tar's `-czf` anywhere else (commandCluster).
//
// With wide, a lone `+` is passed over as a shell passes over it (`bash + -c 'echo hi'` runs the line), so `docker exec c evil.sh + -c …` finds its flag behind it.
func commandFlagIn(words []string, wide bool) int {
	for i := 0; i < len(words); i++ {
		word := flagSpellingIn(words[i], wide)
		if wide && word == "+" {
			continue
		}
		if isLongCommandFlag(word) {
			return i
		}
		if len(word) < 2 || word[0] != '-' && word[0] != '+' || word == "--" {
			return -1
		}
		if word[1] == '-' {
			if name := word[2:]; name == "rcfile" || name == "init-file" {
				i++ // bash takes the file as the next word
			}
			continue
		}
		letters := 1
		for letters < len(word) && (word[letters]|0x20 >= 'a' && word[letters]|0x20 <= 'z' || word[letters] >= '0' && word[letters] <= '9') {
			letters++
		}
		if clusterHoldsFlag(word[1:letters], wide) && (letters == len(word) || strings.ContainsRune(`'"\$`, rune(word[letters]))) {
			return i
		}
		for n := namedOptions(word[:letters], "oO"); n > 0 && i+1 < len(words) && commandFlagIn(words[i+1:i+2], wide) != 0; n-- {
			i++ // the name the option takes, unless that word is the command flag itself
		}
	}
	return -1
}

// flagSpelling is a word as it reads when it stands among a shell's options: the quotes around the whole word off, and, when that is no command flag but the word spells one with ANSI-C
// quoting, a backslash or quotes in the middle (`-$'c'`, `$'-c'`, `-\c`, `--com$'mand'`, `$'--command=rm -rf x'`), the flag it spells (and quotes inside it: `-"c"`, `--co"mmand"`). The decoded text is used only for such a word, since a line glued to a flag
// (`-c'ls'`, `-c$'rm x'`) is the quoting's own and decoding it would read `-cls`. A word that is no flag is returned as the plain trim. A glob that can stand for the flag is written as the flag (flagGlobs).
func flagSpelling(word string) string { return flagSpellingIn(word, false) }

func flagSpellingIn(word string, wide bool) string {
	if globbed := flagGlobsIn(word, wide); globbed != word {
		return globbed
	}
	trimmed := strings.Trim(word, `"'`)
	if isCommandFlagShapeIn(trimmed, wide) || !strings.Contains(word, "$'") && !strings.Contains(word, `\`) && !strings.ContainsAny(trimmed, `'"`) {
		return trimmed
	}
	text := removeQuotes(word)
	if head, _, _ := strings.Cut(text, "="); text != "" && (text[0] == '-' || text[0] == '+') && !strings.ContainsAny(head, " \t\n") && isCommandFlagShapeIn(text, wide) {
		return text
	}
	return trimmed
}

// flagGlobs is an option word with the globs that stand for a shell's command flag written as it. Bash expands `-[c]`, `-[!x]`, `-[a-d]`, `-?`, `-*` and `-*c` to `-c` (or `-lc`) once the working
// directory holds a file of that name, which a room can make first; with none it leaves the word as written, so a word read as the flag only reads more. Only an unquoted, unescaped glob stands
// for letters, so a quoted class (`'-[c]'`, `-\[c\]`, `-[c]` after a quote) is no glob and the quoted text beside a glob is kept as it was written (`-[c]'rm -rf x'` is `-c'rm -rf x'`, a line glued to the
// flag). A `?` stands for one letter, a `*` for none or a run of them; the readings tried are `c` and `l` for each, and a class also `o` and `O` (the flag's own `-co pipefail` takes a name), and the first that is a command flag (isCommandFlagShape) is the word. A word that
// no glob makes a flag is returned as it is.
func flagGlobs(word string) string { return flagGlobsIn(word, false) }

// flagGlobsIn is flagGlobs, and with wide a class is also tried with a letter it matches that is none of the flag's own (`-c[x]` is `-cx`, `-[e]c` is `-ec`) and a flag is any cluster holding a `c`.
func flagGlobsIn(word string, wide bool) string {
	return flagGlobsRead(word, func(reading string) bool { return isCommandFlagShapeIn(reading, wide) }, wide)
}

// flagGlobsAs is flagGlobs with the test a reading must pass to be the flag: a getopt wrapper takes the flag with its value glued on (`-crm\ -rf\ x` is `-c` and a line), which is no cluster ending in `c`.
func flagGlobsAs(word string, isFlag func(string) bool) string {
	return flagGlobsRead(word, isFlag, false)
}

func flagGlobsRead(word string, isFlag func(string) bool, wide bool) string {
	if len(word) < 2 || word[0] != '-' && word[0] != '+' || !strings.ContainsAny(word, "[?*") {
		return word
	}
	pieces := globPieces(word, wide)
	budget := maxGlobReadings
	var read func(i int, so string) string
	read = func(i int, so string) string {
		if budget <= 0 {
			return ""
		}
		if i == len(pieces) {
			budget--
			if isFlag(so) {
				return so
			}
			return ""
		}
		piece := pieces[i]
		if piece.kind == 0 {
			return read(i+1, so+piece.text)
		}
		for _, letter := range piece.letters {
			if found := read(i+1, so+letter); found != "" {
				return found
			}
		}
		return ""
	}
	if found := read(0, ""); found != "" {
		return found
	}
	return word
}

// maxGlobReadings bounds the readings flagGlobs tries for one word, so a word of many globs costs a constant.
const maxGlobReadings = 64

// otherOptionLetters are the letters a wide reading of a glob class may take beyond the flag's own.
var otherOptionLetters = strings.Split("abdefghijkmnpqrstuvwxyzABCDEFGHIJKLMNPQRSTUVWXYZ0123456789", "")

// globPiece is a stretch of an option word: literal text as written (kind 0) or one unquoted glob, with the letters it can stand for among those flagGlobs tries.
type globPiece struct {
	text    string
	kind    byte
	letters []string
}

// globPieces cuts a word into its literal stretches (quotes, escapes, ANSI-C strings and expansions kept whole, as written) and its unquoted globs.
func globPieces(word string, wide bool) []globPiece {
	var pieces []globPiece
	var lit strings.Builder
	flush := func() {
		if lit.Len() > 0 {
			pieces = append(pieces, globPiece{text: lit.String()})
			lit.Reset()
		}
	}
	for i := 0; i < len(word); i++ {
		switch c := word[i]; c {
		case '\\':
			lit.WriteByte(c)
			if i+1 < len(word) {
				i++
				lit.WriteByte(word[i])
			}
		case '\'', '"', '`', '$':
			end := quotedEnd(word, i)
			lit.WriteString(word[i : end+1])
			i = end
		case '?':
			flush()
			pieces = append(pieces, globPiece{text: "?", kind: '?', letters: []string{"c", "l"}})
		case '*':
			flush()
			pieces = append(pieces, globPiece{text: "*", kind: '*', letters: []string{"c", ""}})
		case '[':
			if class, end, ok := bashClass(word, i); ok {
				var letters []string
				for _, letter := range []string{"c", "l", "o", "O"} { // `o` and `O` are the options that take a name after the flag cluster (`-c[o] pipefail`, `-[o]c pipefail`)
					if matched, _ := path.Match(class, letter); matched {
						letters = append(letters, letter)
					}
				}
				if wide && len(letters) == 0 || wide && letters[0] != "c" {
					// Any other option letter beside a `c` (`-c[x]`, `-[eu]c`) is the shell's own option in the same cluster: one letter the class matches stands for the lot.
					for _, letter := range otherOptionLetters {
						if matched, _ := path.Match(class, letter); matched {
							letters = append(letters, letter)
							break
						}
					}
				}
				flush()
				pieces = append(pieces, globPiece{text: word[i : end+1], kind: '[', letters: letters})
				i = end
				continue
			}
			lit.WriteByte(c)
		default:
			lit.WriteByte(c)
		}
	}
	flush()
	return pieces
}

// quotedEnd is the index of the last byte of the quoted or expanded stretch that opens at word[i] (a quote, a backtick, `$'…'`, `${…}`, `$(…)`, `$name`, `$?`), or the end of the word when it is
// not closed. Its contents are literal to a glob.
func quotedEnd(word string, i int) int {
	closing := func(from int, open, shut byte) int {
		for depth, j := 0, from; j < len(word); j++ {
			switch word[j] {
			case '\\':
				j++
			case open:
				depth++
			case shut:
				if depth--; depth <= 0 {
					return j
				}
			}
		}
		return len(word) - 1
	}
	switch word[i] {
	case '\'':
		if end := strings.IndexByte(word[i+1:], '\''); end >= 0 {
			return i + 1 + end
		}
	case '"', '`':
		for j := i + 1; j < len(word); j++ {
			if word[j] == '\\' {
				j++
			} else if word[j] == word[i] {
				return j
			}
		}
	case '$':
		if i+1 >= len(word) {
			return i
		}
		switch next := word[i+1]; {
		case next == '\'':
			for j := i + 2; j < len(word); j++ {
				if word[j] == '\\' {
					j++
				} else if word[j] == '\'' {
					return j
				}
			}
		case next == '{':
			return closing(i+1, '{', '}')
		case next == '(':
			return closing(i+1, '(', ')')
		case strings.IndexByte("?*@#!$-", next) >= 0 || next >= '0' && next <= '9':
			return i + 1
		}
		return i
	}
	return len(word) - 1
}

// isCommandFlagShape reports whether a word, as it is written, is a command flag by itself: a long spelling (isLongCommandFlag) or a cluster ending in `c` (`-c`, `-lc`), with a line glued
// on (`-c'ls'`) or not.
func isCommandFlagShape(word string) bool { return isCommandFlagShapeIn(word, false) }

func isCommandFlagShapeIn(word string, wide bool) bool {
	if isLongCommandFlag(word) {
		return true
	}
	if len(word) < 2 || word[0] != '-' && word[0] != '+' || word[1] == '-' {
		return false
	}
	letters := 1
	for letters < len(word) && (word[letters]|0x20 >= 'a' && word[letters]|0x20 <= 'z' || word[letters] >= '0' && word[letters] <= '9') {
		letters++
	}
	return clusterHoldsFlag(word[1:letters], wide) && (letters == len(word) || strings.ContainsRune(`'"\$`, rune(word[letters])))
}

// clusterHoldsFlag reports whether a cluster of option letters is read as holding the command flag: commandCluster, or with wide any cluster with a `c` in it.
func clusterHoldsFlag(letters string, wide bool) bool {
	if wide {
		return strings.IndexByte(letters, 'c') >= 0
	}
	return commandCluster(letters)
}

// commandCluster reports whether a shell reads a short-option cluster as holding its command flag: `c` is the last letter, or is followed only by more `c`s (`-cc`, which bash reads as `-c` twice) and the `o`s and `O`s that take names
// after the line's own options (`-xco pipefail`). The other letters are not asked after, since zsh takes nearly all of them; tar's `-czf` and `-cvf` fall out because their `c` is first.
func commandCluster(letters string) bool {
	at := strings.IndexByte(letters, 'c')
	return at >= 0 && strings.Trim(letters[at+1:], "coO") == ""
}

// lineAfterFlag is the first word the command flag at words[at] takes as its line, as written (quotes still on): glued to a long flag after `=`, glued to a short one, or
// the next word past the shell's own options. False when nothing follows the flag.
func lineAfterFlag(words []string, at int) (string, bool) {
	flag := flagSpelling(words[at])
	// A glob standing for the flag is the flag as written (flagGlobs), its glued quoting kept. A word that spells the flag in ANSI-C quoting or with a backslash is read decoded.
	word := flagGlobs(words[at])
	spelled := word == words[at] && flag != strings.Trim(words[at], `"'`)
	var rest []string
	switch {
	case strings.HasPrefix(flag, "--"):
		written := word
		if spelled {
			written = flag
		}
		if _, glued, ok := strings.Cut(written, "="); ok {
			return glued, true
		}
		rest = beyondShellOptions(words[at+1:], 0, true, "oO")
	default:
		if end := strings.IndexAny(word, `'"\$`); end > 0 && !spelled {
			return word[end:], true
		}
		rest = beyondShellOptions(words[at+1:], namedOptions(flag, "oO"), false, "oO")
	}
	if len(rest) == 0 {
		return "", false
	}
	return rest[0], true
}

// commandFlagLine is the command line the words after a `-c` carry. For a wrapper that takes its flags like getopt does, a value glued to the flag leads the line
// (`-c'rm x'`, `--command=rm`) and a long flag is any unique prefix of its name (`--com`, `--session-command`). The line may sit behind the shell's own options: `--`
// ends them, and so do the flags between `-c` and the line (`bash -c -x 'cmd'`, `bash -c -o pipefail 'cmd'`). A flag is read with its quotes off, as the shell does (`bash '-c' 'cmd'`).
func commandFlagLine(args []string, getopt bool, named string) (string, bool) {
	for i, arg := range args {
		// A glob standing for the flag is the flag (`-[c]'x'` is `-c'x'`), as far as isCommandFlag reads one.
		arg = flagGlobsAs(arg, func(reading string) bool {
			return isCommandFlag(removeQuotes(reading), getopt) || getopt && isLongCommandFlag(removeQuotes(reading))
		})
		rest, glued, flag := args[i+1:], "", removeQuotes(arg)
		switch {
		case getopt && isLongCommandFlag(flag):
			_, glued, _ = strings.Cut(arg, "=")
		case !isCommandFlag(flag, getopt):
			continue
		case getopt && !strings.HasPrefix(flag, "--"):
			if at := strings.IndexByte(arg, 'c'); at < len(arg)-1 {
				glued = arg[at+1:]
			}
		}
		if glued == "" {
			owed := 0
			if !getopt && !strings.HasPrefix(flag, "--") {
				owed = namedOptions(flag, named)
			}
			rest = beyondShellOptions(rest, owed, getopt, named)
		} else {
			rest = append([]string{glued}, rest...)
		}
		if inner := lineOf(rest); inner != "" {
			return inner, true
		}
	}
	return "", false
}

// isLongCommandFlag reports whether a getopt wrapper's long option is its command flag: `--command` or `--session-command` (su and runuser: `-c` without a new
// session), or any unique prefix of either. getopt takes a prefix as the option, so `--com` and `--session` both run the line.
func isLongCommandFlag(arg string) bool {
	name, ok := strings.CutPrefix(arg, "--")
	if !ok {
		return false
	}
	name, _, _ = strings.Cut(name, "=")
	return name != "" && (strings.HasPrefix("command", name) || len(name) >= 2 && strings.HasPrefix("session-command", name))
}

// beyondShellOptions drops what stands between a `-c` and the command line it takes. A nested shell reads options up to `--` (or `-`), and takes each as bash does,
// with its quotes removed (`bash -c '--' 'cmd'` and `bash -c \-x 'cmd'` run `cmd`); an `o` or an `O` in a cluster (`-o`, `+o`, `-xo`, `-O`) takes a word of its own, its
// name (`-o pipefail`), and `owed` is how many such words the `-c` cluster itself already asked for (`-co pipefail`). A long option (`--login`) takes none. A word that opens
// with a quote around more than a flag is the line and no option. A getopt wrapper's value is the next word whatever it is, so only a `--` is dropped there.
func beyondShellOptions(words []string, owed int, getopt bool, named string) []string {
	words = words[min(owed, len(words)):]
	for len(words) > 0 {
		word := removeQuotes(words[0])
		switch {
		case word == "--" || word == "-" && !getopt:
			return words[1:]
		case getopt || len(word) < 2 || word[0] != '-' && word[0] != '+':
			return words
		default:
			words = words[min(1+namedOptions(word, named), len(words)):]
		}
	}
	return words
}

// namedOptions is how many words a shell's option cluster takes after it: one for each letter of `named` in it, and none for a long option (`--login`, `--no-rcs`, whose
// letters are a name). A single-dash or `+` cluster only.
func namedOptions(cluster, named string) int {
	if strings.HasPrefix(cluster, "--") {
		return 0
	}
	n := 0
	for _, r := range cluster[1:] {
		if strings.ContainsRune(named, r) {
			n++
		}
	}
	return n
}

// namedLetters are the option letters that take a name as the next word in the shell of that name: `-o NAME` in every one, and bash's `-O` (`shopt -s NAME`). zsh's `-O` is a
// switch, so `zsh -c -xO 'cmd'` runs `cmd`. `sh` may be bash.
func namedLetters(shellName string) string {
	if shellName == "zsh" {
		return "o"
	}
	return "oO"
}

// watchLine is the command line `watch` runs. procps joins the words after its own options with spaces and hands them to `sh -c`; with `-x` it runs them as a program
// instead, and they are read as a line there too, which only reads more (`watch -x ls ';' rm x` is `ls` with arguments, and pauses for the `rm` all the same). The
// options that matter are the ones that take a value, so the value is not mistaken for the command: `-n`, `-q` and `-s` (a value glued on, or the next word), and
// `--interval`, `--equexit` and `--shotsdir` by any unique prefix (`=value`, or the next word); procps's optstring is `+bCcefd::ghq:n:prs:twvx`. `--` ends the options.
//
// `d::` takes an OPTIONAL value, which getopt only reads glued on: `-ds 'rm x'` is `-d` with the value `s` and the command is `'rm x'`, where `-dn 1 'df -h'` is `-d` with the value `n` and the
// command is `1 'df -h'`. A cluster with a letter that takes a value behind a `d` is read both ways, and the line is both, so what either reading runs is read.
func watchLine(args []string) (string, bool) {
	operands := watchOperands(args, true)
	line := lineOf(operands)
	if other := lineOf(watchOperands(args, false)); other != line {
		line += "\n" + other
	}
	return line, len(operands) > 0
}

// watchOperands is what follows watch's own options. gluedD: a `d` takes the rest of its cluster as its value.
func watchOperands(args []string, gluedD bool) []string {
	i := 0
options:
	for ; i < len(args); i++ {
		arg := args[i]
		switch {
		case arg == "--":
			i++
			break options
		case arg == "-" || !strings.HasPrefix(arg, "-"):
			break options
		case strings.HasPrefix(arg, "--"):
			name, _, valued := strings.Cut(arg[2:], "=")
			if !valued && (strings.HasPrefix("interval", name) || strings.HasPrefix("shotsdir", name) || len(name) >= 2 && strings.HasPrefix("equexit", name)) {
				i++
			}
		default:
			for at, letter := range arg[1:] {
				if letter == 'd' && gluedD {
					break
				}
				if strings.ContainsRune("nqs", letter) {
					if at == len(arg)-2 {
						i++
					}
					break
				}
			}
		}
	}
	return args[min(i, len(args)):]
}

// commandWord reduces a word as WRITTEN to the name the shell would run: quotes around the
// whole word removed, the leading backslash that suppresses an alias removed, and the
// directory dropped, so an absolute path, a quoted name and an alias-suppressed one all
// reduce to the same name.
func commandWord(word string) string {
	return path.Base(strings.TrimPrefix(strings.Trim(word, `"'`), `\`))
}

// isCommandFlag reports whether a shell flag means "the next argument is the command".
// `-c` is the spelling; `-lc` and `-ec` are the same flag bundled with others, and every shell takes `+c` for it as well (`bash +c 'ls'` ran `ls`). A getopt wrapper's own options are `-` ones only:
// `+c` is an operand of `flock` and `su`.
func isCommandFlag(arg string, getopt bool) bool {
	if arg == "--command" {
		return true
	}
	if !strings.HasPrefix(arg, "-") && (getopt || !strings.HasPrefix(arg, "+")) || strings.HasPrefix(arg, "--") || arg == "-" || arg == "+" {
		return false
	}
	return strings.Contains(arg[1:], "c")
}

// lineOf is the command line the words after `eval` or `-c` make: each word as the shell hands it over (removeQuotes), joined by the spaces `eval`
// puts between its arguments, and read again by the caller.
func lineOf(args []string) string {
	words := make([]string, len(args))
	for i, arg := range args {
		words[i] = removeQuotes(arg)
	}
	return strings.TrimSpace(strings.Join(words, " "))
}

// wrapperUnresolved is the command word CommandOf returns when a wrapper's own options hide
// the command behind it; the remaining words come back as the arguments. A pattern never
// matches it, and each caller scans those words instead. A line that spells the same word
// itself takes the same branch, which only scans more.
const wrapperUnresolved = "<wrapper-with-options>"
