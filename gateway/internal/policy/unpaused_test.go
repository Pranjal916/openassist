package policy

import "testing"

// TestAnIrreversibleCallIsNeverRecordedAsAPlainAllow pins what the audit log says when the
// pause dial is off.
//
// `pause_irreversible: false` is a posture somebody can hold: this machine does not stop
// irreversible actions for a person. What it must not do is make the RECORD unable to say that
// is what happened. With the dial off, `ruleHold` answers "not my question" for a call it has
// just recognised as irreversible, and the chain falls through to the terminal allow -- so the
// row reads `allowed`, "no policy rule blocked this call", which is the sentence an ordinary
// read produces. The one posture where nobody is watching is the one where the log stops
// naming what it let through.
func TestAnIrreversibleCallIsNeverRecordedAsAPlainAllow(t *testing.T) {
	p := &Policy{
		Version:           1,
		Allow:             []string{"Bash"},
		IrreversibleBash:  []string{"kill"},
		PauseIrreversible: false,
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}

	got := p.Authorize(ToolCall{
		Ns: "work", Tool: "Bash", Cwd: t.TempDir(),
		ToolInput: map[string]any{"command": "kill 4242"},
	})

	if got.Decision != DecisionAllow {
		t.Fatalf("decision = %s, want allow: the dial is off, so this flows", got.Decision)
	}
	if got.Rule == RuleAllowed {
		t.Errorf("rule = %q, reason %q. An irreversible act that flowed because the dial is "+
			"off is not the same fact as a call no rule had an opinion about, and a log that "+
			"spells them identically cannot be asked how often the dial was the reason.",
			got.Rule, got.Reason)
	}
	// Recorded rather than asserted: what the tag says today is the other half of how legible
	// this row is, and it is read from the audited list, not the irreversible one.
	t.Logf("mutating = %v", got.Mutating)
}
