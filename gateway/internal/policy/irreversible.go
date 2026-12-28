package policy

import (
	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

func isIrreversible(c ToolCall, p *Policy, fx []v1.Effect) bool {
	for _, t := range p.IrreversibleTools {
		if t == c.Tool {
			// The destination decides, not the tool name: stopping a human to approve a write into a run's
			// scratch directory teaches "approve without reading", while a write into the owner's brain
			// keeps a person in front of it with the diff. A relative path resolves under the brain root
			// (as paths.WithinRoots and store.py do), so `notes/x.md` is a brain write. Every granted
			// brain counts, as in isBrainWrite, and every path the call declares, from the effect model: a
			// call carrying both `path` and `file_path` must not have the rail measure a decoy.
			ns := p.Namespaces[c.Ns]
			brainRoot, _ := paths.NamespaceRoots(c.Ns, ns.BrainRoot, ns.ExtraRoots)
			named := false
			for _, e := range fsEffects(fx) {
				named = true
				if touchesAfterResolve(p.resolveEffectPath(e, brainRoot, c.Cwd),
					brainRoot, brainsOnly(p, c)) {
					return true
				}
			}
			// No readable path means no judgement is possible, so it stays irreversible.
			return !named
		}
	}
	if cmd, ok := commandLine(fx); ok {
		// Parsed, not substring-matched — see internal/shell for the ways a substring
		// check is walked past without noticing.
		return shell.IsIrreversible(cmd, p.IrreversibleBash)
	}
	return false
}
