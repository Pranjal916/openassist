package policy

import (
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"openassist/gateway/internal/digest"
)

// unattendedPolicy is a machine that pauses, with the two tools these cases need.
func unattendedPolicy(brains string) *Policy {
	return &Policy{
		Version:           6,
		Allow:             []string{"Bash", "Write", "Read"},
		IrreversibleBash:  []string{"rm", "curl"},
		PauseIrreversible: true,
		Namespaces:        map[string]NamespacePolicy{"work": {BrainRoot: brains}},
	}
}

// A PAUSE PUT TO AN EMPTY ROOM IS NOT A PAUSE, IT IS A STOP.
//
// The question is filed, the run is finished as `needs_approval`, and every step after the
// one that asked never happens — so a ten-step job that met an irreversible call at step two
// threw away steps three to ten AND did not take the action either. A refusal costs the same
// action and keeps the nine.
//
// BOTH PAUSE SITES, and that is the case worth having. The hold is the obvious one; the
// containment rule's grant arm is two rules earlier and returns first-match-wins, which is
// exactly how a tap came to be asked for by one rule and spendable only by another.
func TestARunWithNobodyToAskIsRefusedRatherThanHeld(t *testing.T) {
	brains := t.TempDir()
	outside := filepath.Join(t.TempDir(), "note.md")
	p := unattendedPolicy(brains)

	for _, one := range []struct {
		what string
		call ToolCall
		rule string
	}{
		{
			what: "an irreversible shell command",
			call: ToolCall{Tool: "Bash", Ns: "work", Cwd: brains,
				ToolInput: map[string]any{"command": "rm -rf ./scratch"}},
			rule: RuleNeedsApproval,
		},
		{
			what: "a write outside every granted root",
			call: ToolCall{Tool: "Write", Ns: "work", Cwd: brains,
				ToolInput: map[string]any{"file_path": outside, "content": "hello"}},
			rule: RuleOutsideNeedsGrant,
		},
	} {
		attended := p.Authorize(one.call)
		if attended.Decision != DecisionNeedApproval || attended.Rule != one.rule {
			t.Fatalf("%s answered %q/%q with somebody to ask; this case is about the pause "+
				"and there was none", one.what, attended.Decision, attended.Rule)
		}

		alone := one.call
		alone.Unattended = true
		got := p.Authorize(alone)
		if got.Decision != DecisionDeny {
			t.Errorf("%s answered %q with nobody to ask; a pause nobody can answer finishes "+
				"the run", one.what, got.Decision)
		}
		if got.Rule != one.rule {
			t.Errorf("%s was refused under %q and held under %q — the log counts why this "+
				"machine wanted to ask, and a second id loses it", one.what, got.Rule, one.rule)
		}
		if !strings.Contains(got.Reason, attended.Reason) {
			t.Errorf("%s: the refusal dropped the sentence the pause would have shown.\n"+
				"  held:    %s\n  refused: %s", one.what, attended.Reason, got.Reason)
		}
		if !strings.Contains(got.Reason, "nobody to ask") {
			t.Errorf("%s: the refusal does not say why nobody saw it: %s", one.what, got.Reason)
		}
	}
}

// IT CAN ONLY EVER TIGHTEN, which is the whole reason a field the CALLER sets is allowed to
// reach a rule at all. It reads a pause and writes a refusal; it cannot reach an allow and it
// cannot reach a deny, so the worst a lying caller achieves is refusing itself.
func TestSayingThereIsNobodyToAskBuysNothing(t *testing.T) {
	brains := t.TempDir()
	p := unattendedPolicy(brains)

	for _, one := range []struct {
		what string
		call ToolCall
	}{
		{"an ordinary read", ToolCall{Tool: "Read", Ns: "work", Cwd: brains,
			ToolInput: map[string]any{"file_path": filepath.Join(brains, "note.md")}}},
		{"a tool the machine does not allow", ToolCall{Tool: "Nope", Ns: "work", Cwd: brains,
			ToolInput: map[string]any{}}},
		{"a read outside every granted root", ToolCall{Tool: "Read", Ns: "work", Cwd: brains,
			ToolInput: map[string]any{"file_path": filepath.Join(t.TempDir(), "theirs.md")}}},
	} {
		attended := p.Authorize(one.call)
		alone := one.call
		alone.Unattended = true
		got := p.Authorize(alone)
		if !reflect.DeepEqual(got, attended) {
			t.Errorf("%s answered differently with nobody to ask.\n  attended: %+v\n"+
				"  alone:    %+v\n\nThis field may turn a pause into a refusal and nothing "+
				"else; anything more is a caller deciding its own verdict.",
				one.what, attended, got)
		}
	}
}

// A TAP ALREADY GIVEN IS STILL SPENT. An unattended run carrying an approval is a run whose
// question was answered before it started, and refusing it would refuse the thing the owner
// tapped for. Asked ahead of the conversion because the conversion only ever sees a pause,
// and a spent tap is an allow.
func TestATapAlreadyGivenIsSpentEvenWithNobodyWatching(t *testing.T) {
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	brains := t.TempDir()
	p := unattendedPolicy(brains)
	call := ToolCall{Tool: "Bash", Ns: "work", Cwd: brains, Unattended: true,
		ToolInput: map[string]any{"command": "rm -rf ./scratch"}}

	refused := p.Authorize(call)
	if refused.Decision != DecisionDeny {
		t.Fatalf("the unapproved call answered %q; this case is about what a tap changes",
			refused.Decision)
	}

	approved := call
	approved.ApprovedTool = call.Tool
	approved.ApprovalID = "77"
	approved.ApprovedDigest = "Bash: rm -rf ./scratch"
	approved.ApprovedSHA256 = digest.InputSHA256(call.Tool, call.ToolInput,
		digest.Context{Ns: call.Ns, Cwd: call.Cwd})

	got := p.Authorize(approved)
	if got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("a call the owner tapped for answered %q/%q with nobody watching: %s\n\n"+
			"A resumed run is unattended by the time it re-attempts the call, so refusing "+
			"here makes every approval on a scheduled job unspendable.",
			got.Decision, got.Rule, got.Reason)
	}
}
