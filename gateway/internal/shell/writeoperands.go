package shell

import (
	"slices"
	"strings"
)

// WHAT A PROGRAM WRITES THROUGH ITS OWN OPTIONS AND OPERANDS. fileWriters are the programs whose job is to write a named file; these are programs whose job is something else and
// which write a file or work in a directory when an option or an operand says so: `sort -o`, `tar -C`, `unzip -d`, `git --output`, `find -exec cp … \;`, `gcc -o`. Each is read by its own row
// (writeRows) or reader (tar, git, find), and what it names is measured as a destination the way a redirect's target is. A row lists the letters that carry a destination and the other letters
// that take a value, so a cluster is read as getopt reads it (`-uo/etc/x` is `-u -o /etc/x`); a long destination counts by any abbreviation getopt_long takes. Getting a letter wrong costs a
// destination read where there is none: a letter not listed is read as a switch, and the scan goes on through its cluster. A long option the row does not know may take the next word, so
// a destination by position is read both ways (rowWrites), and a row's long name counts by any prefix; a letter that takes a value and is not listed can still hide one, which is a miss.
//
// The family is open: any program can write where an argument says. What this closes is the programs and the option names that mean "write here" (outputLongs, for a program no row names);
// what stays open is a program with a destination of its own spelling that no row lists (`ssh-keygen -f`, `sqlite3 FILE`, `gzip FILE` writing `FILE.gz` beside it). Those are the "bare name
// the list does not carry" of writetargets.go, and the runner's mounts are the boundary for them, not this reader.

// writeRow is one program's destinations: short letters whose value is a destination, other letters that take a value, long names whose value is one, and which operands are destinations
// (all of them, or by position counting from zero; none when operands is nil); archive: 7z's form, whose command letter (`a`, `u`, `d`, `rn`) writes the archive its next operand names. glued: the program's single-dash words are whole options, not clusters (`gcc -Wno-x`, `go -overlay`), so only
// a word that opens with a destination letter carries one (`-o out`, `-oout`, `-o=out`); words: single-dash whole options whose next word is a destination (`openssl -out F`).
type writeRow struct {
	short, valued string
	long          []string
	operands      []int
	allOperands   bool
	glued         bool
	words         []string
	archive       bool
}

var compilerRow = writeRow{short: "o", glued: true, long: []string{"--output", "--out-dir", "--Map"}, words: []string{"-MF", "-MJ", "-Map"}}

// writeRows are read by programWrites. sort spills to its `-T` directory; strace and ltrace log to `-o`; mktemp creates in `-p` or in the directory its template names; uniq, xxd and split write
// their second operand; zip writes its first (the archive); cpio copies into its operand in pass-through mode; unzip extracts into `-d`; 7z into a glued `-o`, and its `a`, `u`, `d` or `rn` write the archive named next; a compiler writes `-o`, its dependency file (`-MF`, `-MJ`) and ld's map (`-Map`, `--Map`); script logs to its first operand
// and its `-I`/`-O`/`-B`/`-T` files.
var writeRows = map[string]writeRow{
	"sort":    {short: "oT", valued: "ktS", long: []string{"--output", "--temporary-directory"}},
	"strace":  {short: "o", valued: "abeEIOpPsSuUX", long: []string{"--output"}},
	"ltrace":  {short: "o", valued: "aADeFlnpsuwx", long: []string{"--output"}},
	"iconv":   {short: "o", valued: "ft", long: []string{"--output"}},
	"base64":  {short: "o", valued: "bw", long: []string{"--output"}},
	"mktemp":  {short: "p", long: []string{"--tmpdir"}, allOperands: true},
	"uniq":    {valued: "fsw", operands: []int{1}},
	"xxd":     {valued: "cglson", operands: []int{1}},
	"split":   {valued: "abClnpt", operands: []int{1}},
	"zip":     {short: "Ob", valued: "ntPs", long: []string{"--output-file", "--temp-path"}, operands: []int{0}},
	"cpio":    {short: "DFO", valued: "EHIMRV", long: []string{"--directory", "--file"}, allOperands: true},
	"unzip":   {short: "d", valued: "P"},
	"script":  {short: "IOBT", valued: "cEmo", long: []string{"--log-in", "--log-out", "--log-io", "--log-timing"}, operands: []int{0}},
	"openssl": {words: []string{"-out", "-keyout"}},
	"7z":      {short: "o", glued: true, archive: true},
	"7za":     {short: "o", glued: true, archive: true},
	"7zz":     {short: "o", glued: true, archive: true},
	"javac":   {short: "dsh", glued: true},
	"go":      {short: "o", glued: true},
	"gcc":     compilerRow, "cc": compilerRow, "g++": compilerRow, "c++": compilerRow, "clang": compilerRow, "clang++": compilerRow, "tcc": compilerRow, "rustc": compilerRow,
	"ld": compilerRow, "ld.lld": compilerRow, "ld.gold": compilerRow, "as": compilerRow,
}

// outputLongs are the long option names that mean "write here" in any program no row names (`--output=F`, `--outdir D`), matched whole and without case (`--outDir`). A relative value lands
// in the call's directory and a device (`/dev/null`) is none, so `kubectl get po --output json` and `--output=/dev/null` do not ask; an absolute one is measured like any destination.
var outputLongs = []string{"--output", "--output-file", "--output-dir", "--output-directory", "--outfile", "--out-file", "--outdir", "--out-dir", "--out"}

// writesHere stands among a program's destinations for the directory it runs in, named by no word: tar extracting with no `-C`, unzip with no `-d`, a git subcommand that writes the work
// tree it stands in. It measures nothing where the line stays in the call's directory (or moves only below it), and is a destination that cannot be placed where the line moves elsewhere
// first (`cd /etc && tar -xf a.tar`), held as a relative write is.
const writesHere = "\x00here"

// feeders run the command they are given with words read from their input or from a list appended (`echo /etc/x | xargs touch`, `parallel touch ::: /etc/x`), so a writer behind one writes
// where those words say, which is not on the line.
var feeders = map[string]bool{"xargs": true, "parallel": true}

// programWrites is what one command writes by its options and operands: the destinations it names (raw words, for the caller to resolve), and a reason when where it writes cannot be read from
// the line. name is folded; a writer behind a feeder (feeders) is asked by the caller, which sees the segment's words.
func programWrites(name string, args []string) (dests []string, unsure string) {
	switch name {
	case "tar", "gtar", "bsdtar":
		return tarWrites(args)
	case "git":
		return gitWrites(args), ""
	case "find":
		return findWrites(args)
	case "unzip":
		reads := false
		for _, arg := range args {
			word := removeQuotes(arg)
			if strings.HasPrefix(word, "-") && !strings.HasPrefix(word, "--") && strings.ContainsAny(word, ":^") {
				return nil, "unzip -: (or -^) lets an archive's member names climb out of the directory it extracts into, so where it writes cannot be read from the line"
			}
			reads = reads || strings.HasPrefix(word, "-") && !strings.HasPrefix(word, "--") && strings.ContainsAny(word[1:], "ltZpvcz")
		}
		if dests := rowWrites(writeRows["unzip"], args); len(dests) > 0 || reads {
			return dests, ""
		}
		return []string{writesHere}, ""
	}
	if row, ok := writeRows[name]; ok {
		return rowWrites(row, args), ""
	}
	return longOutputs(args), ""
}

// rowWrites reads a command's words by its row.
func rowWrites(row writeRow, args []string) []string {
	var dests, operands []string
	shifts := 0
	for i := 0; i < len(args); i++ {
		arg := args[i]
		word := removeQuotes(arg)
		next := func() {
			if i+1 < len(args) {
				i++
				dests = append(dests, args[i])
			}
		}
		switch {
		case word == "--":
			operands = append(operands, args[i+1:]...)
			i = len(args)
		case !strings.HasPrefix(word, "-") || word == "-":
			operands = append(operands, arg)
		case optionComputes(arg):
			// An option the line builds may be any of them. For a file writer Classify holds it (isComputedTarget); for any other program writeTargets drops it, the residual named above
			// (`sort -o$E /etc/x a` passes).
			dests = append(dests, arg)
		case slices.Contains(row.words, word):
			next()
		case strings.Contains(word, "=") && slices.Contains(row.words, word[:strings.IndexByte(word, '=')]):
			dests = append(dests, word[strings.IndexByte(word, '=')+1:]) // `openssl genrsa -out=F`, `-MF=F`
		case strings.HasPrefix(word, "--"):
			long, value, glued := strings.Cut(word, "=")
			if !prefixOf(long, row.long) {
				// A long option the row does not know may take the next word as its value (`uniq --skip-fields 1 a OUT`), so an operand position may be one word later.
				if !glued && i+1 < len(args) {
					shifts++
				}
				continue
			}
			if glued {
				dests = append(dests, value)
			} else {
				next()
			}
		case row.glued:
			if len(word) < 2 || strings.IndexByte(row.short, word[1]) < 0 {
				continue
			}
			if value := strings.TrimPrefix(word[2:], "="); value != "" {
				dests = append(dests, value)
			} else {
				next()
			}
		default:
			for k := 1; k < len(word); k++ {
				if strings.IndexByte(row.short, word[k]) >= 0 {
					if k+1 < len(word) {
						dests = append(dests, word[k+1:])
					} else {
						next()
					}
					break
				}
				if strings.IndexByte(row.valued, word[k]) >= 0 {
					if k+1 == len(word) {
						i++
					}
					break
				}
			}
		}
	}
	if row.allOperands {
		return append(dests, operands...)
	}
	if row.archive && len(operands) > 1 {
		if letter := strings.ToLower(removeQuotes(operands[0])); letter == "a" || letter == "u" || letter == "d" || letter == "rn" {
			dests = append(dests, operands[1])
		}
	}
	// Each long option the row does not know may or may not have taken a word, so a destination by position is any of the words it may be.
	for _, at := range row.operands {
		for k := at; k <= at+shifts && k < len(operands); k++ {
			dests = append(dests, operands[k])
		}
	}
	return dests
}

// prefixOf reports whether a long option as given is one of a row's names or any prefix of one (`sort --o=F` is `--output` to sort's getopt_long, the only option it has that opens so): a
// row lists the names that carry a destination, and a prefix of one that the program would read as another option costs a destination read where there is none, never one missed.
func prefixOf(given string, names []string) bool {
	if len(given) < 3 {
		return false
	}
	for _, name := range names {
		if strings.HasPrefix(name, given) {
			return true
		}
	}
	return false
}

// optionComputes reports whether an option word holds an expansion: what it comes to may be any option, a destination among them.
func optionComputes(arg string) bool {
	head, _ := literalHead(arg)
	return strings.HasPrefix(head, "-") && strings.ContainsAny(arg, "$`")
}

// abbreviates reports whether a long option as given is one of names or an abbreviation getopt_long takes for it (three characters past the dashes at least, so `--o` is no `--output`).
func abbreviates(given string, names []string) bool {
	for _, name := range names {
		if given == name || len(given) >= 5 && strings.HasPrefix(name, given) {
			return true
		}
	}
	return false
}

// longOutputs are the values of outputLongs in a program no row names.
func longOutputs(args []string) []string {
	var dests []string
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		if word == "--" {
			break
		}
		long, value, glued := strings.Cut(word, "=")
		if !slices.Contains(outputLongs, strings.ToLower(long)) {
			continue
		}
		if glued {
			dests = append(dests, value)
		} else if i+1 < len(args) {
			i++
			dests = append(dests, args[i])
		}
	}
	return dests
}

// tarValued are tar's short letters that take a value, in the order an old-style cluster (`tar cfC a.tar /etc`) takes them from the words after it.
const tarValued = "bCfFgHIKLNTVX"

// tarWrites reads tar: the archive it writes in a mode that writes one (create, append, update, catenate, delete), the directory it extracts into (`-C`, `--directory`, `--one-top-level`) in
// any other mode, and the snapshot and index files it keeps. Extracting by absolute member names (`-P`) and removing what it archived (`--remove-files`) reach paths the archive or the operands
// name, which this does not read, so they are unsure.
func tarWrites(args []string) (dests []string, unsure string) {
	var archives, dirs []string
	creates, extracts := false, false
	note := func(letter byte, value string) {
		switch letter {
		case 'x':
			extracts = true
		case 'c', 'r', 'u', 'A':
			creates = true
		case 'P':
			unsure = "tar -P keeps the absolute names an archive's members carry, so where it writes cannot be read from the line"
		case 'f':
			archives = append(archives, value)
		case 'C':
			dirs = append(dirs, value)
		case 'g':
			dests = append(dests, value)
		}
	}
	i := 0
	if len(args) > 0 && !strings.HasPrefix(removeQuotes(args[0]), "-") {
		// The old style: a first word of letters, each valued one taking the next word in turn.
		cluster := removeQuotes(args[0])
		i = 1
		for k := 0; k < len(cluster); k++ {
			value := ""
			if strings.IndexByte(tarValued, cluster[k]) >= 0 && i < len(args) {
				value, i = args[i], i+1
			}
			note(cluster[k], value)
		}
	}
	for ; i < len(args); i++ {
		arg := args[i]
		word := removeQuotes(arg)
		switch {
		case word == "--":
			i = len(args)
		case !strings.HasPrefix(word, "-") || word == "-":
		case optionComputes(arg):
			dests = append(dests, arg)
		case strings.HasPrefix(word, "--"):
			long, value, glued := strings.Cut(word, "=")
			valuedLong := func() string {
				if glued {
					return value
				}
				if i+1 < len(args) {
					i++
					return args[i]
				}
				return ""
			}
			switch {
			case abbreviates(long, []string{"--create", "--append", "--update", "--catenate", "--concatenate", "--delete"}):
				creates = true
			case abbreviates(long, []string{"--extract", "--get"}):
				extracts = true
			case abbreviates(long, []string{"--absolute-names"}):
				note('P', "")
			case abbreviates(long, []string{"--remove-files"}):
				unsure = "tar --remove-files deletes the files it archives, which the line names only as operands tar walks, so what it removes cannot be read from here"
			case abbreviates(long, []string{"--file"}):
				archives = append(archives, valuedLong())
			case abbreviates(long, []string{"--directory"}):
				dirs = append(dirs, valuedLong())
			case abbreviates(long, []string{"--listed-incremental", "--index-file"}):
				dests = append(dests, valuedLong())
			case abbreviates(long, []string{"--one-top-level"}) && glued:
				dirs = append(dirs, value)
			}
		default:
			for k := 1; k < len(word); k++ {
				if strings.IndexByte(tarValued, word[k]) < 0 {
					note(word[k], "")
					continue
				}
				value := word[k+1:]
				if value == "" && i+1 < len(args) {
					i++
					value = args[i]
				}
				note(word[k], value)
				break
			}
		}
	}
	if creates {
		for _, archive := range archives {
			if removeQuotes(archive) != "-" {
				dests = append(dests, archive)
			}
		}
	} else {
		dests = append(dests, dirs...)
		if extracts && len(dirs) == 0 {
			dests = append(dests, writesHere)
		}
	}
	return dests, unsure
}

// gitReads are the git subcommands that read a repository and write nothing of their own, so a `-C` or `--work-tree` elsewhere is no destination for them. `push` changes the remote, not
// the tree, and is the attention rail's (a pattern names it).
var gitReads = map[string]bool{"push": true,
	"status": true, "log": true, "show": true, "diff": true, "rev-parse": true, "ls-files": true, "ls-tree": true, "cat-file": true, "rev-list": true, "describe": true, "blame": true,
	"shortlog": true, "grep": true, "version": true, "help": true, "show-ref": true, "for-each-ref": true, "ls-remote": true,
}

// gitWrites reads git: the repository a `-C`, `--git-dir` or `--work-tree` puts it in (unless the subcommand only reads), an `--output` file (`git log --output=F`, `git diff --output F`,
// any abbreviation), `format-patch -o DIR`, `archive -o F`, the directory `clone` and `init` make, `worktree add PATH`, `bundle create FILE` and `checkout-index --prefix=P`.
func gitWrites(args []string) []string {
	var dests, repo []string
	i := 0
	for ; i < len(args); i++ {
		word := removeQuotes(args[i])
		if !strings.HasPrefix(word, "-") {
			break
		}
		long, value, glued := strings.Cut(word, "=")
		switch {
		case word == "-C" || long == "--git-dir" || long == "--work-tree":
			if glued {
				repo = append(repo, value)
			} else if i+1 < len(args) {
				i++
				repo = append(repo, args[i])
			}
		case optionComputes(args[i]):
			repo = append(repo, args[i])
		case gitValuedOptions[word] || word == "-c" || word == "--config-env":
			i++
		}
	}
	if i >= len(args) {
		return repo
	}
	sub, rest := strings.ToLower(removeQuotes(args[i])), args[i+1:]
	if !gitReads[sub] {
		dests = append(dests, repo...)
		if len(repo) == 0 {
			dests = append(dests, writesHere)
		}
	}
	var operands []string
	for k := 0; k < len(rest); k++ {
		arg := rest[k]
		word := removeQuotes(arg)
		next := func() {
			if k+1 < len(rest) {
				k++
				dests = append(dests, rest[k])
			}
		}
		switch {
		case word == "--":
			// After a bare `--` every word is an operand (`git clone -- SRC DST` clones into DST).
			operands = append(operands, rest[k+1:]...)
			k = len(rest)
		case !strings.HasPrefix(word, "-"):
			operands = append(operands, arg)
		case optionComputes(arg):
			dests = append(dests, arg)
		case strings.HasPrefix(word, "--"):
			long, value, glued := strings.Cut(word, "=")
			if len(long) >= 4 && (strings.HasPrefix("--output-directory", long) || long == "--separate-git-dir" || sub == "checkout-index" && strings.HasPrefix("--prefix", long)) {
				if glued {
					dests = append(dests, value)
				} else {
					next()
				}
			} else if !glued && gitLongValued[long] {
				k++
			}
		case (sub == "format-patch" || sub == "archive") && strings.HasPrefix(word, "-o"):
			if len(word) > 2 {
				dests = append(dests, word[2:])
			} else {
				next()
			}
		case strings.ContainsAny(word[1:], gitWriteShorts[sub]) && strings.IndexAny(word[1:], gitWriteShorts[sub]) == len(word)-2:
			k++
		}
	}
	// The directory clone, init and worktree make is measured when it leaves the call's directory (absolute, `~`, or climbing with `..`): one inside it is where `git clone URL` with no
	// directory lands too, which names nothing, and the two spellings answer alike. A word the line takes for an operand that is a value (`core.hooksPath=./h` behind a built `-c`) stays
	// relative and is not read as a destination either.
	var made []string
	switch {
	case sub == "clone" && len(operands) > 1:
		made = operands[1:]
	case sub == "init":
		made = operands
	case sub == "worktree" && len(operands) > 1 && removeQuotes(operands[0]) == "add":
		made = operands[1:2]
	case sub == "worktree" && len(operands) > 2 && removeQuotes(operands[0]) == "move":
		made = operands[2:3]
	case sub == "bundle" && len(operands) > 1 && removeQuotes(operands[0]) == "create":
		dests = append(dests, operands[1])
	}
	for _, dir := range made {
		if text := removeQuotes(dir); strings.HasPrefix(text, "/") || strings.HasPrefix(text, "~") || text == ".." || strings.HasPrefix(text, "../") || strings.Contains(text, "/../") {
			dests = append(dests, dir)
		}
	}
	return dests
}

// gitWriteShorts are the short letters that take a value, for the subcommands gitWrites reads by operand.
var gitWriteShorts = map[string]string{"clone": gitValuedShorts["clone"], "worktree": "bB", "init": "", "bundle": ""}

// gitLongValued are the long options of the subcommands gitWrites reads by operand that take the next word as their value, so the word is not taken for the directory they write. One missing
// costs a value read as an operand, which is measured as a destination too: a pause, never a miss.
var gitLongValued = map[string]bool{
	"--origin": true, "--branch": true, "--upload-pack": true, "--template": true, "--reference": true, "--reference-if-able": true, "--depth": true, "--shallow-since": true,
	"--shallow-exclude": true, "--jobs": true, "--config": true, "--server-option": true, "--filter": true, "--bundle-uri": true, "--ref-format": true, "--reason": true,
	"--object-format": true, "--shared": true, "--initial-branch": true,
}

// findExecs are the actions of find that run a command, up to a `;` or a `+`.
var findExecs = map[string]bool{"-exec": true, "-execdir": true, "-ok": true, "-okdir": true}

// findAsks reports whether a find action asks before each run (`-ok`, `-okdir`), which takes no `{} +` batch.
func findAsks(action string) bool {
	return action == "-ok" || action == "-okdir"
}

// findActionEnd is the index of the word that ends the command the action at args[from-1] runs: a `;`, or for `-exec` and `-execdir` a `+` right after a `{}` (GNU and BSD find
// alike); any other `+` is an argument (`find . -exec cp + /etc/x \;` copies a file named `+` to /etc/x). `-ok` and `-okdir` end only at a `;` (`find . -ok cp {} + /etc/x \;`
// copies to /etc/x). len(args) when none does.
func findActionEnd(args []string, from int) int {
	batches := from > 0 && !findAsks(removeQuotes(args[from-1]))
	for end := from; end < len(args); end++ {
		if word := removeQuotes(args[end]); word == ";" || batches && word == "+" && end > from && removeQuotes(args[end-1]) == "{}" {
			return end
		}
	}
	return len(args)
}

// findWrites reads find: the file an `-fprint`, `-fprint0`, `-fprintf` or `-fls` writes, and what the command an `-exec` runs writes, read as a command of the line is (wrappers peeled,
// its own row). A `{}` in that command's destination is a path find found under one of its starting points, so the starting points are what is measured.
func findWrites(args []string) (dests []string, unsure string) {
	var starts []string
	for _, arg := range args {
		word := removeQuotes(arg)
		if strings.HasPrefix(word, "-") || word == "(" || word == "!" {
			break
		}
		starts = append(starts, arg)
	}
	if len(starts) == 0 {
		starts = []string{"."}
	}
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		switch {
		case word == "-fprint" || word == "-fprint0" || word == "-fprintf" || word == "-fls":
			if i+1 < len(args) {
				dests = append(dests, args[i+1])
			}
		case findExecs[word]:
			end := findActionEnd(args, i+1)
			words := args[i+1 : end]
			name, rest, _ := commandOf(&segment{words: words})
			name = strings.ToLower(name)
			inner, why := commandWrites(name, withEnvOptions(name, words, rest, &unsure)) // `-exec GIT_DIR=/etc git init`
			if why != "" {
				unsure = why
			}
			for _, dest := range inner {
				text := removeQuotes(dest)
				switch {
				case !strings.Contains(text, "{}"):
					dests = append(dests, dest)
				case strings.HasPrefix(text, "{}") || strings.HasPrefix(text, "./{}"):
					dests = append(dests, starts...)
				default:
					unsure = "find -exec writes to a path built around the name it found, so where it lands cannot be read from the line"
				}
			}
			i = end
		}
	}
	return dests, unsure
}

// commandWrites is every destination one command names by its options and operands: a file writer's (writerOperands), dd's `of=`, and programWrites'.
func commandWrites(name string, args []string) (dests []string, unsure string) {
	if name == "dd" {
		for _, arg := range args {
			if value, ok := strings.CutPrefix(removeQuotes(arg), "of="); ok {
				dests = append(dests, value)
			}
		}
		return dests, ""
	}
	if fileWriters[name] || writesInPlace(name, args) {
		return writerOperands(name, args), ""
	}
	return programWrites(name, args)
}

// isWriter reports whether a command word is one commandWrites reads a destination of.
func isWriter(name string, args []string) bool {
	_, row := writeRows[name]
	return fileWriters[name] || writesInPlace(name, args) || row || name == "dd" || name == "tar" || name == "gtar" || name == "bsdtar" || name == "git" || name == "find"
}

// writesItsOperands reports whether a command writes where its operands say (a file writer, an edit in place, a row whose operands are destinations), so words appended to it may be destinations.
func writesItsOperands(name string, args []string) bool {
	row, ok := writeRows[name]
	return fileWriters[name] || writesInPlace(name, args) || ok && (row.allOperands || len(row.operands) > 0)
}

// fedWriter reports whether a segment runs a writer behind a feeder (feeders): the words the writer is given come from the feeder's input, not from the line. The writer is the command the
// feeder runs (feederCommand: the first word after its own options, a wrapper before it peeled as CommandOf peels one), so a word the command is given (`xargs grep install`, a search term
// that names a writer) is not taken for it. Where the feeder's options are not all known, or a wrapper's own options hide the command, every later word is asked, as before.
func fedWriter(words []string) bool {
	for i, word := range words {
		feeder := strings.ToLower(commandWord(removeQuotes(word)))
		if !feeders[feeder] {
			continue
		}
		// `parallel touch ::: x` takes its words from the line itself, which the writer's operands already hold; `::::` reads them from a file, and no `:::` from the input.
		if feeder == "parallel" && slices.ContainsFunc(words[i+1:], func(w string) bool { return strings.HasPrefix(removeQuotes(w), ":::") }) &&
			!slices.ContainsFunc(words[i+1:], func(w string) bool { return strings.HasPrefix(removeQuotes(w), "::::") }) {
			continue
		}
		rest := words[i+1:]
		if at, known := feederCommand(feeder, rest); known {
			if at >= len(rest) {
				continue
			}
			name, args, _ := commandOf(&segment{words: rest[at:]})
			if name = strings.ToLower(name); name != wrapperUnresolved {
				if writesItsOperands(name, args) {
					return true
				}
				continue
			}
			rest = args
		}
		for k, word := range rest {
			if name := strings.ToLower(commandWord(removeQuotes(word))); writesItsOperands(name, rest[k+1:]) && !strings.HasPrefix(removeQuotes(word), "-") {
				return true
			}
		}
	}
	return false
}

// feederSpecs are the feeders' own options, as wrapperSpec reads them; xargs' `-e`, `-i` and `-l` take a value only glued to them (feederGlued).
var feederSpecs = map[string]wrapperSpec{
	"xargs": {switches: "0rtpxo", valued: "adEILnPsRSJ", long: map[string]longOpt{
		"--null": switchOpt, "--no-run-if-empty": switchOpt, "--verbose": switchOpt, "--interactive": switchOpt, "--exit": switchOpt, "--open-tty": switchOpt, "--show-limits": switchOpt,
		"--arg-file": valuedOpt, "--delimiter": valuedOpt, "--eof": optionalOpt, "--replace": optionalOpt, "--max-lines": optionalOpt, "--max-args": valuedOpt, "--max-procs": valuedOpt,
		"--max-chars": valuedOpt, "--process-slot-var": valuedOpt, "--version": switchOpt, "--help": switchOpt}},
	"parallel": wrapperSpecs["parallel"],
}

var feederGlued = map[string]string{"xargs": "eil"}

// feederCommand is the index in a feeder's words of the command it runs, past its own options, and whether every option was known: an unknown one may take the next word, so which word is
// the command is not known.
func feederCommand(feeder string, words []string) (int, bool) {
	spec := feederSpecs[feeder]
	for i := 0; i < len(words); i++ {
		text, computed := literalHead(words[i])
		if computed && strings.HasPrefix(text, "-") && !strings.ContainsAny(words[i], "$`*?[~,") {
			text, computed = removeQuotes(words[i]), false // a brace the shell leaves as it is (`-I{}`)
		}
		switch {
		case computed && (text == "" || text[0] == '-'):
			return 0, false
		case text == "--":
			return i + 1, true
		case !strings.HasPrefix(text, "-") || text == "-":
			return i, true
		case strings.HasPrefix(text, "--"):
			name, _, glued := strings.Cut(text, "=")
			opt, ok := spec.long[name]
			if !ok {
				opt, ok = uniqueLong(spec.long, name)
			}
			if !ok {
				return 0, false
			}
			if opt.valued && !glued {
				i++
			}
		default:
			for k := 1; k < len(text); k++ {
				if strings.IndexByte(feederGlued[feeder], text[k]) >= 0 {
					break
				}
				if strings.IndexByte(spec.valued, text[k]) >= 0 {
					if k == len(text)-1 {
						i++
					}
					break
				}
				if strings.IndexByte(spec.switches, text[k]) < 0 {
					return 0, false
				}
			}
		}
	}
	return len(words), true
}
