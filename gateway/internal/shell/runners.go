package shell

import (
	"regexp"
	"strings"
)

// THREE WAYS A SCRIPT RAN WITH NO CARD in the runner the product ships. The runner is built FROM python:3.13-slim with
// uv and uvx copied in (deploy/openassist.Dockerfile), so:
//   - a version-suffixed interpreter (`python3.13 x.py`, `/usr/local/bin/python3.13 -c …`) is the interpreter (interpreterName);
//   - `uv run` hands its operand on as a command, and `uvx` fetches and runs a package's tool (uvRunsAProgram);
//   - `xargs -I{} sh -c '{}' < list` runs each line of a file as a shell command: the `-c` operand is xargs' replacement string, which the
//     line never shows (xargsFeedsAShell).
// The reader stays a heuristic, not a boundary (SECURITY.md): these close the spellings found, and the product's words say it can miss some.

// versionedInterpreter is an interpreter's name with a version on it, and the name the tables know it by.
var versionedInterpreter = regexp.MustCompile(`^(python|pypy)\d*(\.\d+)*$`)

// interpreterName folds `python3.13`, `python2`, `pypy3` to `python3`, and `nodejs` to `node`; any other name is returned as it is.
func interpreterName(name string) string {
	if name == "nodejs" {
		return "node"
	}
	if name != "python" && versionedInterpreter.MatchString(name) {
		return "python3"
	}
	return name
}

// uvValueFlags are `uv run` options that take the next word as their value; any option not named here or in uvSwitches is not read, so
// the call pauses rather than guess which word is the command.
var uvValueFlags = map[string]bool{
	"--with": true, "--python": true, "-p": true, "--project": true, "--directory": true, "--env-file": true, "--extra": true,
	"--group": true, "--package": true, "--with-requirements": true, "--with-editable": true, "--index": true, "--default-index": true,
}

var uvSwitches = map[string]bool{
	"--frozen": true, "--locked": true, "--no-sync": true, "--isolated": true, "--no-project": true, "--all-extras": true,
	"--no-dev": true, "-q": true, "--quiet": true, "-v": true, "--verbose": true, "--offline": true, "--active": true,
}

// scriptSuffixes are files a program runs as a script.
var scriptSuffixes = []string{".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".pl", ".rb", ".php", ".lua"}

// uvRunsAProgram reports whether a `uv run` or `uvx` invocation runs a script or code the line does not show. `uv run pytest` runs a
// project's own tool, as `pytest` does on its own; `uv run python …`, `uv run x.py`, `uv run -m …` and a path run a program.
func uvRunsAProgram(name string, args []string) bool {
	if name == "uvx" || (name == "uv" && len(args) > 0 && args[0] == "tool" && len(args) > 1 && args[1] == "run") {
		return !describesItself(args)
	}
	if name != "uv" || len(args) == 0 || args[0] != "run" {
		return false
	}
	rest := args[1:]
	for i := 0; i < len(rest); i++ {
		a := removeQuotes(rest[i])
		switch {
		case a == "--":
			continue
		case uvValueFlags[a]:
			i++
		case uvSwitches[a]:
		case strings.HasPrefix(a, "--") && strings.Contains(a, "=") && uvValueFlags[a[:strings.Index(a, "=")]]:
		case a == "-m" || a == "--module" || a == "-s" || a == "--script":
			return true
		case strings.HasPrefix(a, "-"):
			return true
		default:
			return runsAScriptWord(a)
		}
	}
	return true
}

// runsAScriptWord reports whether a command word handed on by a runner is an interpreter, a shell, a path or a script file.
func runsAScriptWord(word string) bool {
	w := strings.ToLower(word)
	if strings.Contains(w, "/") || computedName(w) {
		return true
	}
	base := interpreterName(w)
	if inlineInterpreters[base] || nestedShells[base] {
		return true
	}
	for _, suffix := range scriptSuffixes {
		if strings.HasSuffix(w, suffix) {
			return true
		}
	}
	return false
}

// xargsFeedsAShell reports whether xargs runs a shell or an interpreter with a replacement string (`-I{}`, `-i`, `--replace`): the code it
// runs is each line of its input, which the line never shows.
func xargsFeedsAShell(name string, args []string) bool {
	if name != "xargs" {
		return false
	}
	replaces := false
	for _, raw := range args {
		a := removeQuotes(raw)
		if a == "-i" || strings.HasPrefix(a, "-I") || strings.HasPrefix(a, "--replace") || strings.HasPrefix(a, "-i") && len(a) > 2 && !strings.Contains(a, " ") {
			replaces = true
			continue
		}
		if replaces && !strings.HasPrefix(a, "-") {
			base := interpreterName(strings.ToLower(commandWord(a)))
			if inlineInterpreters[base] || nestedShells[base] {
				return true
			}
		}
	}
	return false
}
