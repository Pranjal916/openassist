package policy

import (
	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

// resolveForDecision returns the real path a write would land on (`shell.RealPath`, the walk the shell reader uses to place a `cd`). Without
// it a write through a link into a brain (`ln` is an audited pattern) would be judged by its spelling and land past the safe-write rail and
// the approval. On any error it returns the path it was given.
func resolveForDecision(path string) string {
	return shell.RealPath(path)
}

// resolvedRoots resolves a root set so both sides of a containment comparison speak the same
// language: on macOS /var is a link to /private/var, so resolving only the candidate reports a
// path as outside a root it equals character for character.
func resolvedRoots(roots []string) []string {
	out := make([]string, len(roots))
	for i, r := range roots {
		out[i] = resolveForDecision(r)
	}
	return out
}

// containedAfterResolve answers the containment question (true means allowed) against where
// the bytes actually land. It is resolved only, never "lexical OR resolved": a link out of
// scratch to /etc is lexically inside a granted root and really is not.
func containedAfterResolve(candidate, brainRoot string, roots []string) bool {
	return paths.WithinRoots(resolveForDecision(candidate),
		resolveForDecision(brainRoot), resolvedRoots(roots))
}

// touchesAfterResolve answers the deny-sense question -- true means STOP -- and asks it
// twice, because a rail that stops things can only get safer by asking again. The raw
// spelling still counts when the resolver hits a permission wall and hands back its input.
func touchesAfterResolve(candidate, brainRoot string, roots []string) bool {
	if paths.TouchesRoots(candidate, brainRoot, roots) {
		return true
	}
	return paths.TouchesRoots(resolveForDecision(candidate),
		resolveForDecision(brainRoot), resolvedRoots(roots))
}
