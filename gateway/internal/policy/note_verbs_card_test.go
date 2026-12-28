package policy

import "testing"

// TestTheShippedPolicyHoldsDeleteNoteAndMoveNoteForATap pins that deleting or moving a note
// waits for the owner on the SHIPPED dial (config/policy.json),
// not on a posture a test wrote for itself. The negative control drops the two names from the
// loaded policy's irreversible list and asserts the same call is no longer held: that is what
// shows the list, not some other rule, is what holds them.
func TestTheShippedPolicyHoldsDeleteNoteAndMoveNoteForATap(t *testing.T) {
	calls := []ToolCall{
		{Ns: "memory", Tool: "delete_note", ToolInput: map[string]any{
			"path": "memory/2026-10-01.md", "why": "a note nobody needs"}},
		{Ns: "memory", Tool: "move_note", ToolInput: map[string]any{
			"path": "memory/2026-10-01.md", "to_path": "memory/people/ada.md",
			"to_ns": "memory", "why": "it is about her"}},
	}

	shipped, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	for _, call := range calls {
		got := shipped.Authorize(call)
		if got.Decision != DecisionNeedApproval {
			t.Errorf("%s on the shipped policy: got %q (%s), want need_approval",
				call.Tool, got.Decision, got.Rule)
		}
	}

	dropped, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	kept := dropped.IrreversibleTools[:0:0]
	for _, name := range dropped.IrreversibleTools {
		if name != "delete_note" && name != "move_note" {
			kept = append(kept, name)
		}
	}
	dropped.IrreversibleTools = kept
	for _, call := range calls {
		got := dropped.Authorize(call)
		if got.Decision == DecisionNeedApproval {
			t.Errorf("%s with the names dropped from irreversible_tools is still held (%s): "+
				"the list is not what holds it", call.Tool, got.Rule)
		}
	}
}
