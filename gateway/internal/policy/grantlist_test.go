package policy

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

// The standing grants the Approvals page lists and revokes: what a tap minted is listed in the
// words the card showed, and a revoke takes it away so the same call asks again.

func rmCall(dir, span string) ToolCall {
	return ToolCall{TraceID: "t-1", SpanID: span, Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput: map[string]any{"command": "rm -rf /workspace/*"}}
}

func TestAMintedGrantIsListedWithWhatScopeAndEnd(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	if got := p.Authorize(signed(rmCall(dir, "s-1"), "9", "run")); got.Rule != RuleApproved {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	live := LiveGrants()
	if len(live) != 1 {
		t.Fatalf("one tap listed %d grants: %+v", len(live), live)
	}
	g := live[0]
	if g.What != "Bash · rm -rf /workspace/*" || g.Tool != "Bash" || g.Scope != ScopeRun {
		t.Errorf("the grant lists as %+v; want the tool and command the card showed, scope run", g)
	}
	if len(g.ID) != 16 || g.Until-g.GrantedAt != RunGrantTTL().Milliseconds() {
		t.Errorf("the grant's id %q or end %d is not the minted one", g.ID, g.Until-g.GrantedAt)
	}
}

func TestAfterRevokeTheSameCallAsksAgain(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	p.Authorize(signed(rmCall(dir, "s-1"), "9", "run"))
	repeat := rmCall(dir, "s-2")
	if got := p.Authorize(repeat); got.Rule != RuleApprovedForTask {
		t.Fatalf("the repeat before revoke answered %s/%s", got.Decision, got.Rule)
	}
	id := LiveGrants()[0].ID
	if !RevokeGrant(id) {
		t.Fatal("revoking a listed grant revoked nothing")
	}
	if n := len(LiveGrants()); n != 0 {
		t.Errorf("after revoke %d grants are still listed", n)
	}
	if alreadyGrantedForRun(&request{call: repeat, policy: p}) {
		t.Error("alreadyGrantedForRun still answers true for a revoked grant")
	}
	if got := p.Authorize(rmCall(dir, "s-3")); got.Decision != DecisionNeedApproval {
		t.Errorf("the same call after revoke answered %s/%s; it should ask", got.Decision, got.Rule)
	}
	if RevokeGrant(id) {
		t.Error("revoking the same id twice revoked something the second time")
	}
}

func TestAnUnknownEmptyOrExpiredIDRevokesNothing(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	p.Authorize(signed(rmCall(dir, "s-1"), "9", "run"))
	if RevokeGrant("") || RevokeGrant("0000000000000000") {
		t.Error("an empty or unknown id revoked a grant")
	}
	if len(LiveGrants()) != 1 {
		t.Error("a refused revoke took a grant away")
	}
	id := LiveGrants()[0].ID
	runGrantClock = func() time.Time { return time.Now().Add(RunGrantTTL() + time.Minute) }
	t.Cleanup(func() { runGrantClock = time.Now })
	if RevokeGrant(id) {
		t.Error("an expired grant was reported revoked; it was already gone")
	}
}

func TestAHostGrantShowsTheHostAndATaskLifetimeIsScopeTask(t *testing.T) {
	dir := freshScope(t)
	p := askingPolicy()
	p.Authorize(signed(fetchCall(dir, "t-1", "s-1", "https://example.com/a"), "7", "run"))
	whats := map[string]bool{}
	for _, g := range LiveGrants() {
		whats[g.What] = true
	}
	if !whats["web_fetch · example.com"] {
		t.Errorf("the host grant is not listed by its host: %v", whats)
	}
	if scopeOfLifetime(SessionGrantTTL) != ScopeChat {
		t.Error("a mark allowed in a chat is not listed as a chat's grant")
	}
	if scopeOfLifetime(TaskGrantTTL) != ScopeTask || scopeOfLifetime(RunGrantTTL()) != ScopeRun {
		t.Error("a grant's scope is not read from the lifetime it was minted with")
	}
}

// A trace's bindings are kept for TaskGrantTTL after its capability ends (BindTraceSession), and the longest a capability can last is MaxTTLSecs,
// so a binding must outlive the capability it follows: a policy that said otherwise would drop a task's session posture while it still ran.
func TestATaskGrantOutlastsTheLongestCapability(t *testing.T) {
	if TaskGrantTTL <= time.Duration(MaxTTLSecs)*time.Second {
		t.Errorf("TaskGrantTTL %v does not outlast the longest capability (%d s)", TaskGrantTTL, MaxTTLSecs)
	}
}

// A revoke the ledger cannot keep is an error, not a success: a restart would load the grant again.
func TestARevokeTheLedgerCannotKeepIsAnError(t *testing.T) {
	dir := freshScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := fetchPolicy()
	p.Authorize(signed(rmCall(dir, "s-1"), "9", "run"))
	id := LiveGrants()[0].ID
	stuck := filepath.Join(dir, "run-grants")
	if err := os.RemoveAll(stuck); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(stuck, "x"), 0o750); err != nil { // a directory with something in it: neither rewritten nor removed
		t.Fatal(err)
	}
	if revoked, err := RevokeGrantKept(id); err == nil || revoked {
		t.Errorf("a revoke the ledger could not keep answered revoked=%v err=%v", revoked, err)
	}
}
