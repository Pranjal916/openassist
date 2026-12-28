package shell

import "strings"

// The builtins other than `export` that assign a variable BY NAME, found the way bash reads their words (checked against bash 5.2): which word is a
// name, and not an option's argument (`read -p PATH x` prompts with PATH and sets x).

// quoteRemoval is what the shell does to a word before a builtin sees it, as far as a NAME is concerned: `"PATH"`, `P'AT'H`, `\PATH` and a name
// continued onto the next line (`PA\<newline>TH`) are PATH.
var quoteRemoval = strings.NewReplacer("\\\n", "", `'`, "", `"`, "", `\`, "")

// targetName reduces a word naming a variable to the name it assigns, and says whether the name is COMPUTED (`$a`, `${a}`, `$(echo PATH)`,
// a backtick): the shell expands it first, so no name can be read from the line. `PATH[0]` is PATH: element 0 is what `$PATH` reads.
func targetName(word string) (name string, computed bool) {
	name = quoteRemoval.Replace(word)
	if i := strings.IndexByte(name, '['); i >= 0 {
		name = name[:i]
	}
	return name, strings.ContainsAny(name, "$`")
}

// riskyName reports whether assigning to the variable a word names is a change this gateway will not let pass unattended: a watched name (one a command line is assigned to included), or a
// computed one, which can be anything (`a=PATH; export $a=/e`). The cost of the second is a pause on a script that assigns through a variable's name.
func riskyName(word string) bool {
	name, computed := targetName(word)
	return computed || isDangerousEnvVar(name) || isCommandEnvVar(name)
}

// options splits a builtin's leading option words from its operands as bash's getopt does: a cluster is read letter by letter (`-rn3`), a letter
// in withArg takes the rest of its cluster or else the next word, and `--` ends them. The words those letters took come back by letter.
func options(args []string, withArg string) (taken map[byte][]string, operands []string) {
	taken = map[byte][]string{}
	i := 0
	for ; i < len(args); i++ {
		word := quoteRemoval.Replace(args[i])
		if word == "--" {
			i++
			break
		}
		if len(word) < 2 || word[0] != '-' {
			break
		}
		for j := 1; j < len(word); j++ {
			if strings.IndexByte(withArg, word[j]) < 0 {
				continue
			}
			value := word[j+1:]
			if value == "" && i+1 < len(args) {
				i++
				value = args[i]
			}
			taken[word[j]] = append(taken[word[j]], value)
			break
		}
	}
	return taken, args[i:]
}

// namesAssigned maps a command word to the words of its arguments it assigns as variable names. `read` and `mapfile` take their options with
// arguments (a prompt, a delimiter, a count, a file descriptor, a callback); `-a` names the array `read` fills; `getopts` sets the name after its
// option string; `wait -p` stores a process id; `for` and `select` set their loop variable in the current shell, so `for PATH in /e; do …` is an assignment.
var namesAssigned = map[string]func(args []string) []string{
	"printf": func(args []string) []string { taken, _ := options(args, "v"); return taken['v'] },
	"read": func(args []string) []string {
		taken, operands := options(args, "adinNptu")
		return append(taken['a'], operands...)
	},
	"mapfile":   mapfileNames,
	"readarray": mapfileNames,
	"getopts":   func(args []string) []string { return args[min(1, len(args)):min(2, len(args))] },
	"wait":      func(args []string) []string { taken, _ := options(args, "p"); return taken['p'] },
	"for":       func(args []string) []string { return args[:min(1, len(args))] },
	"select":    func(args []string) []string { return args[:min(1, len(args))] },
}

func mapfileNames(args []string) []string {
	_, operands := options(args, mapfileWithArg)
	return operands
}

// mapfileWithArg is the letters of `mapfile`/`readarray` that take an argument.
const mapfileWithArg = "dnOsuCc"

// makesNameref reports whether a `declare`/`typeset`/`local` line makes a NAMEREF (`-n`) that is not plainly one to an unwatched name. A nameref
// forwards every later assignment to the variable it names (`declare -n r=PATH; r=/e` sets PATH), so what the target is decides it: a literal,
// unwatched name is no change; a watched one, a computed one and none yet (the target is given by a later `r=PATH`) are.
func makesNameref(args []string) bool {
	nameref := false
	var operands []string
	for i, arg := range args {
		word := quoteRemoval.Replace(arg)
		if word == "--" {
			operands = append(operands, args[i+1:]...)
			break
		}
		if len(word) > 1 && word[0] == '-' {
			nameref = nameref || strings.Contains(word, "n")
			continue
		}
		operands = append(operands, arg)
	}
	if !nameref {
		return false
	}
	for _, operand := range operands {
		_, target, assigned := strings.Cut(operand, "=")
		if !assigned {
			return true
		}
		name, computed := targetName(target)
		if computed || isDangerousEnvVar(name) || !isIdentifier(name) {
			return true
		}
	}
	return false
}

func isIdentifier(name string) bool {
	if name == "" || name[0] >= '0' && name[0] <= '9' {
		return false
	}
	for i := 0; i < len(name); i++ {
		if !isNameRune(name[i]) {
			return false
		}
	}
	return true
}
