package shell

import "strings"

// A find that only reads. Its own words are paths, tests and values that find hands to no program, so a file name among them is never run: `find a.d -exec ls {} \;` names the
// directory a.d, which a dotted-name shell test (hidesAnUnreadShell) took for a script given `-exec`. That test is passed over only for a find this reader can show runs nothing but a pure
// reader: the command's own first word is `find` (not one xargs, parallel or a wrapper runs, which may add words from its input: `echo -delete | xargs find a.d …`), none of its primaries
// writes or runs (`-delete`, `-fprint*`, `-fls`, `-ok*`), and each `-exec`/`-execdir` runs a program of findReaders by its bare name, with literal words and only the short options its row
// lists, ending at a `;` or at `{} +`. Any other find keeps the test and asks as before; this widens nothing else (findActs and findWrites still read the line).

// findReaders are the programs a read-only find may run, each with the short option letters it may take (digits are always a count: `head -5`). None of these programs writes a file or runs
// another one by any of those letters. No long option is taken: getopt_long accepts any unique abbreviation, so a ban on `--compile` misses `--comp`, and a list of safe long names would have to
// be read the same way. `file` is not listed: `-C` writes a compiled magic file and `-p` resets the times of what it reads.
var findReaders = map[string]string{
	"ls":   "1aAbBcCdfFgGhHiklLmnNopqQrRsStuUvwxXZ",
	"cat":  "AbeEnstTuv",
	"stat": "cLtZ",
	"wc":   "clmwL",
	"head": "cnqvz", "tail": "cnqvz",
	"md5sum": "bctwz", "sha1sum": "bctwz", "sha256sum": "bctwz",
	"grep": "abcEFGhHiIlLmnoPqrRsTUvwxyzZABCef",
}

// findWritesOrRuns are find's own primaries that write a file or run a program other than through `-exec`/`-execdir`.
var findWritesOrRuns = map[string]bool{"-delete": true, "-fprint": true, "-fprint0": true, "-fprintf": true, "-fls": true, "-ok": true, "-okdir": true}

// findOnlyReads reports whether a command, its words as the segment has them, is a find that runs nothing but findReaders (above).
func findOnlyReads(words []string) bool {
	if len(words) == 0 || words[0] != "find" {
		return false
	}
	args := words[1:]
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		if findWritesOrRuns[word] || computes(args[i]) {
			return false
		}
		if word != "-exec" && word != "-execdir" {
			continue
		}
		end := findActionEnd(args, i+1)
		if end >= len(args) || !readerAction(args[i+1:end]) {
			return false
		}
		i = end
	}
	return true
}

// readerAction reports whether an `-exec` action's words (its terminator left off) run a findReaders program by its bare name, with literal words, no long option and only the short letters
// its row lists.
func readerAction(words []string) bool {
	if len(words) == 0 || removeQuotes(words[0]) != words[0] {
		return false
	}
	letters, ok := findReaders[words[0]]
	if !ok {
		return false
	}
	for _, word := range words[1:] {
		if computes(word) {
			return false
		}
		text := removeQuotes(word)
		if strings.HasPrefix(text, "--") {
			return false
		}
		if len(text) > 1 && text[0] == '-' && strings.Trim(text[1:], letters+"0123456789") != "" {
			return false
		}
	}
	return true
}
