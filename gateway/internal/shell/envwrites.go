package shell

import "strings"

// envWriteOptions are the environment names a program reads a destination from, by the program, each with the option form it is measured as: `GIT_WORK_TREE=/etc git checkout -f`
// writes where `git --work-tree=/etc checkout -f` does, `GIT_DIR` where `--git-dir` does, and `TMPDIR=/etc mktemp` where `mktemp --tmpdir=/etc` does. `GIT_INDEX_FILE` has no option form; it is
// the file git writes its index to, so it is measured as a repository option is (a destination unless the subcommand only reads, gitReads).
//
// `GIT_OBJECT_DIRECTORY` (where objects are written) and `GIT_COMMON_DIR` (the repository's control files) are repository destinations as `GIT_DIR` is. Any other `GIT_*` name
// this reader does not know is not taken as inert (gitInertEnv, an allow-list): `GIT_TRACE=/etc/x` writes a file, so the line asks.
var envWriteOptions = map[string]map[string]string{
	"git": {"GIT_WORK_TREE": "--work-tree", "GIT_DIR": "--git-dir", "GIT_INDEX_FILE": "--work-tree", "GIT_OBJECT_DIRECTORY": "--git-dir",
		"GIT_COMMON_DIR": "--git-dir"},
	"mktemp": {"TMPDIR": "--tmpdir"},
}

// gitInertEnv are the `GIT_*` names git reads no file or directory from: who and when a commit records, whether it prompts or locks, how a pathspec reads, and where discovery
// stops. A name the shell runs a program from (`GIT_PAGER`, `GIT_SSH_COMMAND`) is the environment rail's (commandEnvVars), not this one's.
var gitInertEnv = map[string]bool{
	"GIT_AUTHOR_NAME": true, "GIT_AUTHOR_EMAIL": true, "GIT_AUTHOR_DATE": true, "GIT_COMMITTER_NAME": true, "GIT_COMMITTER_EMAIL": true,
	"GIT_COMMITTER_DATE": true, "GIT_TERMINAL_PROMPT": true, "GIT_OPTIONAL_LOCKS": true, "GIT_FLUSH": true, "GIT_PROGRESS_DELAY": true,
	"GIT_NO_REPLACE_OBJECTS": true, "GIT_LITERAL_PATHSPECS": true, "GIT_GLOB_PATHSPECS": true, "GIT_NOGLOB_PATHSPECS": true,
	"GIT_ICASE_PATHSPECS": true, "GIT_CEILING_DIRECTORIES": true, "GIT_DISCOVERY_ACROSS_FILESYSTEM": true, "GIT_MERGE_VERBOSITY": true,
	"GIT_DEFAULT_HASH": true, "GIT_ADVICE": true,
}

// unknownGitEnv reports whether a name is a `GIT_*` name git may read a destination from that this reader does not measure: neither measured (envWriteOptions), inert
// (gitInertEnv), nor one another rail reads (a program it runs, a watched name).
func unknownGitEnv(name string) bool {
	return strings.HasPrefix(name, "GIT_") && envWriteOptions["git"][name] == "" && !gitInertEnv[name] && !isCommandEnvVar(name) && !isDangerousEnvVar(name)
}

// envOptions are the option words the environment before a program's word gives it (an inline `NAME=value`, env's own assignments, `sudo NAME=value`), for its option reader to measure, and
// a reason when one cannot be read: a value the shell computes (`GIT_DIR="$d" git init`) is a destination nobody can name, so the line asks. before are the words ahead of the program's own.
// An empty value is the name unset for the program and gives nothing.
func envOptions(program string, before []string) (opts []string, unsure string) {
	names := envWriteOptions[program]
	for _, word := range before {
		name, value, ok := cutAssignment(word)
		if !ok {
			continue
		}
		option, watched := names[quoteRemoval.Replace(name)]
		switch {
		case !watched && program == "git" && unknownGitEnv(quoteRemoval.Replace(name)):
			unsure = name + " is a git setting this reader does not measure, so where git writes is not on the line"
		case !watched:
		case computes(value) || valueAssigns(word):
			unsure = name + " is computed here, so where " + program + " writes is not on the line"
		case removeQuotes(value) != "":
			opts = append(opts, option+"="+value)
		}
	}
	return opts, unsure
}

// setsWriteEnvElsewhere reports whether the line names an envWriteOptions name of a program it runs anywhere but in an assignment ahead of that program's word in the same command
// (`export GIT_DIR=/etc; git init`, `declare TMPDIR=/etc; mktemp`, `GIT_DIR=/etc; git init`), or by name (`printf -v TMPDIR`, `read TMPDIR`, `for TMPDIR in`, `declare -n r=TMPDIR`):
// where the program writes then depends on the shell's state, which this reader does not follow, so the line asks. Any mention counts, as for CDPATH (mentionsAny); the cost
// is a line that also reads the name asking. With git on the line, an assignment to a GIT_* name it does not know (unknownGitEnv) counts too.
func setsWriteEnvElsewhere(segments []*segment) bool {
	runs := map[string]bool{}
	for _, seg := range segments {
		for _, word := range seg.words {
			if program := strings.ToLower(commandWord(removeQuotes(word))); envWriteOptions[program] != nil {
				runs[program] = true
			}
		}
	}
	for _, seg := range segments {
		ahead := map[string]int{} // how many words stand before each program's word in this command, read once (a line of many assignments stays linear)
		for program := range runs {
			ahead[program] = len(beforeProgram(seg.words, program))
		}
		for j, word := range seg.words {
			for program := range runs {
				if ahead[program] > j {
					continue // the program's own environment, measured by envOptions
				}
				if program == "git" {
					if name, _, ok := cutAssignment(word); ok && unknownGitEnv(quoteRemoval.Replace(name)) {
						return true
					}
				}
				for name := range envWriteOptions[program] {
					if strings.Contains(word, name) || strings.Contains(removeQuotes(word), name) {
						return true
					}
				}
			}
		}
	}
	return false
}

// beforeProgram are the words of a segment ahead of the first word that names program.
func beforeProgram(words []string, program string) []string {
	for i, word := range words {
		if strings.ToLower(commandWord(removeQuotes(word))) == program {
			return words[:i]
		}
	}
	return nil
}

// withEnvOptions is a program's arguments with the options its environment gives it (envOptions) ahead of its own, noting in unsure a value that cannot be read.
func withEnvOptions(program string, words, args []string, unsure *string) []string {
	if envWriteOptions[program] == nil {
		return args
	}
	opts, why := envOptions(program, beforeProgram(words, program))
	if why != "" {
		*unsure = why
	}
	if len(opts) == 0 {
		return args
	}
	return append(opts, args...)
}
