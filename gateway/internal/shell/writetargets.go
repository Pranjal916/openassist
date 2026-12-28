package shell

import (
	"os"
	"path"
	"path/filepath"
	"slices"
	"strings"

	"openassist/gateway/internal/childenv"
)

// ---------------------------------------------------------------- writing into the brain

// fileWriters are commands whose job is to put bytes into a file named on the command line.
// The brain-write rule (`brain-write-not-through-safe-write`) is about a DESTINATION, which
// a denylist of command names cannot see, so these are recognised structurally.
//
// Deliberately short: every entry exists to write a named file, so a false positive means
// refusing something that really was about to write to a note. The residual is not here:
// inline source, a script handed to an interpreter, a shell given a program it cannot read
// and a program named by a path are already irreversible in IsIrreversible, so they pause
// with the command shown. What stays open is a program resolved through `$PATH` by a bare
// name the pattern list does not carry, the limit every entry on that list has: WriteTargets
// closes the spellings that flow, not every spelling.
var fileWriters = map[string]bool{
	"tee": true, "cp": true, "mv": true, "install": true, "truncate": true,
	"ln": true, "rsync": true, "patch": true, "shred": true,
	// They create a file or a directory at the path they are given, so the destination rails read them
	// as they read `tee`: a `touch` or a `mkdir` outside the run's roots asks like a redirect does.
	"touch": true, "mkdir": true,
}

// inPlaceEditors write the file they were given ONLY when asked to edit in place. `sed
// 's/x/y/' note.md` reads a note and prints it, which is ordinary and must not be refused;
// `sed -i.bak 's/x/y/' note.md` rewrites it. The difference is a flag, so it is checked as
// one (writesInPlace) rather than by putting the command in fileWriters and refusing both.
var inPlaceEditors = map[string]bool{"sed": true, "perl": true, "ruby": true, "gawk": true}

func writesInPlace(name string, args []string) bool {
	if !inPlaceEditors[name] {
		return false
	}
	for _, arg := range args {
		if arg == "-i" || strings.HasPrefix(arg, "-i.") || arg == "--in-place" ||
			strings.HasPrefix(arg, "--in-place=") {
			return true
		}
		// Bundled short flags: `sed -ni`, `perl -pi -e`. A word must start with a single dash and
		// hold no `/`, so a sed script such as `s/-i/x/` is not mistaken for one.
		if strings.HasPrefix(arg, "-") && !strings.HasPrefix(arg, "--") &&
			strings.Contains(arg, "i") && !strings.Contains(arg, "/") {
			return true
		}
	}
	return false
}

// discardSinks are redirect destinations that are devices rather than files. Writing to one
// changes nothing on disk, so containment has no subject, and measuring them as paths would
// deny an ordinary build for discarding its own output. Compared after cleaning, because a
// path can wear a device's prefix and lead elsewhere.
var discardSinks = map[string]bool{
	"/dev/null": true, "/dev/stdout": true, "/dev/stderr": true, "/dev/tty": true,
	"/dev/stdin": true,
}

// isDiscardSink reports whether a redirect destination is one of those devices.
func isDiscardSink(target string) bool {
	clean := path.Clean(strings.Trim(target, `"'`))
	if discardSinks[clean] {
		return true
	}
	digits, ok := strings.CutPrefix(clean, "/dev/fd/")
	if !ok || digits == "" {
		return false
	}
	return strings.IndexFunc(digits, func(r rune) bool { return r < '0' || r > '9' }) < 0
}

// expandShellPath performs the two expansions a shell does to a path word before it can
// touch the filesystem: a leading ~ becomes the home directory, and $VAR / ${VAR} become
// their values. Without them `~/x` and `$HOME/x` would be relative paths joined onto cwd, a
// brain write that matches no brain root.
//
// It expands against the CHILD'S environment, NOT this process's; the wrong one is wrong in
// both directions. A variable this gateway holds and a child will not (`$SSH_AUTH_SOCK`, a
// cloud key, this service's own token path) would resolve here to a value the command never
// sees: the gateway predicts a write to one file, the child writes to another, and the
// record spells out the gateway's own value for that variable. A name the child will not
// carry stays as its literal ${name}, which isComputedTarget treats as a destination that
// cannot be named, so the call pauses instead of resolving to a confident guess.
// `~otheruser` is the same unknown.
func expandShellPath(candidate string) string {
	env := childenv.Child()
	if candidate == "~" || strings.HasPrefix(candidate, "~/") {
		if home := env.Home(); home != "" {
			candidate = home + strings.TrimPrefix(candidate, "~")
		}
	}
	return os.Expand(candidate, func(name string) string {
		if v, ok := env.Lookup(name); ok {
			return v
		}
		return "${" + name + "}"
	})
}

// isComputedTarget reports that a write destination cannot be resolved to a path by reading
// alone: the destination twin of the computed command-NAME rule in IsIrreversible. A shell
// EXPANDS a target before it writes: `echo x > ${UNSET}$HOME/brains/note.md` lands on a
// protected note, while WriteTargets (which keeps an unknown var literal so it does not collapse
// to a misleading match) leaves a nowhere-path that matches no root. So a target the gateway
// cannot statically name pauses for a human; a false pause on an odd filename is the
// accepted cost.
func isComputedTarget(rawTarget string) bool {
	t := strings.Trim(rawTarget, `"'`)
	if t == "" {
		return false
	}
	// Command substitution: the destination is whatever a command prints, known only at run
	// time. Caught before expansion because os.Expand does not treat `$(` as a variable.
	if strings.Contains(t, "$(") || strings.ContainsRune(t, '`') {
		return true
	}
	// An option word with an expansion in it (writerOperands hands one on): whatever the gateway's own environment holds, the line may set the name first.
	if strings.HasPrefix(removeQuotes(t), "-") && strings.ContainsRune(t, '$') {
		return true
	}
	t = expandShellPath(t)
	// A $ that survived expansion is a variable the gateway's own environment does not carry;
	// the real shell will expand it (an unset one to empty) and land somewhere this read
	// cannot name. A leading ~ that survived is ~otheruser — the same unknown.
	return strings.ContainsRune(t, '$') || strings.HasPrefix(t, "~")
}

// WriteTargets returns every file this command line would write to, resolved absolute.
//
// One parser serves two rails: the brain-write rule asks whether a target lands inside a
// namespace root, the policy-file rule whether it is exactly the file that decides what is
// allowed. Two walks of the command line is how one ends up narrower than the other.
//
// A relative path resolves against the SHELL'S cwd, the opposite of what a path means to the
// tool arm: `Write(file_path="notes/note.md")` addresses the brain because the Python side
// resolves note paths against the namespace root, while `echo hi > out.txt` in a bash tool
// writes into the run's scratch directory. With no cwd a relative path is unresolvable and
// is dropped rather than guessed at, and so is one on a line that moves anywhere but below the cwd; behind moves only below it, a relative path
// is resolved against every directory the line may be in.
func WriteTargets(cmd string, cwd string) []string {
	targets, _, _, _ := writeTargets(cmd, cwd)
	return targets
}

// WriteSpellings is every destination the line writes as it spells it, a relative one unresolved: WriteTargets drops a relative one on a
// line that moves somewhere it cannot place, yet `.git/config` names git's own file whatever folder it lands in.
func WriteSpellings(cmd string) []string {
	targets, _, _, _ := writeTargetsAs(cmd, "", true)
	return targets
}

func writeTargets(cmd string, cwd string) (targets []string, dropped bool, unsure string, placed []string) {
	return writeTargetsAs(cmd, cwd, false)
}

// writeTargetsAs is WriteTargets (WriteSpellings when spelled) plus whether any candidate was DROPPED for being relative
// with no working directory to resolve it against, or on a line that moves somewhere it cannot place. One walk rather than two, so the two
// answers cannot disagree.
// unsure says why a write the line makes cannot be placed at all (a writer fed by xargs, `tar -P`, a computed destination option), for Classify to hold.
// placed is where a program that writes where it runs, or a relative destination, was placed by the line's moves below the call's directory (placeMoves), for the runner to check.
func writeTargetsAs(cmd string, cwd string, spelled bool) (targets []string, dropped bool, unsure string, placed []string) {
	// bases are the directories a relative destination may land in: the call's cwd, and, on a line whose moves stay below it (placeMoves), every directory those
	// moves may reach, since a function, a loop or a background job runs out of the order it is written in. lost: the line moves somewhere this cannot place
	// (up, out, through a link out, a computed or CDPATH-steered cd, a wrapper's directory option), so a relative destination is unnamed, like one with no cwd.
	bases, lost := []string{cwd}, cwd == ""
	resolve := func(candidate string) []string {
		candidate = strings.Trim(candidate, `"'`)
		if candidate == "" {
			return nil
		}
		// Expand before the absolute-or-cwd decision: filepath.IsAbs is false for a leading ~ and
		// for $VAR, so `~/x` and `$HOME/x` would become `<cwd>/~/x`, which matches no brain root,
		// and a ~-spelled path to the policy file would slip the self-write rail.
		candidate = expandShellPath(candidate)
		if spelled {
			return []string{candidate}
		}
		if filepath.IsAbs(candidate) {
			return []string{filepath.Clean(candidate)}
		}
		if lost {
			// Reported rather than silently skipped: a target this cannot name is the
			// difference between "writes nothing" and "writes somewhere I cannot see".
			dropped = true
			return nil
		}
		if len(bases) > 1 {
			// The runner checks where the moves land on its own disk (Placed, the exec ticket's `contained`): the links followed to place them were this gateway's.
			placed = bases[1:]
		}
		out := make([]string, 0, len(bases))
		for _, base := range bases {
			out = append(out, filepath.Clean(filepath.Join(base, candidate)))
		}
		return out
	}

	// The truncation flag is not consulted: these callers need a PATH, and what lies past the
	// nesting bound has none to give. The irreversibility arm already pauses anything nested
	// past the bound, so the action stops either way, with its real text on the screen.
	var out []string
	segments, why := readSegments(cmd, 0)
	if why != "" {
		// A line that cannot be read writes where it says: every word of it is a candidate, as NamesPath reads one on the other side. The self-write rail compares these with the policy
		// files it guards, so an unreadable line that names one is refused instead of reaching a hold the user can approve.
		for _, word := range unreadableWords(cmd) {
			out = append(out, resolve(word)...)
		}
		return out, dropped, "", nil
	}
	moved := changesDirectory(segments)
	// here is what a program that writes where it runs (writesHere) is measured by: nothing while the line stays in the call's directory or moves only below it, and a destination that
	// cannot be placed when it moves anywhere else.
	below, onlyDown := placeMoves(segments, cwd)
	movedOut := moved && (rewritesDirectoryLookup(segments) || changesDirectory(slices.DeleteFunc(slices.Clone(segments), func(seg *segment) bool { return movesDown(seg, cwd) })) ||
		!onlyDown || movesAfterLink(segments, cwd))
	here := func() {
		if movedOut {
			dropped = true
		} else if moved {
			placed = below
		}
	}
	switch {
	case movedOut || moved && !path.IsAbs(cwd):
		lost = true
	case moved:
		bases = append([]string{path.Clean(cwd)}, below...)
	}
	for _, segment := range segments {
		for _, target := range segment.writeTargets() {
			out = append(out, resolve(target)...)
		}
		name, args, _ := commandOf(segment)
		// A wrapper's options hide a file writer as they hide a dangerous command: `nice -n 10 tee
		// note.md` and `timeout 5 tee note.md` would report no write target, because the command
		// word is `-n` or `5`. CommandOf hands back every remaining word; the writer is whichever
		// of them names one.
		if fedWriter(segment.words) {
			unsure = "a writer here is handed words from xargs or parallel input, so where it writes is not on the line"
		}
		if name == wrapperUnresolved {
			// Every word that names a writer is read as one, not only the first: the first may be the wrapper itself or one of its values (`strace cp a /etc/x`, `flock /var/lock/git cp a
			// /etc/x`, `doas -u git cp …`), and stopping there would hide the writer behind it. A word read as a writer that is not one adds a destination at most (a pause), never hides one.
			// Past maxWriterWords the walk stops and the line is unsure rather than read once per word (quadratic on a line of writer names).
			// Past the bound, master's pick is still read: the first file writer, edit in place or dd, so a wrapper repeated (`strace` x9 `cp a NOTE`) cannot turn a brain note's refusal
			// into an ask by spending the bound on its own name.
			seen := 0
			for i, word := range args {
				base := strings.ToLower(commandWord(removeQuotes(word)))
				if base == "" || !isWriter(base, args[i+1:]) {
					continue
				}
				if seen++; seen > maxWriterWords {
					unsure = "too many words behind a wrapper name a writer to read each one"
					if !fileWriters[base] && !writesInPlace(base, args[i+1:]) && base != "dd" {
						continue
					}
					out = append(out, segmentWrites(base, args[i+1:], resolve, here, &unsure)...)
					break
				}
				out = append(out, segmentWrites(base, withEnvOptions(base, segment.words, args[i+1:], &unsure), resolve, here, &unsure)...)
			}
			continue
		}
		// `dd of=PATH`, a file writer's operands and destination options, and what a program writes through its own options (writeoperands.go) are read by one function, which find's
		// `-exec` reads its command with as well.
		name = strings.ToLower(name)
		if name == "" {
			continue
		}
		out = append(out, segmentWrites(name, withEnvOptions(name, segment.words, args, &unsure), resolve, here, &unsure)...)
	}
	if setsWriteEnvElsewhere(segments) {
		unsure = "a variable git or mktemp reads its destination from is set apart from the command, so where it writes is not on the line"
	}
	// Each writer behind a wrapper reads the words after it, so the same destination comes back once per writer: it is measured once (the policy resolves each on disk), and a line
	// naming more distinct destinations than maxWriteTargets is unsure rather than measured path by path.
	out = uniquePaths(out)
	if len(out) > maxWriteTargets {
		return out[:maxWriteTargets], dropped, "this line names more destinations than this reader measures one by one", placed
	}
	return out, dropped, unsure, placed
}

// maxWriteTargets bounds the distinct destinations one line is measured by.
const maxWriteTargets = 8192

// uniquePaths is paths with each kept once, in the order first named.
func uniquePaths(paths []string) []string {
	seen := make(map[string]bool, len(paths))
	out := paths[:0]
	for _, p := range paths {
		if !seen[p] {
			seen[p] = true
			out = append(out, p)
		}
	}
	return out
}

// maxWriterWords bounds how many words behind an unresolved wrapper are each read as a writer. An ordinary line has one or two (`strace cp …`, `flock git cp …`).
const maxWriterWords = 8

// segmentWrites resolves what one command writes (commandWrites), noting in unsure why a write cannot be placed. A file writer's computed destination is Classify's to hold (as before); a
// destination another program computes (`git clone "$url" "$dir"`, `tar -C "$d"`, `strace -o "$log"`) is not measured, the shape of too many ordinary lines to ask for (the residual
// writeoperands.go names).
func segmentWrites(name string, args []string, resolve func(string) []string, here func(), unsure *string) []string {
	dests, why := commandWrites(name, args)
	if why != "" {
		*unsure = why
	}
	var out []string
	writer := fileWriters[name] || writesInPlace(name, args) || name == "dd"
	for _, dest := range dests {
		if dest == writesHere {
			here()
			continue
		}
		if !writer && (isComputedTarget(dest) || isDiscardSink(dest)) {
			continue
		}
		out = append(out, resolve(dest)...)
	}
	return out
}

// destinationOptions are the options a file writer takes a destination in, by the writer's name: `short` letters whose value (glued, `-d/etc`, or the next word) is a path it writes, `valued` the
// other letters that take a value and so end a cluster, `long` the names (any unique abbreviation) whose value is one. patch works in `-d`/`--directory`, writes `-o`/`--output`, its rejects to
// `-r`/`--reject-file` and its backups behind `-B`/`--prefix` and `-Y`/`--basename-prefix`. A writer not named here keeps the generic reading of writerOperands.
var destinationOptions = map[string]struct {
	short, valued string
	long          []string
}{
	"patch": {short: "dorBY", valued: "DFipVgz", long: []string{"--directory", "--output", "--reject-file", "--prefix", "--basename-prefix"}},
}

// writerOperands are the words of a file writer's arguments that name a destination: every word that is not an option, and the destination an option carries in its own word. For a writer in
// destinationOptions that is each of its destination options, the cluster read as getopt reads it (`-Nd/etc`: `N`, then `d` taking the rest). For any other writer it is
// `--target-directory=D` (GNU takes `--t=D` for it too) and a glued `-tD` (`-at/etc` as well). A rail that skipped every option would measure `cp --target-directory=/etc a` by `a`. An option is
// read after its quotes come off, as the shell reads it (`cp "--target-directory=/etc" a`), and `-i` or `--in-place=.bak` is skipped rather than resolved, or `sed -i` would look like a path
// called "-i". A value in the next word is an ordinary operand already.
func writerOperands(name string, args []string) []string {
	dest, known := destinationOptions[strings.ToLower(name)]
	var out []string
	for _, arg := range args {
		word := removeQuotes(arg)
		if !strings.HasPrefix(word, "-") {
			out = append(out, arg)
			continue
		}
		// An option the line builds (`--dir$E=/etc`, `--target-directory$E=/etc`, `-$X`) may be any of them, so it is a destination nobody can name, which isComputedTarget holds.
		if strings.ContainsAny(arg, "$`") {
			out = append(out, arg)
			continue
		}
		if strings.HasPrefix(word, "--") {
			long, value, ok := strings.Cut(word, "=")
			if !ok || len(long) <= 2 {
				continue
			}
			if !known && strings.HasPrefix("--target-directory", long) {
				out = append(out, value)
			}
			for _, full := range dest.long {
				if strings.HasPrefix(full, long) {
					out = append(out, value)
					break
				}
			}
			continue
		}
		if !known {
			if _, dir, ok := strings.Cut(word, "t"); ok && dir != "" {
				out = append(out, dir)
			}
			continue
		}
		for k := 1; k < len(word); k++ {
			if strings.IndexByte(dest.short, word[k]) >= 0 {
				if k+1 < len(word) {
					out = append(out, word[k+1:])
				}
				break
			}
			if strings.IndexByte(dest.valued, word[k]) >= 0 {
				break
			}
		}
	}
	return out
}

// movesDown reports whether a segment changes directory only below the one it starts in: `cd`, `pushd` or `chdir` to a literal relative path that does not climb (`cd sub`), or `popd`, which
// returns to a directory a `pushd` of the line left. A program that writes where it runs stays under the call's directory behind such a move. A literal absolute path that is the call's
// own directory `cwd`, or below it, is the same move written out (`cd /workspace && tar xzf sources/x.tar.gz`); with no cwd there is nothing to place it against.
func movesDown(seg *segment, cwd string) bool {
	if len(seg.words) == 0 {
		return false
	}
	switch strings.ToLower(removeQuotes(seg.words[0])) {
	case "popd":
		return len(seg.words) == 1
	case "cd", "pushd", "chdir":
	default:
		return false
	}
	if len(seg.words) != 2 {
		return false
	}
	dir, computed := literalHead(seg.words[1])
	if computed || dir == "" || strings.HasPrefix(dir, "-") || strings.HasPrefix(dir, "~") || slices.Contains(strings.Split(dir, "/"), "..") {
		return false
	}
	if strings.HasPrefix(dir, "/") {
		home := path.Clean(cwd)
		return strings.HasPrefix(cwd, "/") && (path.Clean(dir) == home || strings.HasPrefix(path.Clean(dir), strings.TrimSuffix(home, "/")+"/"))
	}
	return true
}

// movesOnlyDown reports whether every directory the line's moves below (movesDown) can reach is still below the call's directory once links
// are followed (RealPath): `cd link` and `cd /workspace/link` with the link pointing at /etc are spelled below it and land in /etc. Where
// a move lands depends on the ones before it, unless a subshell dropped them, so each is placed against every directory the line may be in
// by then; past a bound, it is not placed.
func movesOnlyDown(segments []*segment, cwd string) bool {
	_, ok := placeMoves(segments, cwd)
	return ok
}

// placeMoves is movesOnlyDown's walk, with the directories it placed below the call's directory, as spelled (cleaned, the call's own left
// out). The links it follows are the gateway's own disk's, which is not the runner's: the runner checks these places again on its own
// (Classification.Placed, the exec ticket's `contained`).
func placeMoves(segments []*segment, cwd string) ([]string, bool) {
	if !path.IsAbs(cwd) {
		return nil, true
	}
	root := strings.TrimSuffix(RealPath(path.Clean(cwd)), "/")
	here := []string{path.Clean(cwd)}
	for _, seg := range segments {
		if !movesDown(seg, cwd) || len(seg.words) != 2 {
			continue
		}
		dir, _ := literalHead(seg.words[1])
		next := slices.Clone(here)
		for _, from := range here {
			to := dir
			if !path.IsAbs(to) {
				to = path.Join(from, to)
			}
			if real := RealPath(path.Clean(to)); real != root && !strings.HasPrefix(real, root+"/") {
				return nil, false
			}
			if !slices.Contains(next, path.Clean(to)) {
				next = append(next, path.Clean(to))
			}
		}
		if len(next) > 64 {
			return nil, false
		}
		here = next
	}
	return here[1:], true
}

// movesAfterLink reports whether a `cd`, `pushd` or `chdir` of the line may run after a command that can make a link from data (bringsLink):
// `tar -xf a.tar && cd evil && echo k >> authorized_keys` with `evil -> ~/.ssh` in the archive. Both the sentinel and the runner place the move
// before the line runs, when the link is not there yet, so such a move is not placed (a destination behind it asks), as DestroysOnlyUnder
// waives no destroy through a slash on such a line. A move written before every such command (`cd sub && tar -xf a.tar`) and a `popd`, which
// returns to a directory already placed, are placed; on a line with a function, a loop, a `&` job, a coproc, a pipeline or a process
// substitution the written order says nothing.
func movesAfterLink(segments []*segment, cwd string) bool {
	brought, moves := false, false
	for _, seg := range segments {
		if movesDown(seg, cwd) {
			if strings.ToLower(removeQuotes(seg.words[0])) == "popd" {
				continue
			}
			if brought {
				return true
			}
			moves = true
			continue
		}
		if bringsLink(seg) {
			if seg.unordered && moves {
				return true
			}
			brought = true
		}
	}
	return false
}

// rewritesDirectoryLookup reports whether the line names CDPATH or DIRSTACK anywhere, as written or once its quoting is off: `CDPATH=/; cd etc` looks the relative name up in `/`, and
// `pushd sub; DIRSTACK[1]=/etc; popd` (or `pushd +1`) moves to whatever the line put on the stack, so a `cd sub` or a `popd` is no longer a move below the call's directory (movesDown).
// Any mention counts, an assignment, an export, a `declare`, `read`, `printf -v` or `${CDPATH:=/}` alike: the cost is a destination that asks.
func rewritesDirectoryLookup(segments []*segment) bool {
	return mentionsAny(segments, "CDPATH", "DIRSTACK")
}

// mentionsAny reports whether a word of the line holds one of the names, as written or once its quoting is off.
func mentionsAny(segments []*segment, names ...string) bool {
	for _, seg := range segments {
		for _, word := range seg.words {
			for _, text := range []string{word, removeQuotes(word)} {
				for _, name := range names {
					if strings.Contains(text, name) {
						return true
					}
				}
			}
		}
	}
	return false
}

// DirectoriesEntered are the directories the line's `cd`, `pushd` and `chdir` name, resolved absolute against cwd (a relative one with no cwd is left out): where a relative destination
// written after one lands, which writeTargets cannot place and leaves out. The brain rail asks of them whether an unplaced write may land in a brain note (`cd BRAIN && … cp a note.md`).
// A line that cannot be read enters nothing here; its words are read one by one instead (WriteTargets).
func DirectoriesEntered(cmd, cwd string) []string {
	segments, why := readSegments(cmd, 0)
	if why != "" {
		return nil
	}
	var out []string
	for _, seg := range segments {
		if len(seg.words) < 2 {
			continue
		}
		switch strings.ToLower(removeQuotes(seg.words[0])) {
		case "cd", "pushd", "chdir":
		default:
			continue
		}
		for _, word := range seg.words[1:] {
			dir := expandShellPath(removeQuotes(word))
			if dir == "" || strings.HasPrefix(dir, "-") || strings.HasPrefix(dir, "+") {
				continue
			}
			if !filepath.IsAbs(dir) {
				if cwd == "" {
					break
				}
				dir = filepath.Join(cwd, dir)
			}
			out = append(out, filepath.Clean(dir))
			break
		}
	}
	return out
}
