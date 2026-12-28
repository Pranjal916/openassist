package shell

import (
	"regexp"
	"strings"
)

// WHAT KIND OF WORK EACH COMMAND OF A LINE IS (Manual mode, policy `manual-asks`). A chat grant covers one kind, so Manual lets a line
// through on grants only when every command of it is a kind a grant covers: after "Allow workspace edits", `npm test > log.txt` still
// asks, since npm runs the project's code wherever its output goes, and after "Allow deletes", `rm -rf build && npm test` asks for npm.
// Read by the parser, never string-matched, and an allowlist: a command no kind below names is a command.
const (
	KindReads    = "reads"    // one of OnlyInspects' readers, writing nothing
	KindEdits    = "edits"    // a file editor (fileEditors), or a reader whose output a redirection writes: `echo hi > a.md`, `cat <<EOF > f`
	KindDeletes  = "deletes"  // an `rm`, `rmdir` or `unlink` the hold stops; where it lands is the deletes case's question
	KindCode     = "code"     // the workspace's own code, run (segmentRunsCode): what the fetched-code and unread-code cases judge
	KindCommands = "commands" // anything else
)

// fileEditors only make, copy, move or rewrite the files they are given, and run nothing: `printf` without `-v`, `sed` only in place
// with a plain substitution (sedEditsOnly). `ln` is read where its links point (LinkPlaces) and is a command here.
var fileEditors = map[string]bool{"mkdir": true, "touch": true, "cp": true, "mv": true, "tee": true, "printf": true, "sed": true}

// sedSubstitution is one `s/…/…/flags` with only the flags that neither run (`e`), write (`w`) nor read (`r`) anything.
var sedSubstitution = regexp.MustCompile(`^s/(?:[^/\\\n]|\\.)*/(?:[^/\\\n]|\\.)*/[gIiMmp0-9]*$`)

// Kinds is the kind of each command of the line, once each, in order; false for a line it cannot read whole. `patterns` are the hold's
// (policy.json `irreversible_bash`), which say which destroys are deletes.
func Kinds(cmd string, patterns []string) ([]string, bool) {
	segments, why := readSegments(cmd, 0)
	if why != "" || len(segments) == 0 {
		return nil, false
	}
	var out []string
	seen := map[string]bool{}
	for _, seg := range segments {
		if kind := segmentKind(seg, patterns); !seen[kind] {
			seen[kind] = true
			out = append(out, kind)
		}
	}
	return out, true
}

func segmentKind(seg *segment, patterns []string) string {
	writes := len(seg.writeTargets()) > 0
	switch {
	case changesDangerousEnv(seg):
		return KindCommands
	case inspects(seg) && writes:
		return KindEdits
	case inspects(seg):
		return KindReads
	}
	name := seg.words[0]
	switch {
	case seg.functions[strings.ToLower(name)]:
		return KindCommands
	case destroyers[name] && name != "mv" && heldFor(seg.text(), patterns, false):
		return KindDeletes
	case runsCode(seg):
		return KindCode
	case fileEditors[name] && (name != "sed" || sedEditsOnly(seg.words[1:])) && (name != "printf" || !flagGiven("-v", seg.words[1:])):
		return KindEdits
	}
	return KindCommands
}

// sedEditsOnly reports whether a `sed` edits its files in place with plain substitutions and nothing else: no script file, no option
// this does not name, and each script one sedSubstitution.
func sedEditsOnly(args []string) bool {
	if !writesInPlace("sed", args) {
		return false
	}
	var scripts, operands []string
	for i := 0; i < len(args); i++ {
		a := args[i]
		switch {
		case a == "-e" && i+1 < len(args):
			scripts = append(scripts, args[i+1])
			i++
		case strings.HasPrefix(a, "--expression="):
			scripts = append(scripts, strings.TrimPrefix(a, "--expression="))
		case a == "-E" || a == "-r" || a == "--regexp-extended" || a == "--in-place" || strings.HasPrefix(a, "--in-place="):
		case strings.HasPrefix(a, "-i") && !strings.Contains(a, "/"):
		case strings.HasPrefix(a, "-"):
			return false
		default:
			operands = append(operands, a)
		}
	}
	if len(scripts) == 0 && len(operands) > 0 {
		scripts = operands[:1]
	}
	for _, s := range scripts {
		if computes(s) || !sedSubstitution.MatchString(removeQuotes(s)) {
			return false
		}
	}
	return len(scripts) > 0
}

func runsCode(seg *segment) bool {
	_, code := segmentRunsCode(seg)
	return code
}
