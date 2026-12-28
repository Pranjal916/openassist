// Package shell decides what a shell command would do by reading the commands in it, not
// the characters of the line.
//
// It is the piece of this program most worth reading adversarially. Where it runs out of
// certainty it says so and the caller holds; where it fails to notice it has run out, the
// line reaches `allowed` with no pause and nothing shown to anybody.
//
// Functions over strings and, in exactly one place (expandShellPath), the environment a
// CHILD will be given: predicting a redirection's target needs the shell's own ~ and $VAR
// expansion, against the environment the command will actually run in. No filesystem, no
// policy types, no network.
//
// # How it reads a line
//
// The line is read by a shell parser, `mvdan.cc/sh/v3/syntax` (parse.go), not by this package: quotes, continuations, comments, redirections, substitutions and
// here-documents are decided as bash decides them. `readSegments` walks the tree and yields every simple command the line runs, nested ones included (a pipeline, a
// loop body, a `$( )`, a `-c` string, `eval`), each as its words and its redirections, recursively to a bounded depth. Every arm of this package loops over that one
// function, so none can learn something another does not. A line the parser cannot read, or one past a bound, is not read at all: the caller pauses it.
//
// Within a segment it finds the command WORD (path stripped, wrappers peeled) and compares it against the configured patterns, plus a subcommand where a
// pattern names two words (`git push`). A redirection that writes to a file, an interpreter invoked with inline source and a program word that is itself a
// path are recognised structurally, not by name.
//
// # Where it stops rather than guesses
//
// Each of these is arbitrary consequence the line does not spell out, so each pauses and a
// person reads what the parser could not. Reading the program instead would be writing a
// second, worse gateway, and a file can change between the read and the run.
//
//	an interpreter given inline source      `python3 -c`, `perl -e`, `deno eval`
//	a shell given a program not in the line  a file, stdin, a herestring, `.`/`source`
//	an interpreter given a program not in the line  a script file, stdin, a module runner
//	a program named by a path                `./x`, `x/y`, `~/x`, a path outside $PATH's own dirs
//	an environment change that picks the code a bare name runs   see envchange.go
//	a computed command word                  `$X`, `r""m`, `${p}/rm`, `/bin/r[m]`, `chroot / $SHELL -c '…'`
//	a git configuration that runs a command   `git -c alias.x='!…' x`, `-c core.sshCommand=…`, `git config alias.x …`, `GIT_PAGER=…`; see gitconfig.go
//	a quoted subscript with a `$(`           `declare 'a[$(…)]=1'`, `x='a[$(…)]'; echo $((x))`, `${x@P}`; written whole in one word (assembled ones are open, below)
//	a computed write target                  `$(…)`, an unset variable, `~otheruser`
//	nesting past the depth bound             the line put its own contents out of reach
//	a line the parser cannot read            a syntax error, a comment that touches a word, a carriage return, a line past a size bound
//	a relative target with no working dir     the file it lands on cannot be named
//
// # What it does not close
//
// It is a denylist, and a denylist can only name what somebody thought of. An awk program is read with the strict
// reader's awkReads (awkruns.go), so `awk 'BEGIN{system("…")}'` pauses and `{print $1}` does not. Nor is a command line a builtin keeps to run LATER
// (`trap 'rm …' EXIT`, `bind -x`): only `eval`, a nested shell and a `mapfile` callback hand their line to this package.
//
// Open as well, each allowed today and pinned so this list stays true (opengaps_test.go): a program told to run a command by an option or an escape (`tar --to-command=…`, `tar -I …`,
// `tar --checkpoint-action=exec=…`, `less '+!…'`, `man -P …`, `vim -c '!…'`, `sed 's/x/y/e'`, `zip -TT …`, `PS4='$(…)' bash -x`); a command name that is only computed (`xargs -n1 "$prog"`,
// `chroot / "$prog" x`) behind a wrapper whose options this package does not read, where which word is the command is not known (`chroot` and `fakeroot` are placed by grammar for a computed
// shell's flag and line only, commandStarts; `strace -f $SHELL -c reboot` and `flock lk $SHELL -c reboot` are not); a `$(` that the line assembles (`x='a['; x+='$(…)]'`, `x=$(printf …)`, `x=$(cat f)`, `read x < f`) and then evaluates as arithmetic or as a name, which no
// single word holds (pausing every arithmetic over a name the line builds would pause `n=$(wc -l <f); echo $((n+1))`, as common a line as there is); a computed word where a git subcommand's option stands that
// the line does not assign (`git clone "$c" core.hooksPath=./h src d` with `c` from the environment: a name the line builds is held, gitdata.go), which has the shape of `git clone "$url" "$dir"`; and a command
// that a git repository the room itself wrote names (`.git/config`, `GIT_DIR`, a `core.hooksPath` directory, a `.gitattributes` filter), which only a read of those files could see.
//
// It is also NOT what keeps a shell off the network. On a bare host there is no OS sandbox
// at all: the rule `shell-network-has-a-tool` denies six named tools (curl, wget, nc,
// telnet, ftp, ssh) by name, and a command that reaches the network some other way is not
// caught. In the container lane the cell's network has no default route and does not
// resolve a name off this machine either, measured each run by the journey. This parser is
// an attention rail and a destination classifier; reading it as an egress boundary reads it
// as something stronger than it is.
package shell

import (
	"path/filepath"
	"slices"
	"strings"
)

// ToolNames is every spelling of "a shell" this gateway knows. One list, read by `IsTool`
// at request time and by the policy loader at load time, so the two cannot disagree.
var ToolNames = []string{"Bash", "bash", "sh", "shell", "run_command", "execute_command"}

// IsTool reports whether a tool name denotes a shell. Any adapter's shell tool must hit the
// irreversible-command patterns, whatever it happens to call itself.
func IsTool(tool string) bool {
	lowered := strings.ToLower(tool)
	for _, name := range ToolNames {
		if lowered == strings.ToLower(name) {
			return true
		}
	}
	return false
}

// ---------------------------------------------------------------- what a command line does

// Classification is what this parser could work out about a command line and, as
// important, what it could not.
//
// `WriteTargets` returns paths, and returning none can mean two things: the command writes
// nothing, or it writes somewhere this parser cannot name. A relative redirect with no known
// working directory is the second, and reporting it as the first would let `echo poison >
// note.md` with no cwd reach `allowed`, disabling the brain-write and policy-file rails
// together. A parser over shell syntax cannot be complete; it can tell an answer from the
// absence of one, so the engine holds what it could not read instead of allowing it.
type Classification struct {
	// Writes are the files this line would write to, absolute and resolved.
	Writes []string
	// Uncertain is set when the parser knows it did not see everything. Why says what it
	// could not resolve, in terms a person being asked can act on.
	Uncertain bool
	Why       string
	// Placed are the directories below the call's own that a program writing where it runs (`cd sub && tar -xf a.tar`), or a relative
	// destination (`cd sub && mkdir -p notes`), was placed in by the line's moves, spelled as the line spells them. The links followed to place them were this gateway's disk's: the runner checks
	// them again on its own, where they are (the exec ticket's `contained`).
	Placed []string
}

// Classify reports what a command line writes, and whether it could be read at all.
//
// It is uncertain when:
//
//	the line cannot be read                       a syntax error (an unterminated quote), a comment the parser and a shell may end differently, a carriage return, a line
//	                                              past a size bound
//	a relative target with no working directory   the target cannot be named
//	a computed target (`$VAR`, `$(…)`, `~other`)  the shell resolves it and we cannot
//	nesting past the bound                        the line puts its own contents out of reach
//	a program that is not in the line             `bash deploy.sh`, a herestring, stdin
//	a wrapper hiding such a program               `nice -n 10 python3 -c …`, `chroot / bash x.sh`
//	an env -S string                              `env -S 'rm -rf x'` in any spelling, behind any command, a computed env behind a command that runs operands
//	a computed shell behind such a command        `chroot / $SHELL -c …`, `doas -u me $SHELL -c …`, `chroot / $SHELL $FLAG …`
//	a git word the line builds that the strict reader pauses on   `c=-c; git clone "$c$d" …`, `a=(-c …); git clone "${a[@]}" …` (strict_backstop.go)
func Classify(cmd string, cwd string) Classification {
	out := Classification{}

	// A line the parser cannot read, or one past a bound, is not a command this can say anything of, so every answer below would be about something else.
	segments, why := readSegments(cmd, 0)
	if why != "" {
		out.Uncertain = true
		out.Why = why
		return out
	}
	sets := lineSetsOf(segments)

	built := builtNames(segments)
	// A reason the line cannot be fully read stops the walk, but not the reading of the destinations it names: uncertainty does not erase what was seen (below).
read:
	for _, segment := range segments {
		name, args, _ := commandOf(segment)
		if holdsSplitString(append([]string{name}, args...)) {
			out.Uncertain = true
			out.Why = "an env -S string hides a command line that env splits itself, so what it runs cannot be read from here"
			break read
		}
		if holdsGitConfig(name, args) {
			out.Uncertain = true
			out.Why = "a git configuration key can run a command (an alias with a !, a pager, an editor, an ssh or credential helper), and this one is not one known to be inert, so what git runs cannot be read from here"
			break read
		}
		if gitWordIsBuilt(name, args, built) {
			out.Uncertain = true
			out.Why = "a word of this git command is a variable the line builds, which may be an option that runs a program, so what git runs cannot be read from here"
			break read
		}

		// A destination the shell expands and this parser cannot: an unset variable, a
		// command substitution, another user's home. The real shell lands somewhere; which
		// somewhere is not knowable from the text.
		for _, target := range segment.writeTargets() {
			if isComputedTarget(target) {
				out.Uncertain = true
				out.Why = "the redirect target " + target + " is computed when the command " +
					"runs, so this gateway cannot say which file it lands on"
				break read
			}
		}
		// The write arm's half of the wrapper fix, so the two rails answer alike: a wrapper hiding
		// an interpreter hides what it writes as it hides what it runs. No pattern list: this arm
		// wants only the SHAPES (inline source, a sourcing builtin, an edit in place, a search that
		// deletes), whose write target is not on the line. Which commands to stop for a human is
		// the rule's question.
		if name == wrapperUnresolved && (hidesAnIrreversibleShape(args, bashPatterns{}, true) || computedShellAmong(args)) {
			out.Uncertain = true
			out.Why = "a wrapper's own options hide the command behind it, and one of the " +
				"words it hides runs code that is not in this line"
			break read
		}
		if _, unread, _ := parallelLines(args); name == wrapperUnresolved && unread {
			out.Uncertain = true
			out.Why = "parallel is given no command, so it runs the lines its input or a list file holds, which are not on this line"
			break read
		}
		if fedFind(segment.words) {
			out.Uncertain = true
			out.Why = "find is run by xargs or parallel, which add words from their input or list to find's own, so what find does is not on this line"
			break read
		}
		if callsALineFunction(segment) {
			out.Uncertain = true
			out.Why = "this line defines a function by the name of a command it runs, so that command may run the function instead, which this reader does not follow"
			break read
		}
		if loadsABuiltin(name, args, segment.words) {
			out.Uncertain = true
			out.Why = "enable -f, builtin -f or zmodload loads compiled code into the shell, so the code it runs is not on this line"
			break read
		}
		if strings.ToLower(name) == "find" && findArgsComputed(args, sets) {
			out.Uncertain = true
			out.Why = "find is given words the shell computes or expands (a variable, a command substitution, \"$@\", a glob), so its primaries are not all on this line"
			break read
		}
		if !findOnlyReads(segment.words) && hidesAnUnreadShell(args) {
			out.Uncertain = true
			out.Why = "a shell among this command's words is given options this gateway does not read, so which line it runs cannot be read from here"
			break read
		}
		if name != wrapperUnresolved && runsOperandComputedShell(name, args) {
			out.Uncertain = true
			out.Why = "this hands a word the shell computes on as the command it runs (a shell given a command line that is not in this line)"
			break read
		}
		// A command word the shell computes (`$SHELL`, `$X`, `r""m`) is a program that cannot be named from the line, as IsIrreversible's computed-name rule has it: a wrapper that
		// peels to one (`env -i $SHELL -c …`) must not read as clear because the wrapper was understood.
		if name != "" && name != wrapperUnresolved && computedName(name) {
			out.Uncertain = true
			out.Why = "the command word is computed when the command runs, so which program it " +
				"runs cannot be read from this line"
			break read
		}
		lowered := strings.ToLower(name)
		if fileWriters[lowered] || writesInPlace(lowered, args) {
			for _, arg := range writerOperands(lowered, args) {
				if isComputedTarget(arg) {
					out.Uncertain = true
					out.Why = "the destination " + arg + " is computed when the command " +
						"runs, so this gateway cannot say which file it lands on"
					break read
				}
			}
		}

		// A shell handed a program that is not in the line (from a file, stdin or a herestring)
		// writes whatever that program writes. The same describesItself exception as the attention
		// rail's has to apply here: otherwise `bash --version` would stop pausing in IsIrreversible
		// while this arm still reported an unreadable write, and `effect-not-understood` would ask
		// the same person the same question under a different rule id. Two rails reading one
		// command line must change together.
		if shell, rest, isShell := shellOf(lowered, args); isShell && !describesItself(rest) {
			if _, readable := shellLine(shell, rest); !readable {
				out.Uncertain = true
				out.Why = "this runs a shell whose program is not in the command line, so " +
					"what it writes cannot be read from here"
				break read
			}
		}
		if sourcingBuiltins[lowered] {
			out.Uncertain = true
			out.Why = "this sources a file, so what it runs is not in the command line"
			break read
		}
		if takesInlineSource(lowered, args) {
			out.Uncertain = true
			out.Why = "this runs an interpreter on inline source, which can write anything"
			break read
		}
	}

	// A relative target with no working directory is reported, not dropped silently: without
	// the flag a command that plainly writes a file would report writing nothing. Uncertainty
	// does not erase what was seen: a line may write one file this parser can name and one it
	// cannot, so both are reported, the rules judge the paths, and the Unknown holds the rest.
	writes, dropped, unsure, placed := writeTargets(cmd, cwd)
	out.Writes, out.Placed = writes, placed
	if out.Uncertain {
		// The first reason found is the one the person is told; the destinations the line names are still judged (`strace sem cp a DATA/x${x}` names the data folder, as
		// `strace cp a DATA/x${x}` does).
		return out
	}
	if unsure != "" {
		out.Uncertain = true
		out.Why = unsure
	} else if dropped {
		out.Uncertain = true
		out.Why = "this writes to a relative path and either the call names no working directory or the line " +
			"moves somewhere other than below it first, so which file it lands on cannot be worked out"
	}
	// What this reader passes and the strict reader cannot read, for the one pause the backstop names (strict_backstop.go): the git words whose option the line builds.
	if !out.Uncertain {
		if why, held := StrictBackstop(cmd); held {
			out.Uncertain = true
			out.Why = why
		}
	}
	return out
}

// NamesPath reports the first path this command line NAMES that lands inside one of the
// guarded roots, resolved the way the shell will resolve it.
//
// The question is deliberately narrow. What a command reads is not answerable in general,
// and treating every path-shaped argument as a containment question would refuse `cat
// /usr/share/dict/words` and most of what a shell is for. So it asks only whether a command
// names something from a short list the caller already considers off limits, a question
// about strings that has an answer.
//
// It walks the WORDS of every segment, not the arguments of every resolved command, so a
// wrapper, an absolute path and a second command all reduce to the same words. Segments
// rather than commands because `CommandOf` drops a leading `FOO=bar` as an assignment, and
// the value is where the name hides in `P=/…/token; cat $P`. What lies past the nesting
// bound is cut off and reports nothing; the uncertainty rule answers for it instead.
//
// A glob is a name with a hole in it: the shell expands `gateway_toke?` to the token before
// the command runs, so equality against the literal path says no while the file is read
// anyway. Every word is therefore also matched AS A PATTERN against each guarded path. A
// guarded path's ANCESTOR is not treated as naming it (`ls ~` would refuse, and a rail
// that refuses ordinary work gets switched off); a recursive read of a parent directory is
// left to the profile, which denies the whole data root.
func NamesPath(cmd string, cwd string, guarded []string) (string, bool) {
	if len(guarded) == 0 {
		return "", false
	}
	roots := make([]string, 0, len(guarded))
	for _, root := range guarded {
		if root = strings.TrimSpace(root); root != "" {
			roots = append(roots, filepath.Clean(root))
		}
	}
	if len(roots) == 0 {
		return "", false
	}

	segments, why := readSegments(cmd, 0)
	if why != "" {
		// A line that cannot be read is read as written: every word of it, which names no more than the parser would.
		segments = []*segment{{words: strings.Fields(cmd)}}
	}
	for _, segment := range segments {
		words := slices.Clone(segment.words)
		for _, r := range segment.redirs {
			words = append(words, r.target)
		}
		for _, word := range words {
			if named, ok := wordNamesRoot(word, cwd, roots); ok {
				return named, true
			}
			// `FOO=bar` puts the path in the value, and the same word carries both.
			if eq := strings.Index(word, "="); eq > 0 && !strings.ContainsAny(word[:eq], "/ ") {
				if named, ok := wordNamesRoot(word[eq+1:], cwd, roots); ok {
					return named, true
				}
			}
		}
	}
	return "", false
}

// wordNamesRoot reports the guarded path this one word lands on, either by resolving to it
// or by being a pattern the shell would expand onto it. The pattern arm answers with the
// ROOT rather than the word, because the caller renders what it gets: "names
// /…/gateway_token" is a sentence somebody can act on, where "names /…/gateway_toke?" reads
// as a file that does not exist.
func wordNamesRoot(word string, cwd string, roots []string) (string, bool) {
	candidate := strings.Trim(word, `"'`)
	if candidate == "" || strings.HasPrefix(candidate, "-") {
		return "", false
	}
	candidate = expandShellPath(candidate)
	if !filepath.IsAbs(candidate) {
		if cwd == "" {
			return "", false
		}
		candidate = filepath.Join(cwd, candidate)
	}
	candidate = filepath.Clean(candidate)
	for _, root := range roots {
		if candidate == root ||
			strings.HasPrefix(candidate, root+string(filepath.Separator)) {
			return candidate, true
		}
		// filepath.Match refuses a malformed pattern rather than guessing; a word that is
		// not a pattern simply does not match, so the error needs no separate arm.
		if matched, err := filepath.Match(bashGlob(candidate), root); err == nil && matched {
			return root, true
		}
	}
	return "", false
}
