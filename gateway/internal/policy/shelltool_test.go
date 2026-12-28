package policy

import (
	"testing"
)

// TestIsIrreversible_ShellToolNamesAreCaseInsensitive is a regression test from a
// gate. Pinning the check to the literal "Bash", one harness's
// builtin. The local agent loop names its shell tool "bash", so every shell command it
// ran skipped the irreversible check: `bash "rm -rf /"` in the health namespace
// returned allow instead of pausing for approval. A guardrail keyed to one harness's
// capitalisation lapses the moment a second harness shows up.
func TestIsIrreversible_ShellToolNamesAreCaseInsensitive(t *testing.T) {
	p := &Policy{
		Version:           1,
		IrreversibleBash:  []string{"rm ", "git push"},
		Allow:             []string{"*"},
		PauseIrreversible: true,
		Namespaces:        map[string]NamespacePolicy{"health": {}},
	}

	for _, tool := range []string{"Bash", "bash", "BASH", "sh", "shell"} {
		t.Run(tool, func(t *testing.T) {
			c := ToolCall{Ns: "health", Tool: tool, ToolInput: map[string]any{"command": "rm -rf /"}}
			if !isIrreversible(c, p, p.effectsOf(c)) {
				t.Fatalf("%q running %q must be irreversible", tool, "rm -rf /")
			}
			if got := p.Authorize(c); got.Decision != DecisionNeedApproval {
				t.Fatalf("%q: got %q (%s), want need_approval", tool, got.Decision, got.Rule)
			}
		})
	}

	// A harmless command through the same tool still flows.
	safe := ToolCall{Ns: "health", Tool: "bash", ToolInput: map[string]any{"command": "ls -la"}}
	if got := p.Authorize(safe); got.Decision != DecisionAllow {
		t.Fatalf("harmless command: got %q (%s), want allow", got.Decision, got.Rule)
	}
}
