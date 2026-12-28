package shell

import "strings"

// A WORD THE LINE BUILDS CAN SPELL A GIT OPTION. `c=-c; git clone "$c" core.hooksPath=./h src d` and `o=--upload-pack; git fetch "$o" 'rm -rf y' origin` run a program in real git, and the words
// are the shape of `git clone "$url" "$dir"`, which must pass: no rule over the git line alone can tell them apart. What tells them apart is where the value came from, and the line says
// when it assigns the name itself: a name the SAME line gives a value that is not plain text (`c=-c`, `c+=c`, `o=$(echo -c)`, `read c`) is data the line built, and a bare use of it among the
// words of a git subcommand that takes options that run a program is held. A name the line never assigns (`"$url"` from the environment, a positional) is unknown, as every computed word is, and passes.
//
// The cost, taken: `url=$(git config remote.origin.url); git clone "$url" d` and `b=$(git branch --show-current); git pull origin "$b"` pause, where `git checkout "$b"`, `git log "$b"` and a literal
// `url=https://x/y.git` do not. What stays open is a value the line does not assign (the environment, an earlier call).

// gitOptionSubcommands are the subcommands whose options can run a program or write a configuration that does (gitCommandOptions, `clone -c`, `config -e`), where a word built from data may be
// the option.
var gitOptionSubcommands = map[string]bool{
	"clone": true, "init": true, "fetch": true, "pull": true, "ls-remote": true, "push": true, "archive": true, "rebase": true, "difftool": true, "mergetool": true,
	"grep": true, "filter-branch": true, "config": true, "bisect": true, "submodule": true,
}

// builtNames are the names the line gives a value that is not plain text: an assignment (leading, or behind `export`, `declare`, `typeset`, `local`, `readonly`) whose value holds an expansion,
// opens with a dash, or is appended (`+=`), and a name `read`, `mapfile`, `readarray` or `printf -v` fills.
func builtNames(segments []*segment) map[string]bool {
	var names map[string]bool
	add := func(name string) {
		if names == nil {
			names = map[string]bool{}
		}
		names[name] = true
	}
	for _, segment := range segments {
		words := segment.words
		for len(words) > 0 {
			name, value, appended, ok := plainAssignment(words[0])
			if !ok {
				break
			}
			if appended || valueIsBuilt(value) {
				add(name)
			}
			words = words[1:]
		}
		if len(words) == 0 {
			continue
		}
		switch builtin := strings.ToLower(commandWord(removeQuotes(words[0]))); builtin {
		case "export", "declare", "typeset", "local", "readonly":
			for _, word := range words[1:] {
				if name, value, appended, ok := plainAssignment(word); ok && (appended || valueIsBuilt(value)) {
					add(name)
				}
			}
		case "read", "mapfile", "readarray":
			for _, word := range words[1:] {
				if text := removeQuotes(word); !strings.HasPrefix(text, "-") && isIdentifier(text) {
					add(text)
				}
			}
		case "printf":
			for i, word := range words[1:] {
				if removeQuotes(word) == "-v" && i+2 < len(words) {
					add(removeQuotes(words[i+2]))
				}
			}
		}
	}
	return names
}

// plainAssignment reads `NAME=value` and `NAME+=value`.
func plainAssignment(word string) (name, value string, appended, ok bool) {
	eq := strings.IndexByte(word, '=')
	if eq <= 0 {
		return "", "", false, false
	}
	name = word[:eq]
	if appended = strings.HasSuffix(name, "+"); appended {
		name = name[:len(name)-1]
	}
	if !isIdentifier(name) {
		return "", "", false, false
	}
	return name, word[eq+1:], appended, true
}

// valueIsBuilt reports whether an assigned value is more than text the line spells and git reads as a value: it holds an expansion or a substitution (an arithmetic result `$((…))` alone is a number),
// or it opens with a dash.
func valueIsBuilt(value string) bool {
	if strings.HasPrefix(value, "$((") && strings.HasSuffix(value, "))") {
		return false
	}
	return strings.ContainsAny(value, "$`") || strings.HasPrefix(removeQuotes(value), "-")
}

// gitWordIsBuilt reports whether a git command (name and args as commandOf hands them back, or every word behind a wrapper that hid the command) has, among the words after a subcommand in
// gitOptionSubcommands, a bare use of a name the line built.
func gitWordIsBuilt(name string, args []string, built map[string]bool) bool {
	if len(built) == 0 {
		return false
	}
	if name == wrapperUnresolved {
		for i, word := range args {
			if isGitWord(word) && gitWordIsBuilt("git", args[i+1:], built) {
				return true
			}
		}
		return false
	}
	if !isGitWord(name) {
		return false
	}
	for i := 0; i < len(args); i++ {
		word := removeQuotes(args[i])
		switch {
		case word == "-c" || word == "--config-env" || gitValuedOptions[word]:
			i++
		case strings.HasPrefix(word, "-"):
		default:
			if !gitOptionSubcommands[strings.ToLower(word)] {
				return false
			}
			for _, arg := range args[i+1:] {
				if variable, ok := bareVariable(arg); ok && built[variable] {
					return true
				}
			}
			return false
		}
	}
	return false
}

// bareVariable is the name of a word that is one variable and nothing else, quoted or not: `$c`, `"$c"`, `${c}`, `"${c}"`.
func bareVariable(word string) (string, bool) {
	text := strings.Trim(word, `"`)
	text, ok := strings.CutPrefix(text, "$")
	if !ok {
		return "", false
	}
	if braced, ok := strings.CutPrefix(text, "{"); ok {
		if text, ok = strings.CutSuffix(braced, "}"); !ok {
			return "", false
		}
	}
	return text, isIdentifier(text)
}
