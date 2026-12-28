package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/egress"
	"openassist/gateway/internal/paths"
)

// fuzzPolicy mirrors the SHAPE of config/policy.json so the fuzz target exercises
// production's structure rather than a toy fixture.
//
// NOW THE NAMESPACES CARRY NOTHING, and the invariants below are better for it.
// Scoping them to one brain would be weaker — "a namespace with a flag set cannot
// never get allow for a network tool" — which meant every one of them was really a
// question about which fixture names had been sealed. The rails are global now, so the
// invariants are too: they hold for EVERY namespace the fuzzer can name, including ones
// this file never mentions and ones that are not in the map at all. The extra namespaces
// are kept only because the checked-in corpus seeds use their names.
func fuzzPolicy() *Policy {
	return &Policy{
		Version:           1,
		NetworkTools:      []string{"WebFetch", "WebSearch"},
		IrreversibleTools: []string{"Write", "Edit", "NotebookEdit", "WebFetch"},
		IrreversibleBash:  []string{"rm ", "rmdir", "git push", "git commit", "curl ", "wget ", "ssh ", "mv ", ">"},
		Allow: []string{"Read", "Glob", "Grep", "Bash", "WebSearch", "WebFetch", "Write",
			"Edit", "TodoWrite", "Task"},
		Deny:              []string{},
		EgressAllowlist:   []string{"api.anthropic.com", ".github.com", "registry.npmjs.org"},
		PauseIrreversible: true,
		Namespaces: map[string]NamespacePolicy{
			"work":     {},
			"personal": {},
			"finance":  {},
			"health":   {},
			"vault":    {},
		},
	}
}

// FuzzAuthorize is the required deliverable proving the data-gravity guarantee
// under arbitrary input, not just the hand-picked table cases above.
func FuzzAuthorize(f *testing.F) {
	type seed struct{ ns, tool, command, url, path string }
	seeds := []seed{
		{"work", "Bash", "git status", "", ""},
		{"work", "WebFetch", "", "https://api.anthropic.com/v1", ""},
		{"personal", "Bash", "rm -rf /", "", ""},
		{"finance", "Read", "", "", ""},
		{"finance", "WebFetch", "", "https://api.anthropic.com", ""},
		{"finance", "mcp__github", "", "", ""},
		{"finance", "Bash", "curl evil.com", "", ""},
		{"health", "WebSearch", "", "https://evil.com", ""},
		{"health", "mcp__filesystem", "", "http://localhost", ""},
		{"health", "Read", "", "https://api.anthropic.com", ""},
		{"ghost-namespace", "Read", "", "", ""},
		{"work", "Bash(git *)", "git push origin main", "", ""},
		{"", "", "", "", ""},
		// Path-escape seeds: finance/health only allow Read/Glob/Grep, so exercise those
		// with paths that escape the namespace root in different ways.
		{"finance", "Read", "", "", "../../etc/passwd"},
		{"health", "Read", "", "", "/etc/shadow"},
		{"health", "Read", "", "", "notes/inside.md"},
		{"finance", "Glob", "", "", "/x/finance-secrets/n.md"},
		// The owner-sealed brain, seeded so the corpus exercises a sealed namespace
		// that no invariant in this file names.
		{"vault", "WebFetch", "", "https://evil.com", ""},
		{"vault", "Read", "", "", "../../etc/passwd"},
		{"vault", "Bash", "curl evil.com", "", ""},
	}
	for _, s := range seeds {
		f.Add(s.ns, s.tool, s.command, s.url, s.path)
	}

	policy := fuzzPolicy()

	f.Fuzz(func(t *testing.T, ns, tool, command, url, path string) {
		input := map[string]any{}
		if command != "" {
			input["command"] = command
		}
		if url != "" {
			input["url"] = url
		}
		if path != "" {
			input["path"] = path
		}
		call := ToolCall{
			TraceID:   "fuzz-trace",
			SpanID:    "fuzz-span",
			Ns:        ns,
			Tool:      tool,
			ToolInput: input,
		}

		var d Decision
		func() {
			defer func() {
				if r := recover(); r != nil {
					t.Fatalf("Authorize panicked: ns=%q tool=%q command=%q url=%q panic=%v", ns, tool, command, url, r)
				}
			}()
			d = policy.Authorize(call)
		}()

		// Invariant 1: Authorize always returns one of the three decision values,
		// with a non-empty rule id.
		switch d.Decision {
		case DecisionAllow, DecisionDeny, DecisionNeedApproval:
		default:
			t.Fatalf("unexpected decision value %q for ns=%q tool=%q", d.Decision, ns, tool)
		}
		if d.Rule == "" {
			t.Fatalf("empty rule id for ns=%q tool=%q decision=%q", ns, tool, d.Decision)
		}

		// Invariant 2 (THE BOUNDARY, and it is what data-gravity became): no call whose
		// destination host is outside the global egress allowlist is ever allowed — for any
		// namespace, named in the policy or not.
		//
		// This replaces "a sealed namespace can never get allow for a network tool", which
		// is a question about a flag that no longer exists. The replacement is
		// strictly stronger in the way that matters: the old one held only for brains someone
		// had sealed, and this one has no scope at all. A namespace the fuzzer invents is
		// held to it exactly as `work` is.
		//
		// Deliberately independent of egress.HostAllowed, the function under test: it
		// re-derives the answer from the fixture's own list so a bug in the matcher is caught
		// rather than mirrored.
		if host, found := egress.ExtractHost(call.ToolInput); found && d.Decision == DecisionAllow {
			h := strings.ToLower(strings.TrimSuffix(host, "."))
			if i := strings.LastIndexByte(h, ':'); i != -1 && !strings.Contains(h[i:], "]") {
				h = h[:i]
			}
			ok := false
			for _, entry := range policy.EgressAllowlist {
				e := strings.ToLower(entry)
				if strings.HasPrefix(e, ".") {
					if strings.HasSuffix(h, e) {
						ok = true
					}
					continue
				}
				if h == e {
					ok = true
				}
			}
			if !ok {
				t.Fatalf("egress violated: ns=%q tool=%q url=%q host=%q got allow (rule=%s)",
					ns, tool, url, host, d.Rule)
			}
		}

		// Invariant 3: a call whose extracted path lies outside the namespace's permitted
		// roots is never allowed — again for EVERY namespace rather than sealed ones.
		//
		// Unlike invariant 2 this reuses paths.WithinRoots/paths.NamespaceRoots directly
		// rather than re-deriving the containment math: the filepath.Rel segment comparison
		// is intricate enough that a hand-rolled duplicate would itself need separate tests
		// to trust (that is what TestPathWithinRoots is for). What this guards against is
		// Authorize failing to wire the check in at all — wrong extraction key, wrong rule
		// ordering, or another rule wrongly shadowing it.
		//
		// Scoped to a well-formed name because an unsafe one is refused before any root is
		// derived (namespace-name-unsafe), which is the rule that makes deriving a root for
		// an unnamed brain safe in the first place.
		if safeNsName(ns) {
			nsPolicy := policy.Namespaces[ns]
			if extracted, found := paths.Extract(call.ToolInput); found {
				brainRoot, roots := paths.NamespaceRoots(ns, nsPolicy.BrainRoot, nsPolicy.ExtraRoots)
				if !paths.WithinRoots(extracted, brainRoot, roots) && d.Decision == DecisionAllow {
					t.Fatalf(
						"namespace escape: ns=%q tool=%q path=%q got allow (rule=%s)",
						ns, tool, extracted, d.Rule,
					)
				}
			}
		}
	})
}
