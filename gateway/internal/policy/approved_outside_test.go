package policy

import (
	"path/filepath"
	"testing"

	"openassist/gateway/internal/digest"
)

// THE TAP THIS WALL EXISTS FOR CAN ACTUALLY BE SPENT.
//
// Creating a file outside every granted root is the one shape that pauses rather than being
// refused outright — the four conditions are written for exactly it, and the component doc
// uses it as the demonstration that the security model is not decorative: the run stops, the
// owner taps, "only now does it write".
//
// The tap is consulted in `ruleHold`, which is the last rule but one. The pause is raised by
// `ruleContainment`, which is two rules earlier and returns first-match-wins. So the call
// carrying a perfectly good approval was asked again, forever, and the demonstration could
// never reach its second half.
//
// Both halves are asserted here: the first call stops, and the SAME call presented with the
// fingerprint the pause recorded runs.
func TestAnApprovedWriteOutsideTheRootsIsSpentRatherThanAskedAgain(t *testing.T) {
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	brains := t.TempDir()
	outside := filepath.Join(t.TempDir(), "note.md")
	p := &Policy{
		Version:           6,
		Allow:             []string{"Write"},
		PauseIrreversible: true,
		Namespaces:        map[string]NamespacePolicy{"work": {BrainRoot: brains}},
	}
	call := ToolCall{
		Tool: "Write", Ns: "work", Cwd: brains,
		ToolInput: map[string]any{"file_path": outside, "content": "hello"},
	}

	first := p.Authorize(call)
	if first.Decision != DecisionNeedApproval {
		t.Fatalf("a write outside every granted root answered %q/%q; the pause this test is "+
			"about did not happen", first.Decision, first.Rule)
	}

	approved := call
	approved.ApprovedTool = call.Tool
	approved.ApprovalID = "4242"
	approved.ApprovedDigest = "Write: " + outside
	approved.ApprovedSHA256 = digest.InputSHA256(call.Tool, call.ToolInput,
		digest.Context{Ns: call.Ns, Cwd: call.Cwd})

	second := p.Authorize(approved)
	if second.Decision != DecisionAllow {
		t.Fatalf("the owner tapped for this exact call and it answered %q/%q: %s\n\n"+
			"The wall asks for a tap it cannot accept, so the run stops for good.",
			second.Decision, second.Rule, second.Reason)
	}
	if second.Rule != RuleApproved {
		t.Errorf("allowed under %q rather than %q, so the audit does not record that a "+
			"person authorised this", second.Rule, RuleApproved)
	}

	// ONE TAP, ONE EXECUTION. The spend has to hold on this arm too, or an approval for a
	// write outside the roots becomes a standing permission to write there.
	third := p.Authorize(approved)
	if third.Decision == DecisionAllow {
		t.Error("the same approval ran a second time, so a single tap is a standing " +
			"permission to write outside every granted root")
	}
}
