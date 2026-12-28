package shell

import (
	"slices"
	"strings"
)

// dangerousEnvVars are environment names whose VALUE changes which code an ordinary program
// runs, not merely how it behaves: a dynamic loader's own hook, an interpreter's preload
// path, or a command substituted in place of another. Each is keyed to its reason.
var dangerousEnvVars = map[string]string{
	"PATH": "resolves every bare command name; prepending a directory makes an ordinary " +
		"name run the room's own file instead of the one on the system",
	"LD_PRELOAD": "a shared object the dynamic linker loads into every ELF binary, before " +
		"that binary's own code runs",
	"LD_LIBRARY_PATH": "a search path the dynamic linker consults before the system's own " +
		"library directories",
	"LD_AUDIT": "a shared object the dynamic linker calls back into at every symbol bind",
	"DYLD_INSERT_LIBRARIES": "macOS's LD_PRELOAD: a library injected into every process " +
		"image loaded next",
	"DYLD_LIBRARY_PATH": "macOS's LD_LIBRARY_PATH",
	"BASH_ENV":          "a file bash sources before running a non-interactive script, unconditionally",
	"ENV":               "the POSIX-sh equivalent of BASH_ENV",
	"PYTHONPATH":        "a module search path consulted before python's own standard library",
	"PYTHONSTARTUP":     "a file python sources at the start of every interactive session",
	"NODE_OPTIONS":      "flags node applies to every invocation, including --require to preload a module",
	"NODE_PATH":         "node's own module search path",
	"PERL5LIB":          "perl's module search path",
	"PERL5OPT":          "flags perl applies to every invocation, including -M to preload a module",
	"RUBYOPT":           "flags ruby applies to every invocation, including -r to preload a library",
	"RUBYLIB":           "ruby's load path",
	"GIT_EXEC_PATH":     "where git looks for its own subcommands, ahead of $PATH",
	"GIT_SSH_COMMAND":   "the command git substitutes for ssh on every remote reached over ssh",
	"PROMPT_COMMAND":    "a command bash runs before every interactive prompt",
}

// dangerousEnvPrefixes is the one family named by a PREFIX: `GIT_CONFIG_COUNT`,
// `GIT_CONFIG_KEY_0`, `GIT_CONFIG_VALUE_0`, … (git 2.31+) inject arbitrary git config
// (`core.sshCommand`, `alias.*`) with no file for this gateway to read.
var dangerousEnvPrefixes = map[string]string{
	"GIT_CONFIG_": "injects arbitrary git config with no file to read",
	"BASH_FUNC_":  "an exported function bash imports from its environment and runs in place of the command of its name (`BASH_FUNC_ls%%=() { …; }`)",
}

// commandEnvVars are the names whose VALUE is a command line that a program runs for the owner of the environment: the pager, editor, diff, askpass, ssh and proxy programs git
// starts, and `PAGER`, `EDITOR` and `VISUAL`, which git and others fall back on. `GIT_PAGER='sh -c …' git log` runs the line. Unlike the names above, an assignment is judged by its value: a program
// that does nothing (`GIT_PAGER=cat`, `GIT_EDITOR=true`, `GIT_EDITOR=:`) is the way a script keeps git from waiting on a terminal, and is not held.
var commandEnvVars = map[string]string{
	"GIT_PAGER":           "the command git pipes its output through",
	"PAGER":               "the pager git and man fall back on",
	"GIT_EXTERNAL_DIFF":   "the program `git diff` runs in place of its own diff",
	"GIT_EDITOR":          "the editor git opens for a message",
	"EDITOR":              "the editor git (and crontab, visudo, …) falls back on",
	"VISUAL":              "the editor git and others try before EDITOR",
	"GIT_SEQUENCE_EDITOR": "the editor git opens for a rebase todo list",
	"GIT_ASKPASS":         "the program git runs to ask for a credential",
	"SSH_ASKPASS":         "the program ssh runs to ask for a credential",
	"GIT_SSH":             "the program git substitutes for ssh",
	"GIT_PROXY_COMMAND":   "the command git connects through",
	"LESSOPEN":            "a command `less` runs on every file it opens, with or without a terminal",
	"LESSCLOSE":           "a command `less` runs when it closes a file it opened through LESSOPEN",
}

// directoryEnvVars are the names whose VALUE is a directory a program loads commands from, so any directory is held and only an empty value (the setting that turns it off) is not:
// `GIT_TEMPLATE_DIR=./t git clone …` copies ./t/hooks into the new repository, and its post-checkout runs during the clone. They are not in dangerousEnvVars, whose names the
// runner locks read-only in its own shell (tests/runner/test_protocol.py).
var directoryEnvVars = map[string]string{
	"GIT_TEMPLATE_DIR": "the directory `git init` and `git clone` copy their hooks from",
}

// compressorOptionVars are the names a compressor reads options from, ahead of its own words: gzip's `GZIP` (Apple's gzip honours it; a GNU gzip takes some options from it) and
// `GZIP_OPT`, xz's `XZ_OPT` and `XZ_DEFAULTS`, bzip2's `BZIP2` and `BZIP`, zstd's `ZSTD_CLEVEL`. `GZIP=-S gzip -dc a-c` is not the read `gzip -dc` names: `-S` takes a suffix and
// the line decompresses in place.
var compressorOptionVars = []string{"GZIP", "XZ_OPT", "XZ_DEFAULTS", "BZIP", "ZSTD_CLEVEL"} // GZIP covers GZIP_OPT, BZIP covers BZIP2

// setsCompressorOptions reports whether the line names a compressorOptionVars name anywhere (inline before the command, after `env` or `sudo`, an `export`, a `declare`, a `read`), so
// a read of the line's compressors cannot be told from what the environment adds and none holds: the line asks as any other gzip, xz or bzip2 does. A value the runner's own
// environment carries cannot be seen from the line.
func setsCompressorOptions(segments []*segment) bool {
	return mentionsAny(segments, compressorOptionVars...)
}

// programOptionVars are the names an archiver reads options from besides its own words, by the program that reads them: GNU tar's `TAR_OPTIONS` (`--remove-files`, `-C /etc`) and
// libarchive's reader and writer options, Info-ZIP zip's `ZIPOPT` and `ZIP` (`-m` deletes what it adds) and unzip's `UNZIP` and `UNZIPOPT` (`-o` overwrites). The command's words do not
// show what it was told.
var programOptionVars = map[string][]string{
	"tar": {"TAR_OPTIONS", "TAR_READER_OPTIONS", "TAR_WRITER_OPTIONS"}, "gtar": {"TAR_OPTIONS"}, "bsdtar": {"TAR_READER_OPTIONS", "TAR_WRITER_OPTIONS"},
	"zip": {"ZIPOPT", "ZIP"}, "unzip": {"UNZIP", "UNZIPOPT"}, "funzip": {"UNZIP", "UNZIPOPT"}, "zipinfo": {"ZIPINFO", "ZIPINFOOPT", "UNZIP"},
}

// setsProgramOptions reports whether the line names a programOptionVars name anywhere (as setsCompressorOptions reads one) and a word of it names the program that reads it, wherever
// it stands (`TAR_OPTIONS=--remove-files tar -cf a.tar d`, `export ZIPOPT=-m; xargs zip a.zip`): what the program does is not on the line, so the line asks.
func setsProgramOptions(segments []*segment) bool {
	for program, names := range programOptionVars {
		if !mentionsAny(segments, names...) {
			continue
		}
		for _, seg := range segments {
			for _, word := range seg.words {
				if strings.ToLower(commandWord(removeQuotes(word))) == program {
					return true
				}
			}
		}
	}
	return false
}

// inertPrograms are the values of a commandEnvVars name that run nothing, as the whole value: a program that ignores its input, and the standard pagers and editors by bare name, which run
// only what somebody types at them.
var inertPrograms = map[string]bool{
	"cat": true, "true": true, "false": true, ":": true, "echo": true, "": true,
	"less": true, "more": true, "vi": true, "vim": true, "nano": true,
}

func isCommandEnvVar(name string) bool {
	_, ok := commandEnvVars[name]
	_, dir := directoryEnvVars[name]
	return ok || dir
}

// assignmentIsRisky reports whether an assignment word changes something this gateway will not let change unattended: a watched or computed name, an assignment in an array subscript,
// or a commandEnvVars name given anything but an inert program written out (`GIT_PAGER=cat`).
func assignmentIsRisky(word string) bool {
	name, value, ok := cutAssignment(word)
	if !ok {
		return false
	}
	if target, computed := targetName(name); !computed && isCommandEnvVar(target) {
		if _, dir := directoryEnvVars[target]; dir {
			return removeQuotes(value) != "" || computes(value) || valueAssigns(word)
		}
		return !inertProgram(value) || valueAssigns(word)
	}
	return riskyName(name) || valueAssigns(word)
}

// inertProgram reports whether an assigned value is one inert program, written out.
func inertProgram(value string) bool {
	return !computes(value) && inertPrograms[removeQuotes(value)]
}

// isDangerousEnvVar reports whether NAME is one this gateway will not let change unattended.
func isDangerousEnvVar(name string) bool {
	if _, ok := dangerousEnvVars[name]; ok {
		return true
	}
	for prefix := range dangerousEnvPrefixes {
		if strings.HasPrefix(name, prefix) {
			return true
		}
	}
	return false
}

// assignmentName reports the variable NAME an inline assignment word sets — `NAME=value` or
// `NAME+=value` — and whether the word is one. The same "no slash, no space before the equals"
// heuristic `CommandOf` already uses to tell a leading assignment from a path-shaped argument,
// so the two cannot disagree about the same word; a name that is an expansion (`$a`, `$(echo PATH)`) is
// let through it, since the shell makes it a name only after that.
func assignmentName(word string) (string, bool) {
	name, _, ok := cutAssignment(word)
	return name, ok
}

// cutAssignment splits an assignment word at its first `=` that is outside an array subscript (`a[i=1]=x` is the name `a[i=1]`), the name's own `+`
// of `+=` dropped, and says whether the word is one by the heuristic above.
func cutAssignment(word string) (name, value string, ok bool) {
	eq, depth := -1, 0
	for i := 0; i < len(word) && eq < 0; i++ {
		switch word[i] {
		case '[':
			depth++
		case ']':
			depth = max(depth-1, 0)
		case '=':
			if depth == 0 {
				eq = i
			}
		}
	}
	if eq <= 0 {
		return "", "", false
	}
	name = strings.TrimSuffix(word[:eq], "+")
	if name == "" || strings.ContainsAny(name, "/ ") && !strings.ContainsAny(name, "$`") {
		return "", "", false
	}
	return name, word[eq+1:], true
}

// changesDangerousEnv reports whether a segment assigns, exports or rebinds one of the names
// above, in any of the shapes a line actually spells it:
//
//	an inline prefix       `PATH=/workspace x`, stacked ones included: `A=1 PATH=/workspace x`
//	an append              `PATH+=:/workspace`, the same word shape with `+=` for `=`
//	`export NAME=value`    always exports going forward, whatever ran it
//	`env NAME=value cmd`   env's own leading assignments, read before its command
//	`declare NAME=value` / `typeset NAME=value` / `readonly NAME=value` / `local NAME=value`
//	                       set it in the CURRENT shell, no `-x` needed: a later bare name in the SAME
//	                       command resolves through it, and an assignment keeps the variable's export
//	                       attribute, so `declare PATH=/evil` still reaches every child
//	`declare -n r=PATH`    a nameref forwards every later `r=…` to PATH (makesNameref)
//	`printf -v` `read` `mapfile` `readarray` `getopts` `wait -p` `for` `select`
//	                       each stores into a variable it is given by name (namesAssigned)
//	`let` and `((…))`      assign in arithmetic (arith.go), and so does `$((…))`, `$[…]`, an array subscript (`a[PATH=0]=1`), the offset of
//	                       `${x:PATH=0}`, `[[ 1 -eq PATH=0 ]]` and the value of an integer variable; `${PATH:=x}` assigns when PATH is unset
//	`alias NAME=value`     REBINDS A BARE NAME to anything, not only to a watched one
//	`hash -p path name`    forces a bare name to resolve to PATH without consulting $PATH
//	`builtin X` / `command X` / `time X` / `! X` / `then X` / `coproc X` …  are X: stepped past (pastPrefixes), so each of the above is caught behind them
//	`exec env PATH=…`      a wrapper (`nohup`, `timeout`, `xargs`, `sudo`, …) hides its command behind options this package does not know, and
//	                       `find -exec env …` and `flock f env …` run one as an argument, so `env` is looked for after every command word
//	a segment that is a watched name alone   `exec {PATH}>f` and `coproc PATH {…}` store a descriptor number in PATH, and
//	                       the brace and parenthesis boundaries leave `PATH` as a segment of its own, which no real command is
//
// Every NAME is read with its quotes removed, its subscript dropped, and a name the shell computes
// (`$a`, `${a}`, a substitution) counts as a watched one: `a=PATH; export $a=/e` sets PATH.
//
// Checked against the RAW segment, not CommandOf's resolved command: what matters changes
// before the resolved command runs, which CommandOf steps past rather than reports. Walls: envchange_test.go,
// envspellings_test.go (every spelling there is run in real bash when this machine has one new enough).
func changesDangerousEnv(seg *segment) bool {
	if bracketsAssign(seg.text()) {
		return true
	}
	// `{PATH}>out` stores the descriptor it opens in PATH, which is an assignment to it (`exec {PATH}>f`).
	for _, r := range seg.redirs {
		if strings.HasPrefix(r.fd, "{") && riskyName(strings.Trim(r.fd, "{}")) {
			return true
		}
	}
	// The words of the command: the parser keeps its redirections apart, so one among them (`2>/dev/null PATH=/e ls`) hides no assignment.
	words := seg.words
	i := pastPrefixes(words, 0)
	for ; i < len(words); i++ {
		if _, ok := assignmentName(words[i]); !ok {
			break
		}
		if assignmentIsRisky(words[i]) {
			return true
		}
	}
	i = pastPrefixes(words, i)
	if i >= len(words) {
		return false
	}
	if name, _ := targetName(words[i]); i == len(words)-1 && isDangerousEnvVar(name) {
		return true
	}
	if directChangesEnv(words[i:]) {
		return true
	}
	// `env` or `sudo` after the command word, whatever that is: a wrapper's own options hide its command (`exec -a x env PATH=…`, `nohup`, `timeout 5 sudo PATH=…`, `xargs`),
	// and `find . -exec env PATH=… probe {} \;` and `flock f env …` run it as an argument. Only the first needs a look: what follows a later one follows it.
	if setsEnvFromFiles(words[i:]) {
		return true
	}
	for j := i + 1; j < len(words); j++ {
		if name := strings.ToLower(commandWord(words[j])); name == "env" || name == "sudo" {
			return anyAssignmentIsRisky(words[j+1:])
		}
	}
	return false
}

// setsEnvFromFiles reports whether a command sets its child's environment from the files of a directory (`envdir DIR cmd`, `s6-envdir`, `chpst -e DIR`): any name, PATH and LD_PRELOAD
// among them, with values no line shows.
func setsEnvFromFiles(words []string) bool {
	for j, word := range words {
		switch strings.ToLower(commandWord(removeQuotes(word))) {
		case "envdir", "s6-envdir":
			return true
		case "chpst":
			rest := words[j+1:]
			for k := 0; k < len(rest); k++ {
				text, computed := literalHead(rest[k])
				if computed || !strings.HasPrefix(text, "-") {
					return computed
				}
				for at := 1; at < len(text); at++ {
					if text[at] == 'e' {
						return true
					}
					if strings.IndexByte(wrapperSpecs["chpst"].valued+wrapperSpecs["chpst"].moves, text[at]) >= 0 {
						if at == len(text)-1 {
							k++ // the value is the next word
						}
						break
					}
				}
			}
		}
	}
	return false
}

// directChangesEnv reads one command whose word is words[0]: the builtins and `env` that set a name.
func directChangesEnv(words []string) bool {
	rest := words[1:]
	name := commandWord(words[0])
	if lowered := strings.ToLower(name); lowered == "env" || lowered == "sudo" {
		name = lowered // `SUDO` and `ENV` open the same programs on a case-insensitive filesystem
	}
	switch name {
	case "export", "env", "readonly", "sudo":
		// `sudo NAME=value cmd` puts NAME in the command's environment as `env` does, whatever else (`-u bob`, `-E`) stands between. A string `env -S` splits is not read (holdsSplitString).
		return anyAssignmentIsRisky(rest)
	case "local", "declare", "typeset":
		// None of these needs `-x`: each sets the variable in the CURRENT shell, and the lookup that
		// resolves a later bare name in the SAME command reads the current shell's own variable
		// table. Assigning keeps a variable's export attribute (PATH is already exported), so the
		// new value reaches every child too. Whatever the flags, a watched name's assignment is flagged.
		return anyAssignmentIsRisky(rest) || makesNameref(rest)
	case "alias":
		for _, arg := range rest {
			if strings.Contains(arg, "=") {
				return true
			}
		}
	case "hash":
		for _, arg := range rest {
			if strings.Trim(arg, `"'`) == "-p" {
				return true
			}
		}
	case "let":
		return arithmeticAssigns(strings.Join(rest, " "))
	case "[[":
		return doubleBracketAssigns(rest)
	default:
		if assigned, ok := namesAssigned[name]; ok {
			return slices.ContainsFunc(assigned(rest), riskyName)
		}
	}
	return false
}

// pastPrefixes is the index of the word that names what runs, past every word that only prefixes it, repeated and in any order. `builtin` and `command` run
// the builtin after them as itself (`builtin declare PATH=/evil` is `declare PATH=/evil`), `builtin` with `--` after it and `command` with its options (`-p`,
// `--`). A `--` that opens the words is what `time -p --` leaves, and no command has the name. `coproc` runs the simple command after it in a subshell with its
// assignments (`coproc PATH=/e ls`). The parser has taken the reserved words (`time`, `!`, `if`, `then`, `do`, `{`) out of the words already. Skipping more than bash does only flags more.
func pastPrefixes(words []string, i int) int {
	skip := func(match func(string) bool) {
		for i++; i < len(words) && match(strings.Trim(words[i], `"'`)); i++ {
		}
	}
	for i < len(words) {
		switch commandWord(words[i]) {
		case "builtin":
			skip(func(w string) bool { return w == "--" })
		case "command":
			skip(func(w string) bool { return strings.HasPrefix(w, "-") })
		case "--", "coproc":
			i++
		default:
			return i
		}
	}
	return i
}

func anyAssignmentIsRisky(args []string) bool {
	for _, arg := range args {
		if assignmentIsRisky(arg) {
			return true
		}
	}
	return false
}
