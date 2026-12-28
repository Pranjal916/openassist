package shell

import (
	"regexp"
	"slices"
	"strings"
)

// RUNNING THE WORKSPACE'S CODE. A test runner, a package script, an interpreter handed a file or a module, a program named by a path, and an
// install that builds or runs scripts all run code from the files in the workspace rather than code the line shows. After `fetch_source`
// those files are a stranger's, and the policy asks once per run before such a line runs (policy/fetched.go). This reader names the
// program; it is not a wall. The wall is the runner: no network, no credential, nothing of the owner's but the workspace.

// projectTools run the code of the project in front of them whatever their arguments.
var projectTools = map[string]bool{
	"pytest": true, "py.test": true, "tox": true, "nox": true, "make": true, "npx": true, "jest": true, "mocha": true,
	"vitest": true, "yarn": true, "pnpm": true,
}

// npmRuns are npm's subcommands that run a package's scripts or a package's binary; npmInstalls run install scripts unless told not to.
var (
	npmRuns = map[string]bool{"test": true, "t": true, "tst": true, "run": true, "run-script": true, "rum": true, "urn": true,
		"start": true, "stop": true, "restart": true, "exec": true, "x": true, "rebuild": true, "rb": true, "install-test": true, "it": true}
	npmInstalls = map[string]bool{"install": true, "i": true, "in": true, "ins": true, "inst": true, "insta": true, "instal": true,
		"isnt": true, "isnta": true, "isntal": true, "isntall": true, "add": true, "ci": true, "clean-install": true, "update": true,
		"up": true, "upgrade": true}
)

// lineHelpers may stand beside a project's command in a line run under the owner's yes: they read, filter or move the shell.
var lineHelpers = map[string]bool{"cd": true, "tail": true, "head": true, "grep": true, "wc": true, "ls": true, "echo": true, "true": true}

// RunsWorkspaceCode reports whether any command of the line runs code from the files in the workspace, and names the first such program.
// A line the parser cannot read is not answered here (false): the hold already stops it.
func RunsWorkspaceCode(cmd string) (string, bool) {
	segments, why := readSegments(cmd, 0)
	if why != "" {
		return "", false
	}
	for _, segment := range segments {
		if name, runs := segmentRunsCode(segment); runs {
			return name, true
		}
	}
	return "", false
}

// OnlyRunsWorkspaceCode reports whether the line is the owner's yes and nothing more: every command either runs the workspace's code
// (RunsWorkspaceCode) or is a helper (`cd`, `tail`, …), every word is literal, nothing is written by a redirection, no environment change
// alters which code runs, and no command is one `patterns` stops. Such a line is admitted on the run's grant; any other is the hold's to read.
func OnlyRunsWorkspaceCode(cmd string, patterns []string) bool {
	return onlyRunsWorkspaceCode(cmd, patterns, false)
}

// OnlyRunsWorkspaceCodeMakingFolders is OnlyRunsWorkspaceCode with `mkdir` beside the code (only `-p` or `-v`, literal operands). It says
// nothing of where the folders land: the caller admits the line only when every write it places is in the workspace.
func OnlyRunsWorkspaceCodeMakingFolders(cmd string, patterns []string) bool {
	return onlyRunsWorkspaceCode(cmd, patterns, true)
}

func onlyRunsWorkspaceCode(cmd string, patterns []string, folders bool) bool {
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) == 0 {
		return false
	}
	parsed := parseBashPatterns(patterns)
	runs := false
	for _, segment := range segments {
		if len(segment.writeTargets()) > 0 || changesDangerousEnv(segment) || callsALineFunction(segment) {
			return false
		}
		for _, w := range segment.words {
			if !literalWord(w) {
				return false
			}
		}
		name, args, _ := commandOf(segment)
		name = interpreterName(strings.ToLower(name))
		if name == "" || name == wrapperUnresolved || computedName(name) || sourcingBuiltins[name] || takesInlineSource(name, args) ||
			!launcherAdmitted(name, args, parsed) {
			return false
		}
		if parsed.names(name, args) {
			return false
		}
		if (inlineInterpreters[name] || nestedShells[name]) && !interpreterRunsWorkspaceFile(name, args) && !describesItself(args) &&
			!venvPip(segment, name, args) {
			return false
		}
		if name == "make" && makeReadsLineOrStdin(args) {
			return false
		}
		if path, _, isPath := commandOf(segment); isPath && !workspacePath(strings.ToLower(path)) {
			return false // `/usr/bin/awk` is no file of the workspace
		}
		if _, code := segmentRunsCode(segment); code {
			runs = true
			continue
		}
		if !lineHelpers[name] && !packageQuery(name, args) && !(folders && makesFolders(name, args)) {
			return false
		}
	}
	return runs
}

// venvPip reports whether the segment is a workspace venv's python running its own pip (`.venv/bin/python -m pip install .`): the same
// program as `.venv/bin/pip`, which runs on the grant as any program of the workspace does. Never the system's python.
func venvPip(segment *segment, name string, args []string) bool {
	path, _, isPath := commandOf(segment)
	return isPath && inlineInterpreters[name] && workspacePath(strings.ToLower(path)) && len(args) > 1 &&
		removeQuotes(args[0]) == "-m" && removeQuotes(args[1]) == "pip"
}

// makesFolders reports whether a command is `mkdir` with no option but `-p`, `--parents`, `-v` or `--verbose`, and at least one folder.
func makesFolders(name string, args []string) bool {
	folders := 0
	for _, raw := range args {
		switch a := removeQuotes(raw); {
		case a == "-p" || a == "--parents" || a == "-v" || a == "--verbose" || a == "-pv" || a == "-vp":
		case a == "" || strings.HasPrefix(a, "-"):
			return false
		default:
			folders++
		}
	}
	return name == "mkdir" && folders > 0
}

// packageQuery reports whether pip or `uv pip` only lists what is installed, or installs wheels without building anything (pipBuilds):
// beside the fetched code under the owner's yes, as offline and as harmless as `ls`.
func packageQuery(name string, args []string) bool {
	sub := positionals(name, args, 3)
	if name == "uv" && len(sub) > 0 && sub[0] == "pip" {
		sub = sub[1:]
	} else if name != "pip" && name != "pip3" {
		return false
	}
	return len(sub) > 0 && (pipQueries[sub[0]] || sub[0] == "install" && !pipBuilds(args))
}

var pipQueries = map[string]bool{"list": true, "show": true, "freeze": true, "check": true}

// uvRunsNothing are uv's subcommands that neither build nor run a project's code (`run`, `sync`, `lock`, `add` and `tree` may build an
// sdist); "" is `uv` alone or asked its version.
var uvRunsNothing = map[string]bool{"": true, "venv": true, "cache": true, "self": true, "help": true, "python": true, "init": true,
	"publish": true, "auth": true, "generate-shell-completion": true}

// uvValuedGlobals are uv's options that take the next word as their value before the subcommand (`uv --python 3.12 pip install …`).
var uvValuedGlobals = map[string]bool{"--python": true, "-p": true, "--directory": true, "--project": true, "--cache-dir": true,
	"--config-file": true, "--color": true, "--python-preference": true, "--allow-insecure-host": true}

// segmentRunsCode is RunsWorkspaceCode for one command.
func segmentRunsCode(segment *segment) (string, bool) {
	name, args, isPath := commandOf(segment)
	if name == "" {
		return "", false
	}
	if isPath {
		return name, true // `.venv/bin/pytest`, `./run_tests.sh`: a file the workspace holds
	}
	name = interpreterName(strings.ToLower(name))
	if name == wrapperUnresolved {
		for _, a := range args {
			if projectTools[strings.ToLower(commandWord(removeQuotes(a)))] {
				return name, true
			}
		}
		return "", false
	}
	sub := positionals(name, args, 2)
	first := ""
	if len(sub) > 0 {
		first = sub[0]
	}
	switch {
	case projectTools[name]:
		return name, !describesItself(args)
	case name == "npm":
		if npmRuns[first] || npmInstalls[first] && !hasWord(args, "--ignore-scripts") {
			return name, true
		}
	case name == "pip" || name == "pip3":
		return name, first == "wheel" || first == "install" && pipBuilds(args)
	case name == "uv":
		switch first {
		case "run", "sync", "build":
			return name, true
		case "tool":
			return name, len(sub) > 1 && sub[1] == "run"
		case "pip":
			return name, len(sub) > 1 && sub[1] == "install" && pipBuilds(args)
		}
		return name, !uvRunsNothing[first] // a subcommand this reader does not know, or a global option's value read as one, may build
	case name == "uvx":
		return name, !describesItself(args)
	case name == "go":
		return name, first == "test" || first == "run" || first == "generate"
	case name == "cargo":
		return name, first == "test" || first == "run" || first == "build" || first == "bench"
	case inlineInterpreters[name] || nestedShells[name]:
		// An interpreter or a shell handed a file or a module runs it; one handed its source on the line (`-c`) runs what the line
		// shows, which the hold reads, and one asked its version runs nothing. `python -m pip install …` is pip's question.
		if takesInlineSource(name, args) || describesItself(args) || len(args) == 0 {
			return "", false
		}
		if len(args) > 2 && removeQuotes(args[0]) == "-m" && removeQuotes(args[1]) == "pip" {
			rest := args[2:]
			if len(rest) > 0 && removeQuotes(rest[0]) == "install" {
				return "pip", pipBuilds(rest)
			}
			return "pip", len(rest) > 0 && removeQuotes(rest[0]) == "wheel"
		}
		return name, true
	}
	return "", false
}

// pipBuilds reports whether a pip or `uv pip` install may build or run a project's own code rather than unpack wheels. It is an
// allowlist: an install is wheel-only when it refuses every sdist (`--only-binary :all:`), names each package by a bare `name[==version]`
// or a `.whl` file, and passes only options pipSwitches and pipValueFlags know. Any other word builds: a path, a URL (`git+https:`,
// `file:`), an archive, an editable install, a requirements or constraints file, `--no-binary`, `--python` other than a version, an option this reader does not know. Without
// `--only-binary :all:` a bare name may resolve to an sdist in a find-links folder, and a fetched repo's `<repo>-<version>.tar.gz` is one.
func pipBuilds(args []string) bool {
	verb, wheelsOnly := false, false
	for i := 0; i < len(args); i++ {
		a := removeQuotes(args[i])
		flag, value, inline := strings.Cut(a, "=")
		if pipValueFlags[flag] && !inline {
			if i++; i >= len(args) {
				return true
			}
			value = removeQuotes(args[i])
		}
		switch {
		case !verb && (a == "pip" || a == "install"):
			verb = a == "install"
		case flag == "--only-binary":
			wheelsOnly = value == ":all:"
		case (flag == "--python" || flag == "-p") && !pythonVersion.MatchString(value):
			return true // a path or a venv's root (`.venv`) may be the workspace's own interpreter, and pip runs it
		case pipValueFlags[flag] || pipSwitches[a]:
		case strings.HasPrefix(a, "-") || !pipRequirement.MatchString(a) || archiveName(a):
			return true
		}
	}
	return !wheelsOnly
}

// pythonVersion is the only `--python` value read as no file: a version, perhaps with its implementation (`3.12`, `cpython@3.12`).
var pythonVersion = regexp.MustCompile(`^(?:(?:cpython|pypy|graalpy)[@-]?)?3(?:\.[0-9]+){0,2}$`)

// pipRequirement is a bare `name[extras][==version]`, or a `.whl` file named by a plain path.
var pipRequirement = regexp.MustCompile(`^(?:[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:\[[A-Za-z0-9._,-]*\])?(?:==[A-Za-z0-9.+!*-]+)?|[A-Za-z0-9._/+-]+\.whl)$`)

// archiveName reports whether a word pip would read as an sdist file rather than a name: pip's ARCHIVE_EXTENSIONS but `.whl`.
func archiveName(word string) bool {
	lower := strings.ToLower(word)
	for _, suffix := range []string{".tar.gz", ".tgz", ".tar.bz2", ".tbz", ".tar.xz", ".txz", ".tar.lz", ".tlz", ".tar.lzma", ".tar", ".zip"} {
		if strings.HasSuffix(lower, suffix) {
			return true
		}
	}
	return false
}

// pipValueFlags are pip's and `uv pip`'s options that take the next word as their value. Not `-c`: a constraints file may hold a direct
// reference (`foo @ file:///…`), which pip builds.
var pipValueFlags = map[string]bool{"-f": true, "--find-links": true, "-t": true, "--target": true, "--prefix": true, "--root": true,
	"-i": true, "--index-url": true, "--extra-index-url": true, "--cache-dir": true, "--python": true,
	"-p": true, "--platform": true, "--python-version": true, "--only-binary": true}

// pipSwitches are pip's and `uv pip`'s options without a value that change nothing about what is built.
var pipSwitches = map[string]bool{"-q": true, "--quiet": true, "-v": true, "--verbose": true, "-U": true, "--upgrade": true,
	"--no-index": true, "--offline": true, "--no-deps": true, "--user": true, "--system": true, "--force-reinstall": true,
	"--reinstall": true, "-I": true, "--ignore-installed": true, "--pre": true, "--no-cache-dir": true, "--no-cache": true,
	"--disable-pip-version-check": true, "--no-warn-script-location": true, "--break-system-packages": true, "--prefer-binary": true,
	"--require-hashes": true, "--dry-run": true}

func hasWord(args []string, word string) bool {
	for _, a := range args {
		if removeQuotes(a) == word {
			return true
		}
	}
	return false
}

// launchers hand the rest of their line on to another program: `uv run`, `uvx`, `npx`, `npm exec`, `pnpm dlx`, `yarn node`.
var launchers = map[string]bool{"uv": true, "uvx": true, "npx": true, "npm": true, "pnpm": true, "yarn": true}

// npxSwitches and npxValueFlags are the npx / `npm exec` options read; any other option is not, and the line asks.
var (
	npxSwitches   = map[string]bool{"-y": true, "--yes": true, "--no": true, "--offline": true, "-q": true, "--quiet": true, "--": true}
	npxValueFlags = map[string]bool{"-p": true, "--package": true}
	// yarnScripts are yarn's and pnpm's subcommands that run the project's own scripts or install from its files.
	yarnScripts = map[string]bool{"test": true, "install": true, "i": true, "build": true, "start": true}
)

// launcherAdmitted reports whether a launcher's line may ride the fetched-code grant. It is an allowlist: what the
// launcher hands on must itself be the workspace's code (a project tool, a file of the workspace, an interpreter handed a file or
// `-m <module>` other than pip) and must be no command `patterns` stops. Inline source, stdin, a nested launcher, an option this reader
// does not know, a word with a space in it (npx runs its operand through `sh -c`) and any other program ask.
func launcherAdmitted(name string, args []string, patterns bashPatterns) bool {
	words, launches, readable := launcherDelegate(name, args)
	if !launches {
		return true
	}
	if !readable || len(words) == 0 {
		return false
	}
	return delegateIsWorkspaceCode(words, patterns, bareNameIsFile(name, args))
}

// bareNameIsFile reports whether a launcher reads a bare operand such as `evil.py` as a file of the workspace. Only `uv run` does:
// to uvx, `uv tool run`, npx, `npm exec` and `pnpm`/`yarn` `dlx`/`exec` a bare name is a package or a binary, so there a file must be
// named by a path.
func bareNameIsFile(name string, args []string) bool {
	return name == "uv" && len(args) > 0 && removeQuotes(args[0]) == "run"
}

// launcherDelegate names the command a launcher hands on. launches is false for a line that hands nothing on (`uv sync`, `npm test`);
// readable is false when the launcher's options could not be read.
func launcherDelegate(name string, args []string) (words []string, launches bool, readable bool) {
	plain := make([]string, len(args))
	for i, a := range args {
		plain[i] = removeQuotes(a)
	}
	switch name {
	case "uv":
		switch {
		case len(plain) > 0 && plain[0] == "run":
			return uvDelegate(plain[1:])
		case len(plain) > 1 && plain[0] == "tool" && plain[1] == "run":
			return uvDelegate(plain[2:])
		}
		return nil, false, true
	case "uvx":
		return uvDelegate(plain)
	case "npx":
		return npxDelegate(plain)
	case "npm":
		if len(plain) > 0 && (plain[0] == "exec" || plain[0] == "x") {
			return npxDelegate(plain[1:])
		}
		for _, a := range plain {
			if a == "-c" || a == "--call" || strings.HasPrefix(a, "--call=") {
				return nil, true, false
			}
		}
		return nil, false, true
	case "pnpm", "yarn":
		sub := positionals(name, args, 1)
		if len(sub) == 0 || yarnScripts[sub[0]] {
			return nil, false, true
		}
		at := 0
		for at < len(plain) && strings.ToLower(plain[at]) != sub[0] {
			at++
		}
		switch sub[0] {
		case "exec", "dlx", "run":
			return npxDelegate(plain[at+1:])
		}
		return plain[at:], true, true // `yarn node -e …`, `pnpm jest`: the word is a program
	}
	return nil, false, true
}

// launcherLine is the command a launcher hands on, as a line of its own that every reader of the line reads as it reads `sh -c`'s:
// `uv run rm -rf build` destroys as `rm -rf build` does, and `npx cp a /etc/x` writes where `cp a /etc/x` does. uv's family runs its words as
// they stand, so they are kept as written (a `"$d"` is still computed); npx and `npm exec` hand their operand words to `sh -c`, so they are
// joined unquoted. A bare script name is a file only to `uv run` (bareNameIsFile), and reads as one (`./x.py`). False for a line that hands
// nothing on or whose launcher options could not be read.
func launcherLine(name string, args []string) (string, bool) {
	words, launches, readable := launcherDelegate(name, args)
	if !launches || !readable || len(words) == 0 || len(words) > len(args) {
		return "", false
	}
	start := len(args) - len(words)
	head := ""
	if words[0] == "python" && len(words) > 1 && words[1] == "-m" && removeQuotes(args[start]) != "python" {
		start, head = len(args)-(len(words)-2), "python -m " // `uv run -m mod`: uvDelegate names the interpreter itself
	}
	if name == "npx" || name == "npm" {
		return head + lineOf(args[start:]), true
	}
	rest := slices.Clone(args[start:])
	if head == "" && bareNameIsFile(name, args) && rest[0] == words[0] && !strings.Contains(rest[0], "/") && hasScriptSuffix(rest[0]) {
		rest[0] = "./" + rest[0]
	}
	return head + strings.Join(rest, " "), true
}

func hasScriptSuffix(word string) bool {
	lower := strings.ToLower(word)
	return slices.ContainsFunc(scriptSuffixes, func(suffix string) bool { return strings.HasSuffix(lower, suffix) })
}

func uvDelegate(rest []string) ([]string, bool, bool) {
	for i := 0; i < len(rest); i++ {
		a := rest[i]
		switch {
		case a == "--":
		case uvValueFlags[a]:
			i++
		case uvSwitches[a]:
		case strings.HasPrefix(a, "--") && strings.Contains(a, "=") && uvValueFlags[a[:strings.Index(a, "=")]]:
		case a == "-m" || a == "--module":
			return append([]string{"python"}, append([]string{"-m"}, rest[i+1:]...)...), true, true
		case strings.HasPrefix(a, "-"):
			return nil, true, false
		default:
			return rest[i:], true, true
		}
	}
	return nil, true, false
}

func npxDelegate(rest []string) ([]string, bool, bool) {
	for i := 0; i < len(rest); i++ {
		a := rest[i]
		switch {
		case npxSwitches[a]:
		case npxValueFlags[a]:
			i++
		case strings.HasPrefix(a, "--package="):
		case strings.HasPrefix(a, "-"):
			return nil, true, false // `-c`, `--call=…` and anything unread
		default:
			return rest[i:], true, true
		}
	}
	return nil, true, false
}

// delegateIsWorkspaceCode is the allowlist launcherAdmitted applies to the program a launcher hands on. bareFiles says whether the launcher
// reads a bare word with a script suffix as a file (bareNameIsFile).
func delegateIsWorkspaceCode(words []string, patterns bashPatterns, bareFiles bool) bool {
	head := words[0]
	if head == "" || strings.ContainsAny(head, " \t\n;|&") {
		return false
	}
	lower := strings.ToLower(head)
	base := interpreterName(commandWord(lower))
	rest := words[1:]
	if launchers[base] || patterns.names(base, rest) {
		return false
	}
	if inlineInterpreters[base] || nestedShells[base] {
		return interpreterRunsWorkspaceFile(base, rest)
	}
	if strings.Contains(lower, "/") {
		return workspacePath(lower) // a file of the workspace: `./run_tests.sh`, `.venv/bin/pytest`; never `/usr/bin/awk`
	}
	if base == "make" && makeReadsLineOrStdin(rest) {
		return false
	}
	for _, suffix := range scriptSuffixes {
		if strings.HasSuffix(lower, suffix) {
			return bareFiles
		}
	}
	return projectTools[base]
}

// grantModules are the modules `python -m` may run on the grant: test runners that run the workspace's tests. `timeit`, `code` and the
// like run source from the line or stdin, so a module is admitted by name, not by being other than pip.
var grantModules = map[string]bool{"pytest": true, "unittest": true, "tox": true, "nox": true, "py.test": true, "venv": true}

// interpreterRunsWorkspaceFile reports whether an interpreter's arguments hand it a file of the workspace or a named test module, rather
// than source on the line, stdin (no operand, `-`, `/dev/stdin`, `/proc/self/fd/0`) or a file outside the workspace. `-m venv` makes the
// workspace's own environment, whose scripts the grant then covers.
func interpreterRunsWorkspaceFile(base string, rest []string) bool {
	if len(rest) == 0 || takesInlineSource(base, rest) {
		return false
	}
	first := removeQuotes(rest[0])
	if first == "-m" || first == "--module" {
		return len(rest) > 1 && grantModules[strings.ToLower(removeQuotes(rest[1]))]
	}
	return !strings.HasPrefix(first, "-") && first != "" && workspacePath(strings.ToLower(first))
}

// workspacePath reports whether a path names a file under the working folder: relative, not a device, not the home folder.
func workspacePath(p string) bool {
	return p != "" && !strings.HasPrefix(p, "/") && !strings.HasPrefix(p, "~") && !strings.HasPrefix(p, "$") && p != "-"
}

// makeReadsLineOrStdin reports whether make is handed its rules from the line or another file than the workspace's makefile.
func makeReadsLineOrStdin(args []string) bool {
	for _, raw := range args {
		a := removeQuotes(raw)
		if a == "-f" || a == "--file" || a == "--makefile" || a == "-E" || strings.HasPrefix(a, "--eval") ||
			strings.HasPrefix(a, "--file=") || strings.HasPrefix(a, "--makefile=") ||
			(len(a) > 1 && a[0] == '-' && a[1] != '-' && strings.ContainsAny(a[1:], "fE")) { // `-sf /dev/stdin`: a cluster of short flags
			return true
		}
	}
	return false
}
