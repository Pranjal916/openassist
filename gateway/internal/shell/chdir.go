package shell

import (
	"strings"
)

// directoryChangers are the commands that move the shell, or run their command in another directory or another root whatever their options say, so that a relative destination after one is
// no longer relative to the call's cwd: `chroot` and `fakechroot` change the root, `nsenter`, `bwrap` and `proot` run in another mount namespace or root, and `systemd-run` runs the unit in `/`
// (or the user's home) unless told otherwise. A word is matched by the name the shell runs (commandWord), so `/usr/sbin/chroot`, `"chroot"` and `\chroot` are chroot.
var directoryChangers = map[string]bool{
	"cd": true, "pushd": true, "popd": true, "chdir": true,
	"chroot": true, "fakechroot": true, "nsenter": true, "bwrap": true, "proot": true, "systemd-run": true,
}

// legacyDirectoryLetters are the directory options read wherever they stand after the word (`env -C`, `sudo -D`, `patch -d`, a long name by any abbreviation), which over-reads on
// purpose (sudo's `-C` is a file descriptor, `env FOO=1 make -C d`): the cost is a destination that asks. wrapperSpecs read the same wrappers exactly as well; this reading only adds.
var legacyDirectoryLetters = map[string]struct {
	short string
	long  []string
}{
	"env":   {"C", []string{"--chdir"}},
	"sudo":  {"CD", []string{"--chdir", "--login"}},
	"patch": {"d", []string{"--directory"}},
}

// wrapperSpec is a wrapper's own options as getopt reads them: short letters that take nothing, that take a word (glued, or the next word), and those of either that move the program it runs
// (a directory, a root, a login shell in the user's home); long names (any unique abbreviation) with what each does. permute: GNU getopt reads options after an operand too (`su root -l`);
// dashLogin: a bare `-` is a login (`su -`). An option not in the spec, or one the line builds (`sudo $OPTS`, `-$X`), may be one that moves the program, so it counts as one: unknown asks.
type wrapperSpec struct {
	switches, valued, moves string
	long                    map[string]longOpt
	permute, dashLogin      bool
}

// longOpt is what a long option does: valued, it takes a word (after `=`, or the next word); optional, it takes one only after `=`; moves, it moves the program.
type longOpt struct{ valued, optional, moves bool }

var (
	switchOpt   = longOpt{}
	valuedOpt   = longOpt{valued: true}
	optionalOpt = longOpt{optional: true}
	movesOpt    = longOpt{valued: true, moves: true}
)

// suLong is what su and runuser share (util-linux).
var suLong = map[string]longOpt{
	"--command": valuedOpt, "--session-command": valuedOpt, "--fast": switchOpt, "--group": valuedOpt, "--supp-group": valuedOpt, "--login": {moves: true},
	"--preserve-environment": switchOpt, "--pty": switchOpt, "--shell": valuedOpt, "--whitelist-environment": valuedOpt, "--help": switchOpt, "--version": switchOpt,
}

// wrapperSpecs are the wrappers that can run their command somewhere other than the call's cwd, by the name the shell runs. The wrappers that always do (chroot, nsenter, bwrap, proot,
// systemd-run) are directoryChangers and need no spec.
var wrapperSpecs = map[string]wrapperSpec{
	"env": {switches: "i0v", valued: "uCSPa", moves: "C", long: map[string]longOpt{
		"--ignore-environment": switchOpt, "--null": switchOpt, "--unset": valuedOpt, "--chdir": movesOpt, "--split-string": valuedOpt, "--debug": switchOpt, "--argv0": valuedOpt,
		"--block-signal": optionalOpt, "--default-signal": optionalOpt, "--ignore-signal": optionalOpt, "--list-signal-handling": switchOpt, "--help": switchOpt, "--version": switchOpt}},
	// `-h host` runs on a host (sudo -h alone is help, and with a value it is no switch): read as a switch, the host would be taken for the command.
	"sudo": {switches: "AbBEeHiKklNnPSsVv", valued: "CDghpRrTtUu", moves: "DRi", long: map[string]longOpt{
		"--askpass": switchOpt, "--background": switchOpt, "--bell": switchOpt, "--close-from": valuedOpt, "--chdir": movesOpt, "--preserve-env": optionalOpt, "--edit": switchOpt,
		"--group": valuedOpt, "--set-home": switchOpt, "--help": switchOpt, "--host": valuedOpt, "--login": {moves: true}, "--remove-timestamp": switchOpt, "--reset-timestamp": switchOpt,
		"--list": switchOpt, "--non-interactive": switchOpt, "--preserve-groups": switchOpt, "--prompt": valuedOpt, "--chroot": movesOpt, "--role": valuedOpt, "--stdin": switchOpt,
		"--shell": switchOpt, "--type": valuedOpt, "--command-timeout": valuedOpt, "--other-user": valuedOpt, "--user": valuedOpt, "--version": switchOpt, "--validate": switchOpt}},
	// runit's chpst: `-/ ROOT` changes the root and `-C DIR` the directory before the command runs; it reads its options with its own getopt, which stops at the first operand.
	"chpst":   {switches: "vP012", valued: "uUbelLmdofprtcn", moves: "/C"},
	"su":      {switches: "flmpP", valued: "cCgGsw", moves: "l", long: suLong, permute: true, dashLogin: true},
	"runuser": {switches: "flmpP", valued: "cCgGswu", moves: "l", long: mergeLong(suLong, map[string]longOpt{"--user": valuedOpt}), permute: true, dashLogin: true},
	"unshare": {switches: "fhVmuinpCTUrc", valued: "RwSG", moves: "Rw", long: map[string]longOpt{
		"--mount": optionalOpt, "--uts": optionalOpt, "--ipc": optionalOpt, "--net": optionalOpt, "--pid": optionalOpt, "--user": optionalOpt, "--cgroup": optionalOpt, "--time": optionalOpt,
		"--fork": switchOpt, "--kill-child": optionalOpt, "--mount-proc": optionalOpt, "--map-root-user": switchOpt, "--map-current-user": switchOpt, "--map-user": valuedOpt,
		"--map-group": valuedOpt, "--map-users": valuedOpt, "--map-groups": valuedOpt, "--map-auto": switchOpt, "--propagation": valuedOpt, "--setgroups": valuedOpt, "--keep-caps": switchOpt,
		"--setuid": valuedOpt, "--setgid": valuedOpt, "--monotonic": valuedOpt, "--boottime": valuedOpt, "--root": movesOpt, "--wd": movesOpt, "--help": switchOpt, "--version": switchOpt}},
	"firejail": {long: map[string]longOpt{
		"--quiet": switchOpt, "--noprofile": switchOpt, "--net": optionalOpt, "--nonewprivs": switchOpt, "--nosound": switchOpt, "--novideo": switchOpt, "--noroot": switchOpt,
		"--seccomp": optionalOpt, "--caps.drop": optionalOpt, "--private": {optional: true, moves: true}, "--private-cwd": {optional: true, moves: true},
		"--chroot": {optional: true, moves: true}, "--bind": {optional: true, moves: true}}},
	"parallel": {switches: "kv", valued: "jN", long: map[string]longOpt{
		"--jobs": valuedOpt, "--keep-order": switchOpt, "--wd": movesOpt, "--workdir": movesOpt, "--halt": valuedOpt, "--bar": switchOpt, "--progress": switchOpt, "--verbose": switchOpt,
		"--tag": switchOpt, "--line-buffer": switchOpt, "--group": switchOpt, "--ungroup": switchOpt, "--null": switchOpt, "--max-args": valuedOpt, "--timeout": valuedOpt, "--retries": valuedOpt}},
}

func mergeLong(a, b map[string]longOpt) map[string]longOpt {
	m := map[string]longOpt{}
	for k, v := range a {
		m[k] = v
	}
	for k, v := range b {
		m[k] = v
	}
	return m
}

// changesDirectory reports whether anything on the line may run in another directory than the call's cwd: a directoryChangers word (`builtin cd`, `command cd`, a subshell and a `-c` string
// included, since the segments are every command of the line in any nesting), a wrapper whose options (wrapperSpecs) move the program it runs or are not all known, or a directory option read
// the legacy way. Whether it comes before or after a write on the line is not asked, because a function, a loop or a background job runs out of the order it is written in. It over-reads on
// purpose (a word `cd` that is an argument, `env -C` after the command it runs): the cost is a destination that asks, and the alternative is a write the rails measured against the wrong directory.
func changesDirectory(segments []*segment) bool {
	for _, seg := range segments {
		for i, word := range seg.words {
			// By the name the shell runs, a path into a system program directory included (`/usr/sbin/chroot`); a word with any other path is no such command (`cp a /workspace/cd`),
			// and as a command it is a program the line may have written, which pauses on its own (isUnreadableProgramPath).
			bare := strings.TrimPrefix(removeQuotes(word), `\`)
			if isUnreadableProgramPath(bare) {
				continue
			}
			name := strings.ToLower(commandWord(bare))
			if directoryChangers[name] {
				return true
			}
			after := seg.words[i+1:]
			if spec, ok := wrapperSpecs[name]; ok && wrapperMoves(spec, after) {
				return true
			}
			if legacy, ok := legacyDirectoryLetters[name]; ok {
				for _, opt := range after {
					if movesTheProgram(removeQuotes(opt), legacy.short, legacy.long) {
						return true
					}
				}
			}
		}
	}
	return false
}

// wrapperMoves reads a wrapper's options by its spec and reports whether one moves the program it runs, or may: an option the spec does not name, or one the line builds.
func wrapperMoves(spec wrapperSpec, words []string) bool {
	for k := 0; k < len(words); k++ {
		text, computed := literalHead(words[k])
		switch {
		case computed && (text == "" || text[0] == '-'):
			return true
		case text == "--":
			return false
		case text == "-":
			if spec.dashLogin {
				return true
			}
			if !spec.permute {
				return false
			}
		case !strings.HasPrefix(text, "-"):
			if !spec.permute {
				return false
			}
		case strings.HasPrefix(text, "--"):
			name, _, glued := strings.Cut(text, "=")
			opt, ok := spec.long[name]
			if !ok {
				opt, ok = uniqueLong(spec.long, name)
			}
			if !ok || opt.moves {
				return true
			}
			if opt.valued && !glued {
				k++
			}
		default:
			for at := 1; at < len(text); at++ {
				c := text[at]
				if strings.IndexByte(spec.moves, c) >= 0 {
					return true
				}
				if strings.IndexByte(spec.valued, c) >= 0 {
					if at == len(text)-1 {
						k++
					}
					break
				}
				if strings.IndexByte(spec.switches, c) < 0 {
					return true
				}
			}
		}
	}
	return false
}

// uniqueLong is the long option an abbreviation names, as getopt_long takes it: the one name it is a prefix of.
func uniqueLong(long map[string]longOpt, given string) (longOpt, bool) {
	var found longOpt
	n := 0
	for name, opt := range long {
		if len(given) > 2 && strings.HasPrefix(name, given) {
			found = opt
			n++
		}
	}
	return found, n == 1
}

// movesTheProgram reports whether a wrapper's option may be one that changes the directory it runs in: one of the short letters, alone or bundled or glued to its value, or a long name
// or any abbreviation of it, with or without a value (`--wd`, `--working-dir=D`).
func movesTheProgram(opt, short string, long []string) bool {
	if strings.HasPrefix(opt, "--") {
		given, _, _ := strings.Cut(opt, "=")
		for _, name := range long {
			if len(given) > 2 && (strings.HasPrefix(name, given) || strings.HasPrefix(given, name)) {
				return true
			}
		}
		return false
	}
	return short != "" && strings.HasPrefix(opt, "-") && strings.ContainsAny(opt, short)
}
