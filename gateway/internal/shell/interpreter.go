package shell

import "strings"

// inlineInterpreters take source on the command line. `python3 -c "..."` can do anything a
// program can, so it is irreversible whatever the source says. A script file, stdin or a
// module runner handed to one is the same fact under another spelling, and IsIrreversible
// treats both alike (takesInlineSource for source on the line; describesItself and
// interpreterDescribesItself to tell a version query from a program).
var inlineInterpreters = map[string]bool{
	"python": true, "python3": true, "node": true, "ruby": true, "perl": true,
	"php": true, "osascript": true, "deno": true, "bun": true,
}

var inlineSourceFlags = map[string]bool{"-c": true, "-e": true, "--eval": true, "--command": true}

// inlineSourceLetters is the SHORT flag each interpreter takes its source on, as a letter.
// POSIX short options cluster, so `python3 -Ic 'code'` passes source on the command line
// with no argument equal to `-c` (`-uc`, `-Sc`, `-Bc` and `-Ec` run too; `perl -ne` and
// `perl -pe` are the same shape). Per interpreter, not one shared set, because the letters
// differ: `php` takes `-r`, `node` also answers to `-p`, and a common set would pause
// `python3 -p`, a false pause that misreports what was found.
var inlineSourceLetters = map[string]string{
	"python": "c", "python3": "c",
	"node": "ep", "bun": "ep", "deno": "ep",
	"ruby": "e", "perl": "e", "osascript": "e",
	"php": "r",
}

// inlineSourceWords is the LONG spelling, including words that are subcommands rather than
// flags (`deno eval`), which a flag map alone would not catch.
var inlineSourceWords = map[string]bool{
	"--eval": true, "--command": true, "--print": true, "eval": true,
}

// takesInlineSource reports whether an interpreter was handed source on its command line.
func takesInlineSource(name string, args []string) bool {
	if !inlineInterpreters[name] {
		return false
	}
	letters := inlineSourceLetters[name]
	for _, raw := range args {
		// As the shell hands it over: `python '-c' …` and `node --eval=…` take source on the line too.
		a := removeQuotes(raw)
		if inlineSourceFlags[a] || inlineSourceWords[a] {
			return true
		}
		if eq := strings.Index(a, "="); eq > 0 && (inlineSourceFlags[a[:eq]] || inlineSourceWords[a[:eq]]) {
			return true
		}
		// A single-dash argument is a cluster of short flags and the source flag may sit anywhere
		// inside it; a double dash is a long option, answered above.
		if len(a) > 1 && a[0] == '-' && a[1] != '-' && letters != "" &&
			strings.ContainsAny(a[1:], letters) {
			return true
		}
	}
	return false
}

// describesItself reports whether an interpreter's arguments ask it to print what it is
// rather than to run anything: `bash --version`, `zsh --help`.
//
// False on an empty argument list, which is the load-bearing half: a bare `bash` at the end
// of a pipe reads its program from stdin, and stdin is not on the line.
func describesItself(args []string) bool {
	asked := false
	for _, arg := range args {
		switch strings.ToLower(strings.Trim(arg, `"'`)) {
		case "--version", "-version", "--help":
			asked = true
		default:
			return false
		}
	}
	return asked
}

// interpreterDescribesItself is describesItself plus Python's `-V`, which cannot join the
// shared function: it prints the version and exits only when capitalised exactly that way.
// Lowercase `-v` is a verbose-imports trace, and `bash -v` still RUNS the script, echoing
// each line, so folding `-v` into the case-insensitive check would take a trace flag for a
// version query. The one safe letter is matched here, case-sensitively, for interpreters
// only.
func interpreterDescribesItself(args []string) bool {
	asked := false
	for _, arg := range args {
		if arg == "-V" {
			asked = true
			continue
		}
		switch strings.ToLower(strings.Trim(arg, `"'`)) {
		case "--version", "-version", "--help":
			asked = true
		default:
			return false
		}
	}
	return asked
}
