package policy

import (
	v1 "openassist/gateway/api/v1"
	"path/filepath"
	"strings"

	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

func writesPolicy(c ToolCall, p *Policy, fx []v1.Effect) (string, bool) {
	if len(p.Sources) == 0 {
		return "", false
	}
	// Folded, as paths.TouchesRoots is: an exact map lookup would answer "not the policy file" for
	// a spelling that opens it. True here means refuse, so folding can only refuse more.
	guarded := make(map[string]bool, len(p.Sources))
	for _, src := range p.Sources {
		guarded[strings.ToLower(src)] = true
	}

	candidates := shell.WriteTargets(shellCommandOf(fx), c.Cwd)
	// Not `isIrreversible`: that asks whether a tool is in `irreversible_tools`, a
	// human-attention dial the owner tunes, while this rail is the boundary that stops a run
	// rewriting the rules it is judged by, and hanging it off a tunable list moved the boundary
	// with the dial (`move_note` left the list and a move onto the policy file stopped being
	// seen). The question is structural: does this tool only ever read what it names? Readers are
	// enumerated because that is a fact about tool semantics, and unknown rounds to writer, the
	// direction a boundary fails in. Asking `paths.Extract` alone denied reading the policy file,
	// and a rail that blocks inspection of itself cannot be verified.
	if !readsOnly(c.Tool) {
		// Every path-shaped argument, not the first: `move_note` carries a `to_path` beside its
		// `path`.
		for _, explicit := range paths.ExtractAll(c.ToolInput) {
			resolved := explicit
			if !filepath.IsAbs(resolved) && c.Cwd != "" {
				resolved = filepath.Join(c.Cwd, resolved)
			}
			candidates = append(candidates, filepath.Clean(resolved))
		}
	}
	for _, candidate := range candidates {
		if guarded[strings.ToLower(candidate)] {
			return candidate, true
		}
		// A glob names the files it expands to, as NamesPath reads one on the other side: `echo x > cfg/pol*.json` and `tee cfg/polic?.json` overwrite cfg/policy.json (real bash).
		if strings.ContainsAny(candidate, "*?[") {
			for _, source := range p.Sources {
				if shell.GlobMatch(strings.ToLower(candidate), strings.ToLower(source)) {
					return source, true
				}
			}
		}
	}
	return "", false
}

// shellCommandOf is the shell command line carried by a tool call, or "" for a tool that is not
// a shell. Named apart from `shell.CommandOf` (which takes a segment) so the two cannot be
// confused at a call site.
func shellCommandOf(fx []v1.Effect) string {
	cmd, _ := commandLine(fx)
	return cmd
}

// readsOnly names the tools that never modify what they name. It lists readers rather than
// writers, so a writer nobody enumerated is contained by default while an unlisted reader is
// merely refused, loudly. The memory search verbs sit here because they return pointers and
// cannot write.
func readsOnly(tool string) bool {
	switch tool {
	case "Read", "Grep", "Glob", "LS", "NotebookRead", "read_note", "memory_read",
		"memory_search", "search_sources", "system_state", "history_read", "recall_output":
		return true
	}
	return false
}
