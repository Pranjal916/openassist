package shell

import (
	"path"
	"path/filepath"
	"slices"
	"strings"
)

// ---------------------------------------------------------------- the pattern grammar

// patternForm is one parsed pattern. A pattern names an invocation, not only a command:
//
//	rm                  the command word, whatever follows it
//	git push            the command word and the positional words after it
//	git reset --hard    … and a flag that has to be there too
//	dd of=              … or an operand carrying that prefix
//	!launchctl list     an invocation that is a READ, named as an exception to the rest
//
// The flag and operand forms exist because several commands are irreversible in ONE shape
// and ordinary in every other: `git reset` moves a branch pointer the reflog still records,
// `git reset --hard` throws the working tree away. Naming the command alone stops both, and
// a rail that stops the ordinary case teaches an owner to approve without reading.
//
// The read form is for commands whose DESTRUCTIVE shapes are the open-ended set: `crontab
// -l` prints the table, but `crontab -e`, `-r` and a flagless `crontab somefile` change it,
// so naming the mutating flags would leave a spelling unnamed. The command stays on the
// list and the read is carved out, which fails the safe way: forgetting a read costs a
// pause, forgetting a mutation costs the rail.
//
// `>` and `>>` are not this grammar; the caller answers them structurally.
type patternForm struct {
	// name is the command word, folded.
	name string
	// subcommands are the positional words after it, matched as a PREFIX of the
	// invocation's own positional words so `git push` still matches `git push origin main`.
	subcommands []string
	// qualifiers are flags and operand prefixes, every one of which must be present.
	qualifiers []string
	// flags are a read's qualifiers as written, case kept: a read names its flags exactly (namesRead), and `xz -C` (a check type) is not `xz -c`.
	flags []string
}

// readPrefix marks a pattern as naming a read rather than a thing to stop.
const readPrefix = "!"

// bashPatterns is one policy list, parsed once: what it stops, what it exempts, and whether
// it carries the structural `>`.
type bashPatterns struct {
	stops       []patternForm
	reads       []patternForm
	redirection bool
}

func parseBashPatterns(raw []string) bashPatterns {
	var out bashPatterns
	for _, entry := range raw {
		pattern := strings.ToLower(strings.TrimSpace(entry))
		if pattern == "" {
			continue
		}
		if pattern == ">" || pattern == ">>" {
			out.redirection = true
			continue
		}
		read := strings.HasPrefix(pattern, readPrefix)
		form, ok := parsePatternForm(strings.TrimPrefix(pattern, readPrefix))
		if !ok {
			continue
		}
		if read {
			for _, word := range strings.Fields(strings.TrimSpace(entry))[1:] {
				if isQualifier(word) {
					form.flags = append(form.flags, word)
				}
			}
			out.reads = append(out.reads, form)
			continue
		}
		out.stops = append(out.stops, form)
	}
	return out
}

// parsePatternForm splits a folded pattern into its three parts. The command word is
// whatever comes first; a word starting with `-` or ending with `=` is a qualifier and
// everything else before the first one is a positional.
func parsePatternForm(pattern string) (patternForm, bool) {
	words := strings.Fields(pattern)
	if len(words) == 0 {
		return patternForm{}, false
	}
	form := patternForm{name: words[0]}
	for _, word := range words[1:] {
		if isQualifier(word) {
			form.qualifiers = append(form.qualifiers, word)
			continue
		}
		if len(form.qualifiers) > 0 {
			// A positional after a flag. The grammar does not have that shape and
			// guessing at one would make the pattern match something nobody wrote down.
			return patternForm{}, false
		}
		form.subcommands = append(form.subcommands, word)
	}
	return form, true
}

func isQualifier(word string) bool {
	return strings.HasPrefix(word, "-") || strings.HasSuffix(word, "=")
}

// positionals are the words of an invocation that are not flags, in order. The few flags
// that take a value swallow the next word too: `git -C /repo push` names the subcommand
// `push`, not the repository. A wrong guess costs a missed subcommand match rather than a
// false allow of the command word.
func positionals(name string, args []string, limit int) []string {
	var out []string
	for i := 0; i < len(args) && len(out) < limit; i++ {
		// A word as the shell hands it over: `git 'push'` and `git p"ush"` run `git push`.
		word := removeQuotes(args[i])
		if strings.HasPrefix(word, "-") {
			// git's and uv's own valued global options, before the subcommand only (`git -c core.x=y reset --hard`); `-c` is no valued option for another program.
			if word == "-C" || word == "--git-dir" || word == "--work-tree" || name == "git" && len(out) == 0 && (word == "-c" || word == "--config-env" || gitValuedOptions[word]) ||
				name == "uv" && len(out) == 0 && uvValuedGlobals[word] {
				i++
			}
			continue
		}
		out = append(out, strings.ToLower(word))
	}
	return out
}

// matches asks whether one invocation — a folded command word and its arguments — is the
// one this pattern names.
func (f patternForm) matches(name string, args []string) bool {
	return f.matchesWith(name, args, qualifierMayBePresent)
}

// matchesExactly is matches for a read: a flag counts only as written, so a spelling the shell or the program may turn into the read's flag never carves the exception (`crontab $X`
// stays a crontab that pauses).
func (f patternForm) matchesExactly(name string, args []string) bool {
	return f.matchesWith(name, args, qualifierPresent)
}

func (f patternForm) matchesWith(name string, args []string, present func(string, []string) bool) bool {
	return name == f.name && f.namesSubcommands(name, args) && f.qualifiersIn(args, present)
}

// namesSubcommands reports whether an invocation's first positionals are the pattern's subcommands.
func (f patternForm) namesSubcommands(name string, args []string) bool {
	if len(f.subcommands) > 0 {
		found := positionals(name, args, len(f.subcommands))
		if len(found) < len(f.subcommands) {
			return false
		}
		for i, want := range f.subcommands {
			if found[i] != want {
				return false
			}
		}
	}
	return true
}

// qualifiersIn reports whether every qualifier the pattern requires is present among args.
func (f patternForm) qualifiersIn(args []string, present func(string, []string) bool) bool {
	for _, qualifier := range f.qualifiers {
		if !present(qualifier, args) {
			return false
		}
	}
	return true
}

// namesRead is the stricter question, asked only of a read: is this invocation the one the
// pattern names AND NOTHING MORE? Positional words are free (`launchctl print system` is
// the read `launchctl print` names), but a FLAG the pattern did not name is not: `crontab
// -l` prints the table and `crontab -l -r` also removes it, so a read that only asked
// whether `-l` is present would carve the exception through the rule it is an exception to.
func (f patternForm) namesRead(name string, args []string) bool {
	if !f.matchesExactly(name, args) {
		return false
	}
	words := make([]string, 0, len(args))
	for _, arg := range args {
		// A read holds only for a line whose every word is literal. A quoted or escaped flag (`"-S"`, `\-C`, `-'l'`) is a flag the read does not name as written, and an expansion,
		// a substitution, a glob or a brace may come to a flag anywhere in a word once the shell splits it (`gzip -d x$IFS-S -c a-c`: `-S` takes the `-c` as its suffix).
		word := removeQuotes(arg)
		if strings.HasPrefix(word, "-") && word != arg || !literalWord(arg) {
			return false
		}
		words = append(words, word)
		if strings.HasPrefix(word, "-") && !f.namesFlag(word) {
			return false
		}
	}
	// matchesExactly folds case; the read's own flags must be given in theirs (`xz -C` is no `-c`).
	for _, flag := range f.flags {
		if !flagGiven(flag, words) {
			return false
		}
	}
	return true
}

// literalWord reports whether a word comes to its own text whatever the shell does: no `$` or backtick (quoted or not), no glob character and no brace with a comma or a `..` in it.
// A backslash escape is literal (`\;` after find's -exec).
func literalWord(word string) bool {
	if strings.ContainsAny(word, "$`*?[") {
		return false
	}
	if open := strings.IndexByte(word, '{'); open >= 0 && strings.IndexByte(word[open:], '}') > 0 {
		inner := word[open:]
		return !strings.Contains(inner, ",") && !strings.Contains(inner, "..")
	}
	return true
}

// flagGiven reports whether a flag is among words as written: the word itself, a long flag with `=value`, or a short letter inside a cluster of short letters, case kept.
func flagGiven(flag string, words []string) bool {
	short := len(flag) == 2 && flag[0] == '-' && flag[1] != '-'
	for _, word := range words {
		if word == flag || strings.HasPrefix(flag, "--") && strings.HasPrefix(word, flag+"=") {
			return true
		}
		if short && strings.HasPrefix(word, "-") && !strings.HasPrefix(word, "--") && strings.Contains(word[1:], flag[1:]) {
			return true
		}
	}
	return false
}

// namesFlag reports whether a flag of an invocation is one the read names, case kept: as written, or a cluster of short letters each named on its own (`gzip -dc` is the read
// `gzip -d -c`). A letter the read does not name (`-dcf`), or one in another case (`xz -dC crc32`, whose `-C` takes a value), is not.
func (f patternForm) namesFlag(arg string) bool {
	if slices.Contains(f.flags, arg) {
		return true
	}
	if strings.HasPrefix(arg, "--") || len(arg) < 3 {
		return false
	}
	for _, letter := range arg[1:] {
		if !slices.Contains(f.flags, "-"+string(letter)) {
			return false
		}
	}
	return true
}

// spellsName reports whether a word, behind a wrapper whose options hid the command, can be the command a pattern names: its basename as the shell hands it over (`r""m` and `r\m` are `rm`), or
// a glob that can expand to the name (`/bin/r[m]`, `/bin/[r][m]`, `r?`, `g?t`). Which word is the command is not known there. A glob with a `*` is an argument as often as a name (`[a-z]*`,
// `*`), so it must hold a letter of its own outside a class and a wildcard, or `xargs -n1 ls [a-z]*` would pause; one without a `*` has the length of what it matches and is read whatever
// it is made of.
func spellsName(word, name string) bool {
	base := strings.ToLower(commandWord(removeQuotes(word)))
	if base == name {
		return true
	}
	if !strings.ContainsAny(base, "*?[") || strings.Contains(base, "*") && !hasLiteralLetter(base) {
		return false
	}
	ok, _ := path.Match(bashGlob(base), name)
	return ok
}

// bashGlob is a shell glob in the dialect Go's matcher reads. A class differs in three ways: bash negates with `[!x]` (Go only with `[^x]`, and it reads `[!x]` as a class holding `!`), a `]`
// right after the opening is a member (`[]x]`, where Go refuses the pattern), and `[:alpha:]` names a set. `/bin/[!a]m`, `/bin/[]r]m` and `/bin/[[:lower:]]m` each expand to `/bin/rm`. A `[` with
// no closing `]` is a plain `[`, as bash has it.
func bashGlob(pattern string) string {
	var out strings.Builder
	for i := 0; i < len(pattern); i++ {
		switch c := pattern[i]; {
		case c == '\\' && i+1 < len(pattern):
			out.WriteString(pattern[i : i+2])
			i++
		case c != '[':
			out.WriteByte(c)
		default:
			class, end, ok := bashClass(pattern, i)
			if !ok {
				out.WriteString(`\[`)
				continue
			}
			out.WriteString(class)
			i = end
		}
	}
	return out.String()
}

// bashClass reads the class that opens at pattern[at] and returns it in Go's dialect and the index of its closing `]`.
func bashClass(pattern string, at int) (string, int, bool) {
	i := at + 1
	class := "["
	if i < len(pattern) && (pattern[i] == '!' || pattern[i] == '^') {
		class += "^"
		i++
	}
	for first := i; i < len(pattern); i++ {
		switch c := pattern[i]; {
		case c == ']' && i > first:
			return class + "]", i, true
		case c == ']' || c == '[' && !strings.HasPrefix(pattern[i:], "[:"):
			class += `\` + string(c)
		case c == '\\' && i+1 < len(pattern):
			class += pattern[i : i+2]
			i++
		case c == '[':
			name, _, found := strings.Cut(pattern[i+2:], ":]")
			set, known := posixClasses[name]
			if !found || !known {
				class += `\[`
				continue
			}
			class += set
			i += len(name) + 3
		default:
			class += string(c)
		}
	}
	return "", 0, false
}

// posixClasses are the sets `[:name:]` stands for inside a class, as ranges Go's matcher reads.
var posixClasses = map[string]string{
	"alpha": "a-zA-Z", "digit": "0-9", "alnum": "a-zA-Z0-9", "lower": "a-z", "upper": "A-Z", "xdigit": "0-9A-Fa-f", "space": " \t\n\v\f\r", "blank": " \t",
	"punct": "!-/:-@\\[-`{-~", "print": " -~", "graph": "!-~", "cntrl": "\x00-\x1f\x7f",
}

// GlobMatch reports whether a shell glob matches a name, as bash expands it (`*` and `?` stay inside one path component, `[!x]` negates). A pattern Go cannot read matches nothing.
func GlobMatch(pattern, name string) bool {
	ok, err := filepath.Match(bashGlob(pattern), name)
	return err == nil && ok
}

// hasLiteralLetter reports whether a glob has a letter that stands for itself: one outside a bracket class.
func hasLiteralLetter(glob string) bool {
	inClass := false
	for _, r := range glob {
		switch {
		case r == '[':
			inClass = true
		case r == ']':
			inClass = false
		case !inClass && (r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z'):
			return true
		}
	}
	return false
}

// wordsAt finds this pattern's invocation inside a segment whose command word a wrapper's
// own options hid, and returns the words after the command it matched on.
//
// The qualifiers are searched once for a run of occurrences, not once per occurrence: an occurrence's words are a tail of an earlier one's, so when the earlier one's search found no
// qualifier and no bare `--` stands between them (where the earlier search stopped), the later one's cannot find one either. Searching every occurrence made a name repeated behind a
// wrapper (`strace tar tar …`) quadratic.
func (f patternForm) wordsAt(words []string, read bool) ([]string, bool) {
	present := qualifierMayBePresent
	if read {
		present = qualifierPresent
	}
	failed, dashes := -1, -1
	for i, word := range words {
		if word == "--" {
			dashes = i
		}
		if !spellsName(word, f.name) || !f.namesSubcommands(f.name, words[i+1:]) {
			continue
		}
		if failed >= 0 && dashes < failed {
			continue
		}
		if f.qualifiersIn(words[i+1:], present) {
			return words[i+1:], true
		}
		failed = i
	}
	return nil, false
}

// qualifierPresent reports whether a flag or operand prefix the pattern requires is in this
// invocation. `--hard`, `--hard=x` and a short flag inside a cluster all count (`git clean
// -fdx` is `-f` as much as `git clean -f` is). The cluster test reads a single-dash word as
// a bag of letters, so it can over-match a long option spelled with one dash: a pause on a
// command the pattern already names, the direction this may be wrong in.
func qualifierPresent(qualifier string, args []string) bool {
	clustered := strings.HasPrefix(qualifier, "-") &&
		!strings.HasPrefix(qualifier, "--") && len(qualifier) == 2
	for _, arg := range args {
		arg = strings.ToLower(strings.Trim(arg, `"'`))
		if strings.HasSuffix(qualifier, "=") {
			if strings.HasPrefix(arg, qualifier) {
				return true
			}
			continue
		}
		if arg == qualifier || strings.HasPrefix(arg, qualifier+"=") {
			return true
		}
		if clustered && strings.HasPrefix(arg, "-") && !strings.HasPrefix(arg, "--") &&
			strings.ContainsRune(arg[1:], rune(qualifier[1])) {
			return true
		}
	}
	return false
}

// qualifierMayBePresent is qualifierPresent for a pattern that stops a command: it also counts every spelling that the shell or the program turns into the flag. The quotes come off
// first (`--'hard'` is `--hard`); a long flag is also any abbreviation of it, since getopt_long and git's option parser take a unique prefix (`--har`, `git clean --forc`); and a word the shell
// builds or globs (`--hard$E`, `--ha${x}rd`, `--har[d]`, `-f$X`, a bare `$X`) counts when what it may come to can be the flag: its literal head is a prefix of the flag or the flag a prefix
// of the head, any single-dash cluster for a short flag. The family is open (an expansion can come to anything), so it fails closed: such a word pauses the pattern it may name, as
// `git reset "$x"` now does. The scan stops at a bare `--` that is no option's value (takesDashesAsValue), after which a word is an operand, not a flag. A read never uses this (matchesExactly), so no spelling can widen an exception.
func qualifierMayBePresent(qualifier string, args []string) bool {
	if qualifierPresent(qualifier, args) {
		return true
	}
	long := strings.HasPrefix(qualifier, "--")
	clustered := !long && strings.HasPrefix(qualifier, "-") && len(qualifier) == 2
	for i, arg := range args {
		if arg == "--" && (i == 0 || !takesDashesAsValue(args[i-1])) {
			return false
		}
		head, open := literalHead(arg)
		head = strings.ToLower(head)
		if open {
			if head == "" || strings.HasPrefix(qualifier, head) || strings.HasPrefix(head, qualifier) ||
				clustered && strings.HasPrefix(head, "-") && !strings.HasPrefix(head, "--") {
				return true
			}
			continue
		}
		word := strings.ToLower(removeQuotes(arg))
		if qualifierPresent(qualifier, []string{word}) {
			return true
		}
		if name, _, _ := strings.Cut(word, "="); long && strings.HasPrefix(name, "--") && len(name) > 2 && strings.HasPrefix(qualifier, name) {
			return true
		}
	}
	return false
}

// takesDashesAsValue reports whether an option takes the word after it as its value, so a `--` there is that value and does not end the options: git's `-e`/`--exclude` (clean, ls-files),
// `--namespace`, `-C`, `-c`, `--git-dir` and `--work-tree` (`git clean -e -- --forc`, `git --namespace -- reset --har`), a short cluster that ends in `e` (`git clean -xe -- -f`), and a long
// one by any abbreviation git takes (`--excl`).
func takesDashesAsValue(option string) bool {
	word := removeQuotes(option)
	switch word {
	case "-e", "-C", "-c", "--namespace", "--git-dir", "--work-tree":
		return true
	}
	if strings.HasPrefix(word, "--") {
		return len(word) > 4 && strings.HasPrefix("--exclude", word)
	}
	return len(word) > 2 && strings.HasPrefix(word, "-") && strings.HasSuffix(word, "e")
}

// anyWordMatches reports whether any word of a wrapper-prefixed segment names a pattern.
// Used only where a wrapper's own options hid the command word (see CommandOf). Each word's
// basename is tried as the command word, so `git push` still needs its two words in order.
// Not the general path: matching every word of every command would pause on an argument
// that merely spells a dangerous name, worth paying only where the alternative is no check.
func anyWordMatches(words []string, patterns bashPatterns) bool {
	// A read exempts the command it names and no other: with no single command word here, an
	// exemption answering for the whole segment would let `launchctl list` speak for an `rm`
	// standing beside it.
	exempt := map[string]bool{}
	for _, form := range patterns.reads {
		if args, ok := form.wordsAt(words, true); ok && form.namesRead(form.name, args) {
			exempt[form.name] = true
		}
	}
	for _, form := range patterns.stops {
		if exempt[form.name] {
			continue
		}
		if _, ok := form.wordsAt(words, false); ok {
			return true
		}
	}
	return false
}
