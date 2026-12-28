package server

import (
	"path/filepath"
	"testing"

	"openassist/gateway/internal/policy"
)

// A TAP IS SPENT FOR THE GATEWAY, NOT FOR THE DOOR IT WAS SPENT ON.
//
// A run's approval is spent once (spendorder_test.go pins each door by itself). The console can
// reopen a run whose approval already bought its call (a row the room can write puts the run
// back on the card), and both its boot retry and a second tap resume it: the leg then presents
// the held call again, on whichever door the room's tool path uses. The only thing that stops a
// second execution is this ledger, so the wall is that a tap spent on `/execute` is refused on
// `/authorize` and a tap spent on `/authorize` is refused on `/execute`, and that the refusal
// is a fresh ask (the call itself is still checked) and not a deny that would end the run.

func TestATapSpentOnOneDoorIsRefusedOnTheOtherAndAskedAgain(t *testing.T) {
	srv, scratch := spendServer(t)

	// SPENT ON /execute, REPLAYED ON /authorize.
	first := shellCall(scratch)
	first.SpanID, first.ToolUseID = "toolu_6", "toolu_6"
	selfAsk(t, srv, first)
	if _, got := post(t, srv, "/execute", signedTap(first, "106")); got.Rule != policy.RuleApproved {
		t.Fatalf("the genuine tap answered %s/%s on /execute; the replay below would prove nothing", got.Decision, got.Rule)
	}
	if _, replay := post(t, srv, "/authorize", signedTap(first, "106")); replay.Decision != policy.DecisionNeedApproval {
		t.Fatalf("a tap spent on /execute answered %s/%s on /authorize, want the call asked again", replay.Decision, replay.Rule)
	}

	// SPENT ON /authorize, REPLAYED ON /execute.
	second := shellCall(scratch)
	second.SpanID, second.ToolUseID = "toolu_7", "toolu_7"
	second.ToolInput = map[string]any{"command": "rm -rf " + filepath.Join(scratch, "second")}
	selfAsk(t, srv, second)
	if _, got := post(t, srv, "/authorize", signedTap(second, "107")); got.Rule != policy.RuleApproved {
		t.Fatalf("the genuine tap answered %s/%s on /authorize; the replay below would prove nothing", got.Decision, got.Rule)
	}
	if _, replay := post(t, srv, "/execute", signedTap(second, "107")); replay.Decision != policy.DecisionNeedApproval {
		t.Fatalf("a tap spent on /authorize answered %s/%s on /execute, want the call asked again", replay.Decision, replay.Rule)
	}
}
