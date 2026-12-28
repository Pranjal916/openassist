package policy

import (
	"fmt"
	"strings"

	"openassist/gateway/internal/paths"
)

// safeNsName reports whether a namespace name can be turned into a directory safely: a root
// derives as join(brains dir, ns) and join cleans, so a name carrying ".." would escape the
// brains directory before any containment check. It admits one lowercase path segment,
// deliberately stricter than "no separator", because the narrow rule stays obviously correct
// when extended.
func safeNsName(name string) bool {
	if name == "" || len(name) > 64 {
		return false
	}
	for i := 0; i < len(name); i++ {
		c := name[i]
		switch {
		case c >= 'a' && c <= 'z', c >= '0' && c <= '9':
		case c == '-' || c == '_':
			// Never leading: "-x" is a name that reads as a flag to anything downstream.
			if i == 0 {
				return false
			}
		default:
			return false
		}
	}
	return true
}

// rootsFor derives one namespace's roots whether or not the policy file names it: an unnamed
// brain is a real brain with no root override, so membership in the file is not a question.
// The name's shape is checked instead, at the point of use, because a crossed name arrives in
// the request.
func rootsFor(p *Policy, name string) (string, []string) {
	pol := p.Namespaces[name]
	return paths.NamespaceRoots(name, pol.BrainRoot, pol.ExtraRoots)
}

func grantedRoots(p *Policy, c ToolCall) (string, []string) {
	brainRoot, roots := rootsFor(p, c.Ns)
	for _, name := range c.Brains {
		if name == "" || name == c.Ns || !safeNsName(name) {
			continue
		}
		// Not just the extra roots: rootsFor returns the crossed brain's whole root list, which
		// includes a scratch entry appended once per crossed brain. Harmless, since containment asks
		// whether any root matches.
		_, crossedRoots := rootsFor(p, name)
		roots = append(roots, crossedRoots...)
	}
	return brainRoot, roots
}

// brainsOnly is the granted set's note directories, without scratch or extra roots: the roots
// a write into them is a brain write. It is separate from grantedRoots because collapsing them
// would pause a scratch write on every run.
func brainsOnly(p *Policy, c ToolCall) []string {
	out := []string{}
	seen := map[string]bool{}
	for _, name := range append([]string{c.Ns}, c.Brains...) {
		if name == "" || seen[name] || !safeNsName(name) {
			continue
		}
		seen[name] = true
		// Derived for a brain the file does not name, never skipped: otherwise a write inside a newly
		// made brain answers "not a brain write" and the safe-write rail goes quiet. The name is
		// shape-checked (safeNsName).
		root, _ := rootsFor(p, name)
		out = append(out, root)
	}
	return out
}

// describeGrant names what a denied path was measured against, in the reader's terms: the
// deny text is this component's only interface.
func describeGrant(c ToolCall, brainRoot string) string {
	crossed := []string{}
	for _, name := range c.Brains {
		if name != "" && name != c.Ns {
			crossed = append(crossed, name)
		}
	}
	if len(crossed) == 0 {
		return fmt.Sprintf("the %q folder %q", c.Ns, brainRoot)
	}
	return fmt.Sprintf("every folder this run was granted (%s and %s) — the %q folder is %q",
		c.Ns, strings.Join(crossed, ", "), c.Ns, brainRoot)
}
