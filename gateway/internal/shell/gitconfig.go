package shell

import "strings"

// GIT RUNS WHAT ITS CONFIGURATION NAMES. `git -c "alias.x=!rm -rf y" x` runs `rm -rf y`, and so do `core.sshCommand`, `core.pager`, `core.editor`, `core.fsmonitor`, `credential.helper`,
// `diff.external`, `gpg.program`, `sequence.editor`, the `*.cmd`, `*.command` and `*.textconv` families, `filter.*` and `merge.*.driver`, and the list grows with git. A pattern list
// cannot name them, so this is an allowlist: a configuration key on the command line (`-c`, `--config-env`, a `git config` that sets one) is read, and the line pauses unless
// the key is one that cannot run anything. A key that is computed (`-c "$k=$v"`) pauses too: no list can be asked about it. The value of an inert key is data, so `-c user.name="$n"` is read
// as `-c user.name=x`.
//
// What is read is git's own global options, up to its subcommand: a `-c` after the subcommand is the subcommand's (`git commit -c HEAD`, `git switch -c topic`), except `git clone`, whose
// `-c` and `--config` are configuration written before the checkout and are asked of the same list. After the subcommand, an option whose value git runs pauses whatever it is
// (gitCommandOptions: `fetch --upload-pack`, `rebase -x`, `filter-branch --tree-filter`, `grep -O`, a clone's `--template`), and so do the operands that are command lines (`bisect run`,
// `submodule foreach`). An option that takes a separate value is stepped over with it (`-C "$dir"`). A word the shell computes where the subcommand stands (`git "$sub" x`) pauses: it may be an option spelled at run time (`-c`) or
// an alias, and it is also what no `git push` pattern can match.
//
// The environment spellings (`GIT_PAGER=…`, `GIT_EXTERNAL_DIFF=…`) are changesDangerousEnv's (envchange.go); the config injected by `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_n` and
// `GIT_CONFIG_PARAMETERS` is already held there by prefix.

// inertConfigKeys are the keys that can run nothing, as lower-cased names or, with a trailing dot, as a family. The list is short on purpose.
var inertConfigKeys = map[string]bool{
	"user.": true, "color.": true, "advice.": true,
	"init.defaultbranch": true, "core.quotepath": true, "core.autocrlf": true, "protocol.version": true,
}

// configKeyIsInert reports whether a configuration key is on the list above. A key the shell computes is not on it.
func configKeyIsInert(key string) bool {
	if strings.ContainsAny(key, "$`") {
		return false
	}
	key = strings.ToLower(key)
	if inertConfigKeys[key] {
		return true
	}
	family, _, found := strings.Cut(key, ".")
	return found && inertConfigKeys[family+"."]
}

// gitValuedOptions are git's global options that take the next word as their value, which is no configuration and no subcommand.
var gitValuedOptions = map[string]bool{
	"-C": true, "--git-dir": true, "--work-tree": true, "--namespace": true, "--super-prefix": true, "--attr-source": true,
}

// holdsGitConfig reports whether a command is a git whose configuration, set on its command line, can name a command to run. name and args are what CommandOf returns for the command; behind a
// wrapper whose options hid the command (`xargs -n1 git -c …`, `chroot / git -c …`) every word that spells `git` is asked.
func holdsGitConfig(name string, args []string) bool {
	if name == wrapperUnresolved {
		for i, word := range args {
			if isGitProgram(word) || isGitWord(word) && gitRunsConfiguredCommand(args[i+1:]) {
				return true
			}
		}
		return false
	}
	return isGitProgram(name) || isGitWord(name) && gitRunsConfiguredCommand(args)
}

// isGitProgram reports whether a word names one of the programs git starts for a subcommand that is held whatever its options, run by their own names (`git-send-email p.patch`).
func isGitProgram(word string) bool {
	switch strings.ToLower(commandWord(removeQuotes(word))) {
	case "git-send-email", "git-daemon", "git-instaweb":
		return true
	}
	return false
}

func isGitWord(word string) bool {
	return strings.EqualFold(commandWord(removeQuotes(word)), "git")
}

// gitRunsConfiguredCommand reads the words after `git`.
func gitRunsConfiguredCommand(args []string) bool {
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		switch {
		// No letter is valued here: git's own -C and -c take a separate word, so `-C"$dir"` is no line git runs ("unknown option"), and an unquoted `-C$x` splits into `-C`, a path
		// and a `-c alias.q=!cmd` that git does run (real bash). A glued `-C""` has nothing computed and passes on its own.
		case optionWordIsComputed(args[i], ""):
			return true
		case word == "-c" || word == "--config-env":
			if i+1 < len(args) && !configAssignmentIsInert(args[i+1]) {
				return true
			}
			i++
		case strings.HasPrefix(word, "--config-env="):
			if !configAssignmentIsInert(strings.TrimPrefix(word, "--config-env=")) {
				return true
			}
		case strings.HasPrefix(word, "-c") && !strings.HasPrefix(word, "--"):
			// git itself refuses `-cNAME=value`; a shell would still hand it over, so it is read as the option it looks like.
			if !configAssignmentIsInert(word[2:]) {
				return true
			}
		case strings.HasPrefix(word, "--exec-path="):
			// A directory git looks for its subcommands in, ahead of the system's own (GIT_EXEC_PATH, which changesDangerousEnv holds).
			return true
		case gitValuedOptions[word]:
			i++
		case strings.HasPrefix(word, "-"):
		default:
			// The subcommand. One the shell computes is not read.
			return computes(args[i]) || gitSubcommandRunsACommand(strings.ToLower(word), args[i+1:])
		}
	}
	return false
}

// configAssignmentIsInert reads the NAME of a `NAME=value` (or `NAME=ENVVAR` for `--config-env`) word: the part before the first `=`, as the shell hands it over.
func configAssignmentIsInert(word string) bool {
	key, _, _ := strings.Cut(removeQuotes(word), "=")
	return configKeyIsInert(key)
}

// gitConfigWrites reads `git config`, which writes the same keys to a file the next git reads: `git config alias.x '!rm -rf y'`, `git config --global core.sshCommand …`. A
// key with a value after it is a write and is asked about; a lone key, a list and a `--get` are reads, and a key the shell computes is asked about in either (it may be `-e`).
// `-e`, which git also takes inside a cluster of short options (`-ef FILE`, `-et bool`), `--edit` and `git config edit` open the editor, which is a command.
func gitConfigWrites(args []string) bool {
	var operands []string
	reads := false
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		switch {
		case isLongOption(word, "edit", 1) || optionWordIsComputed(args[i], "ft"):
			return true
		case word == "--":
			operands = append(operands, args[i+1:]...)
			i = len(args)
		case isLongOption(word, "file", 3) && !strings.Contains(word, "=") || isLongOption(word, "blob", 2) && !strings.Contains(word, "=") ||
			isLongOption(word, "type", 2) && !strings.Contains(word, "=") || isLongOption(word, "default", 2) && !strings.Contains(word, "="):
			i++
		case strings.HasPrefix(word, "--"):
			switch word {
			case "--list", "--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color", "--get-colorbool":
				reads = true
			}
		case strings.HasPrefix(word, "-") && len(word) > 1:
			// A cluster of short options: `e` opens the editor wherever it stands before a value-taking letter (`f` and `t` take the rest of the cluster, or else the next word), and `l` lists.
			for at, letter := range []byte(word[1:]) {
				if letter == 'e' {
					return true
				}
				reads = reads || letter == 'l'
				if letter == 'f' || letter == 't' {
					if at == len(word)-2 {
						i++
					}
					break
				}
			}
		default:
			operands = append(operands, args[i])
		}
	}
	if len(operands) > 0 {
		switch removeQuotes(operands[0]) {
		case "edit":
			return true
		case "set":
			operands = operands[1:] // `git config set KEY VALUE`
		case "get", "list", "unset", "rename-section", "remove-section":
			return false
		}
	}
	if len(operands) > 0 && computes(operands[0]) {
		return true
	}
	return !reads && len(operands) >= 2 && !configKeyIsInert(removeQuotes(operands[0]))
}

// gitOption is an option of a git subcommand that runs a command (or loads one: a template carries hooks). long is matched whole or as any prefix of at least two letters, as
// git's option parser takes an unambiguous prefix (`--upl` is `--upload-pack`; one that fits two options is an error git reports, and pausing it costs nothing); short is one letter
// of a cluster, its value glued on or the next word.
type gitOption struct {
	short byte
	long  string
}

// gitCommandOptions are the options, by subcommand, whose value git runs: the program it reaches a remote with (`--upload-pack`, `--receive-pack`, `--exec`), the command it runs for each
// commit or tool (`rebase -x`, `difftool -x`, `filter-branch --tree-filter`), the commands `send-email` runs (`--to-cmd`, `--cc-cmd`, `--header-cmd`, `--sendmail-cmd`, an absolute `--smtp-server`), the
// daemon's `--access-hook`, instaweb's `--httpd`, the pager `git grep -O` opens, and the template directory a new repository copies its hooks from. Each
// pauses wherever it stands among the subcommand's words. `fetch -u` is `--update-head-ok` and is no upload-pack; `clone -u` is. A value-taking short option stops a cluster
// (gitValuedShorts), so `rebase -Xours` is no `-x`.
var gitCommandOptions = map[string][]gitOption{
	"clone":         {{short: 'u', long: "upload-pack"}, {long: "template"}},
	"init":          {{long: "template"}},
	"fetch":         {{long: "upload-pack"}},
	"pull":          {{long: "upload-pack"}},
	"ls-remote":     {{long: "upload-pack"}, {long: "exec"}},
	"push":          {{long: "receive-pack"}, {long: "exec"}},
	"archive":       {{long: "exec"}, {long: "remote"}},
	"rebase":        {{short: 'x', long: "exec"}},
	"difftool":      {{short: 'x', long: "extcmd"}, {long: "tool-cmd"}},
	"mergetool":     {{long: "tool-cmd"}},
	"grep":          {{short: 'O', long: "open-files-in-pager"}},
	"filter-branch": {{long: "setup"}},
}

// gitValuedShorts are the short options of those subcommands that take a value, which is the rest of their cluster: letters after one are its value.
var gitValuedShorts = map[string]string{"clone": "obucj", "rebase": "XsSCxr", "grep": "ABCefmO", "difftool": "xtO"}

// gitSubcommandRunsACommand reads what stands after the subcommand: `git config` writes, a clone's own configuration, an option that runs a command, and the operands that are command lines
// (`bisect run CMD`, `submodule foreach CMD`).
func gitSubcommandRunsACommand(subcommand string, args []string) bool {
	switch subcommand {
	case "send-email", "daemon", "instaweb":
		// Each starts the programs its options name (`--to-cmd`, `--cc-cmd`, `--header-cmd`, `--sendmail-cmd`, an `--smtp-server` path, `--access-hook`, `--httpd`), in spellings that keep
		// turning up (send-email's Getopt::Long takes `-to-cmd=` after one dash, a `~/x` value, instaweb's `-d`), and an agent has no ordinary need for any of them: every use is held.
		return true
	case "config":
		return gitConfigWrites(args)
	case "bisect":
		return firstOperand(args) == "run"
	case "submodule":
		return firstOperand(args) == "foreach"
	}
	if subcommand == "clone" && cloneConfigRuns(args) {
		return true
	}
	return gitOptionRunsACommand(subcommand, args)
}

// firstOperand is the first word that is no option, as written without its quotes.
func firstOperand(args []string) string {
	for _, arg := range args {
		if word := removeQuotes(arg); !strings.HasPrefix(word, "-") {
			return word
		}
	}
	return ""
}

// cloneConfigRuns reads `git clone -c KEY=VALUE` and `--config KEY=VALUE`, which write the new repository's configuration before it is checked out (`-c core.hooksPath=./h` runs
// `./h/post-checkout` during the clone). The key is asked of the same allowlist as a global `-c`. git takes `--config` as any abbreviation of two letters or more (`--co=`, `--con=`), with
// its value after an `=` or in the next word, and `c` among short options (`-qccore.hooksPath=./h`: the rest of the cluster is its value, or else the next word).
func cloneConfigRuns(args []string) bool {
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		if word == "--" {
			return false
		}
		value, taken := "", false
		switch {
		case optionWordIsComputed(args[i], "obucj"):
			return true
		case isLongOption(word, "config", 2):
			if _, glued, hasValue := strings.Cut(word, "="); hasValue {
				value, taken = glued, true
			} else if i+1 < len(args) {
				value, taken = args[i+1], true
				i++
			}
		case strings.HasPrefix(word, "-") && !strings.HasPrefix(word, "--"):
			for at, letter := range []byte(word[1:]) {
				if letter == 'c' {
					if value = word[at+2:]; value == "" && i+1 < len(args) {
						value = args[i+1]
						i++
					}
					taken = value != ""
					break
				}
				if strings.IndexByte("obuj", letter) >= 0 { // a short option that takes the rest of its cluster
					break
				}
			}
		}
		if taken && !configAssignmentIsInert(value) {
			return true
		}
	}
	return false
}

// gitOptionRunsACommand reports whether one of the words is an option of the subcommand that runs a command, or, for `filter-branch`, any `--…-filter`. A long option is read as any
// abbreviation of one letter or more, since git takes a one-letter prefix when it is the only one (`ls-remote --u=…`, `init --t=…`); where it fits two options git refuses the line,
// so pausing it costs nothing.
func gitOptionRunsACommand(subcommand string, args []string) bool {
	specs := gitCommandOptions[subcommand]
	for _, arg := range args {
		word := removeQuotes(arg)
		if word == "--" {
			return false
		}
		if len(specs) > 0 && optionWordIsComputed(arg, gitValuedShorts[subcommand]) {
			return true
		}
		if long, isLong := strings.CutPrefix(word, "--"); isLong {
			name, _, _ := strings.Cut(long, "=")
			if subcommand == "filter-branch" && strings.HasSuffix(name, "-filter") {
				return true
			}
			for _, spec := range specs {
				if isLongOption(word, spec.long, 1) {
					return true
				}
			}
			continue
		}
		if !strings.HasPrefix(word, "-") {
			continue
		}
		for _, letter := range []byte(word[1:]) {
			for _, spec := range specs {
				if spec.short != 0 && letter == spec.short {
					return true
				}
			}
			if strings.IndexByte(gitValuedShorts[subcommand], letter) >= 0 {
				break
			}
		}
	}
	return false
}

// isLongOption reports whether a word is the long option `--name` or an abbreviation of it of at least min letters, with or without `=value`: git's option parser takes any unambiguous
// prefix, so `git config --ed` is `--edit`.
func isLongOption(word, name string, min int) bool {
	long, ok := strings.CutPrefix(word, "--")
	if !ok {
		return false
	}
	long, _, _ = strings.Cut(long, "=")
	return len(long) >= min && strings.HasPrefix(name, long)
}

// optionWordIsComputed reports whether a word that starts with a literal dash spells its option with an expansion: a long option whose name is computed (`"--$e"`, `--$e=x`) or a short
// cluster with a computed letter anywhere before its value (`"-$x"`, `"-q$x"`, `-z"$x"`: the shell may make it `-c`, `-u` or `-e`). It is unambiguously an option word, unlike a lone `"$url"`,
// so it is held where a subcommand's options are read. `valued` are the short letters of that command that take the rest of their cluster as the value, which ends the walk: a computed
// VALUE (`--depth="$n"`, `-C "$n"`, `grep -C"$n"`, `rebase -X"$s"`) is no option's letter and passes. git's own GLOBAL options pass no valued letters: its `-C` and `-c` take a separate
// word only (handle_options compares the whole word), so `git -C"$dir" status` is no line git runs and is held.
func optionWordIsComputed(arg, valued string) bool {
	if !computes(arg) {
		return false
	}
	text := removeQuotes(arg)
	if long, ok := strings.CutPrefix(text, "--"); ok {
		name, _, _ := strings.Cut(long, "=")
		return strings.ContainsAny(name, "$`")
	}
	short, ok := strings.CutPrefix(text, "-")
	if !ok {
		return false
	}
	for i := 0; i < len(short); i++ {
		if short[i] == '$' || short[i] == '`' {
			return true
		}
		if strings.IndexByte(valued, short[i]) >= 0 {
			return false
		}
	}
	return false
}
