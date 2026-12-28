package policy

import (
	"path/filepath"
	"strings"

	"openassist/gateway/internal/labels"
	"openassist/gateway/internal/paths"
)

// LabelOf is the sentinel's label for `trace`, read off the taint ledger as two axes. Integrity
// IS TraceTainted's answer, never recomputed from the rows: a row with no domain (written before
// domains existed, or a read of the open web) and a trace nobody named still taint, and so does a
// broken ledger. Confidentiality is the domains of the live entries, so it expires with them.
func LabelOf(trace string) labels.Label {
	var domains []string
	for _, e := range liveEntries(trace) {
		if e.domain != "" {
			domains = append(domains, e.domain)
		}
	}
	return labels.New(TraceTainted(trace), domains...)
}

// domainOf names whose private data this read touched, or "" when it touched none: a memory_read under sources/<name>/ names that source, any other
// note names the granted brain whose root holds it (the call's namespace when none does), and a
// memory_search names its namespace. The web, a search and a shell name no one.
func domainOf(c ToolCall, p *Policy, what string) string {
	switch c.Tool {
	case "memory_search":
		return c.Ns
	case "memory_read":
		brain, rel := c.Ns, what
		nsRoot, _ := rootsFor(p, c.Ns)
		// EVERY GRANTED BRAIN, the way isBrainWrite asks: a run granted {work, personal} that
		// reads a personal note has read personal, not work.
		for _, name := range append([]string{c.Ns}, c.Brains...) {
			if name == "" || !safeNsName(name) {
				continue
			}
			root, _ := rootsFor(p, name)
			if touchesAfterResolve(what, nsRoot, []string{root}) {
				brain = name
				if r, err := filepath.Rel(root, paths.AbsClean(what)); err == nil && filepath.IsAbs(what) {
					rel = r
				}
				break
			}
		}
		if underSources(rel) {
			if parts := strings.Split(filepath.ToSlash(filepath.Clean(rel)), "/"); len(parts) > 1 {
				return parts[1]
			}
		}
		return brain
	}
	return ""
}
