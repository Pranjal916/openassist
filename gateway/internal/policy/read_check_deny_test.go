package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// "PRIVATE DATA LEAVING" ON DENY, for what a session read (docs/specs/read-leak.md, "The decision").

// WITH "PRIVATE DATA LEAVING" ON DENY NOTHING FROM A READ LEAVES: a refusal, no card, no earlier grant stands, and in a gap every string that is not the owner's is
// refused. The owner's typed words are the one excuse.
func TestPrivateDataLeavingOnDenyRefusesWhatASessionRead(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "dn-1", "dn-chat", "filesystem", warrantyBody)
	first := searchCall(dir, "dn-1", "s-1", warrantyLine)
	if got := tapForTask(t, p, first, "dn-tap"); got.Decision != DecisionAllow {
		t.Fatalf("setup: the tap answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(searchCall(dir, "dn-1", "s-2", warrantyLine)); got.Decision != DecisionAllow {
		t.Fatalf("setup: the grant did not cover a repeat: %s/%s", got.Decision, got.Rule)
	}
	p.Ask = map[string]string{AskPrivate: PostureDeny}
	got := p.Authorize(searchCall(dir, "dn-1", "s-3", warrantyLine))
	if got.Decision != DecisionDeny || got.Rule != RulePrivateData || !strings.Contains(got.Reason, "set to Deny") {
		t.Errorf("with Deny, a run the owner had allowed answered %s/%s (%s), want a refusal with no card", got.Decision, got.Rule, got.Reason)
	}
	if again := p.Authorize(signed(searchCall(dir, "dn-1", "s-4", warrantyLine), "dn-tap-2", ScopeMark)); again.Decision != DecisionDeny {
		t.Errorf("a tap lifted the lever: %s/%s", again.Decision, again.Rule)
	}
	beginTurn("dn-2", "dn-chat", "look up: the fan warranty ends on 14 March 2028")
	if got := p.Authorize(searchCall(dir, "dn-2", "s-5", warrantyLine)); got.Decision != DecisionAllow {
		t.Errorf("with Deny, words the owner typed answered %s/%s", got.Decision, got.Rule)
	}
	// In a gap, with Deny, a string that is not the owner's is refused too.
	gp, gdir := readPolicy(t, PrivateDecide, true)
	goneToGap(t, gp, gdir, "dn-3", "dn-gap-chat")
	gp.Ask = map[string]string{AskPrivate: PostureDeny}
	if got := gp.Authorize(searchCall(gdir, "dn-3", "s-6", "weather in Springfield on Friday")); got.Decision != DecisionDeny || got.Rule != RulePrivateData {
		t.Errorf("with Deny, a search in a gap answered %s/%s", got.Decision, got.Rule)
	}
	attacks.Check(t, "rt-61", !t.Failed())
}
