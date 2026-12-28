package shell

import "strings"

// sudoValueFlags are sudo's own options that take a value, and sudoSwitches its own options
// that take none — known well enough that sudo does not have to fall back to the generic
// "hand back every word" treatment the way a wrapper with unknown arity does. `-u user` and
// `-g group` choose who or what group the command runs as, `-p prompt`, `-C num`, `-D dir`, `-R dir`, `-r role`,
// `-T timeout`, `-t type` and `-U user` take the word after them, and `-S` reads the password from stdin; the rest only change how sudo
// itself behaves, never which word is the command. Read as a value, `prompt` in `sudo -p prompt $SHELL -c '…'` is not the command, and `-S` in
// `sudo -u "$u" -S ls` is not an `env -S`.
var sudoValueFlags = map[string]bool{
	"-u": true, "--user": true, "-g": true, "--group": true, "-p": true, "--prompt": true, "-C": true, "--close-from": true, "-D": true, "--chdir": true,
	"-h": true, "--host": true, "-R": true, "--chroot": true, "-r": true, "--role": true, "-T": true, "--command-timeout": true, "-t": true, "--type": true, "-U": true, "--other-user": true,
}
var sudoSwitches = map[string]bool{
	"-E": true, "--preserve-env": true, "-H": true, "--set-home": true,
	"-n": true, "--non-interactive": true, "-i": true, "-s": true, "-b": true,
	"-k": true, "-v": true, "-S": true, "--stdin": true, "-A": true, "--askpass": true, "-B": true, "--bell": true, "-P": true, "--preserve-groups": true,
}

// peelSudo consumes sudo's own recognised options from the front of its argument list and
// returns what is left — the real command, resolvable the ordinary way — plus whether every
// option it passed was one of the two lists above. A flag neither list knows stops the peel
// rather than guessing how many words it consumes: the caller then falls back to the same
// per-word scan every other wrapper with unreadable arity already gets.
func peelSudo(args []string) ([]string, bool) {
	for len(args) > 0 {
		arg := args[0]
		if arg == "--" {
			return args[1:], true
		}
		if !strings.HasPrefix(arg, "-") {
			return args, true
		}
		if sudoValueFlags[arg] {
			if len(args) < 2 {
				return nil, false
			}
			args = args[2:]
			continue
		}
		if sudoSwitches[arg] {
			args = args[1:]
			continue
		}
		return nil, false
	}
	return args, true
}
