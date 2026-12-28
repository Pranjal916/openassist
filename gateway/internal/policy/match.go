package policy

import (
	"strings"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/shell"
)

// The two lists fail in opposite directions. An allow list is a ceiling: a command line is
// admitted only if every command in it is, so `Bash(git *)` must not admit
// `git status; rm -rf /`. A deny list is a floor: one command matching is enough, so a leading
// space, `sudo`, an `sh -c` wrapper or the spelling `bash` must not walk past `Bash(rm *)`.
type matchSense int

const (
	admits  matchSense = iota // a ceiling: every command must match
	refuses                   // a floor: any command matching is enough
)

func matchAny(patterns []string, sense matchSense, c ToolCall, fx []v1.Effect) bool {
	for _, pat := range patterns {
		if matchPattern(pat, sense, c, fx) {
			return true
		}
	}
	return false
}

// matchPattern reports whether one pattern answers for one call. The forms are a bare `*` for
// any tool, a tool name for that tool exactly, a trailing `*` for a prefix on the tool name,
// and `Bash(git *)` for that tool with a command whose resolved name and arguments begin
// "git ". The scoped form names a shell, so it covers every spelling of one (`internal/shell`
// owns the list): `bash`, `sh` and `run_command` alike.
func matchPattern(pattern string, sense matchSense, c ToolCall, fx []v1.Effect) bool {
	if pattern == "*" {
		return true
	}

	if i := strings.IndexByte(pattern, '('); i >= 0 && strings.HasSuffix(pattern, ")") {
		return matchScoped(pattern[:i], pattern[i+1:len(pattern)-1], sense, c, fx)
	}

	if prefix, wild := strings.CutSuffix(pattern, "*"); wild {
		return strings.HasPrefix(c.Tool, prefix)
	}

	// A bare deny naming a shell refuses every spelling of one, as the scoped form does. Admits
	// stay exact: a floor that catches more is doing its job, a ceiling that admits more has a
	// hole.
	if sense == refuses && shell.IsTool(pattern) {
		return shell.IsTool(c.Tool)
	}
	return pattern == c.Tool
}

func matchScoped(toolPart, argPattern string, sense matchSense, c ToolCall, fx []v1.Effect) bool {
	if shell.IsTool(toolPart) {
		if !shell.IsTool(c.Tool) {
			return false
		}
	} else if toolPart != c.Tool {
		return false
	}

	line, ok := commandLine(fx)
	if !ok {
		return false
	}

	// A line this parser could not read matches neither list. A ceiling cannot admit what it
	// cannot see; a floor catching everything unreadable would refuse a python call as "on the
	// deny list", a true decision with a false reason. Unreadability has its own rule, one
	// question later.
	commands, resolved := shell.Commands(line)

	if sense == admits {
		// A ceiling admits a line only when every command matches and the parser resolved the whole
		// line: a wrapper whose options hide what runs is not admitted.
		if !resolved || len(commands) == 0 {
			return false
		}
		for _, command := range commands {
			if !matchCommand(argPattern, command) {
				return false
			}
		}
		return true
	}

	// A floor catches any of them, including candidates a hidden command word leaves behind:
	// refusing on the wrong one costs a refusal, missing the right one costs the rail.
	for _, command := range commands {
		if matchCommand(argPattern, command) {
			return true
		}
	}
	return false
}

// matchCommand compares one resolved command against the pattern inside the parentheses. It
// uses the resolved name and arguments, not the line as written, so an absolute path, a
// backslash, a `sudo` in front and leading space reduce to the same words.
func matchCommand(argPattern string, command shell.Command) bool {
	rendered := command.Name
	if len(command.Args) > 0 {
		rendered += " " + strings.Join(command.Args, " ")
	}
	if prefix, wild := strings.CutSuffix(argPattern, "*"); wild {
		return strings.HasPrefix(rendered, strings.ToLower(prefix))
	}
	return rendered == strings.ToLower(argPattern)
}
