package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// WHAT ASKS FIRST: a family set to deny turns the card into a refusal, and nothing else.

func denying(families ...string) *Policy {
	p := fetchPolicy()
	p.Ask = map[string]string{}
	for _, f := range families {
		p.Ask[f] = PostureDeny
	}
	return p
}

func shellCall(dir, trace, span, cmd string) ToolCall {
	return ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "bash", Cwd: dir,
		ToolInput: map[string]any{"command": cmd}}
}

func TestReadSetToDenyRefusesTheUnlistedFetchInsteadOfAsking(t *testing.T) {
	dir := freshScope(t)
	got := denying(AskRead).Authorize(fetchCall(dir, "t-1", "s-1", "https://example.com/"))
	if got.Decision != DecisionDeny || got.Rule != RuleAskFirst {
		t.Fatalf("read=deny answered %s/%s for an unlisted host; it should refuse", got.Decision, got.Rule)
	}
	// A listed host was never a question, so the lever has nothing to say about it.
	if got := denying(AskRead).Authorize(fetchCall(dir, "t-1", "s-2", "https://pypi.org/x")); got.Decision != DecisionAllow {
		t.Errorf("read=deny refused a listed host: %s/%s", got.Decision, got.Rule)
	}
}

func TestShellSetToDenyRefusesTheIrreversibleCommandAndLeavesTheRestAlone(t *testing.T) {
	dir := freshScope(t)
	held := fetchPolicy().Authorize(shellCall(dir, "t-1", "s-1", "rm -rf /workspace"))
	if held.Decision != DecisionNeedApproval {
		t.Fatalf("without the lever rm answered %s/%s; the premise is a hold", held.Decision, held.Rule)
	}
	got := denying(AskShell).Authorize(shellCall(dir, "t-1", "s-2", "rm -rf /workspace"))
	if got.Decision != DecisionDeny || got.Rule != RuleAskFirst {
		t.Fatalf("shell=deny answered %s/%s for rm; it should refuse", got.Decision, got.Rule)
	}
	if got := denying(AskShell).Authorize(shellCall(dir, "t-1", "s-3", "ls")); got.Decision != DecisionAllow {
		t.Errorf("shell=deny refused ls, which never asked: %s/%s", got.Decision, got.Rule)
	}
	// The write family is a different lever: denying writes leaves the shell card standing.
	if got := denying(AskWrite).Authorize(shellCall(dir, "t-1", "s-4", "rm x")); got.Decision != DecisionNeedApproval {
		t.Errorf("write=deny changed a shell hold: %s/%s", got.Decision, got.Rule)
	}
}

// THE LEVER ONLY NARROWS. `allow` is not a posture it will load for a family that pauses today (write, shell, send), so no overlay can
// turn a pause into a pass. `read` is the one family whose default is `allow`, so `allow` there narrows nothing.
func TestTheOverlayRefusesAnAskPostureThatWouldWiden(t *testing.T) {
	for _, body := range []string{
		`{"ask":{"shell":"allow"}}`, `{"ask":{"write":"allow"}}`, `{"ask":{"send":"allow"}}`,
		`{"ask":{"write":"yes"}}`, `{"ask":{"everything":"deny"}}`,
	} {
		dir := t.TempDir()
		base := filepath.Join(dir, "policy.json")
		if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
			t.Fatal(err)
		}
		overlay := filepath.Join(dir, "policy-overlay.json")
		if err := os.WriteFile(overlay, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)
		if _, err := LoadPolicy(base); err == nil {
			t.Errorf("the overlay %s loaded; a lever posture this build does not honour "+
				"would read as in force", body)
		}
	}
}

func TestReadTakesAllowAsItsDefaultAndAskAndDenyNarrowIt(t *testing.T) {
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatal(err)
	}
	overlay := filepath.Join(dir, "policy-overlay.json")
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)
	for body, want := range map[string]string{`{"ask":{"read":"allow"}}`: "allow", `{"ask":{"read":"ask"}}`: PostureAsk, `{"ask":{"read":"deny"}}`: PostureDeny} {
		if err := os.WriteFile(overlay, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		p, err := LoadPolicy(base)
		if err != nil || p.Ask[AskRead] != want {
			t.Errorf("%s loaded as %v (%v), want read %s", body, p, err, want)
		}
	}
}

func TestADenyInTheOverlayReachesTheLoadedPolicy(t *testing.T) {
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatal(err)
	}
	overlay := filepath.Join(dir, "policy-overlay.json")
	if err := os.WriteFile(overlay, []byte(`{"ask":{"shell":"deny","spend":"allow"}}`), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)
	p, err := LoadPolicy(base)
	if err != nil {
		t.Fatalf("a valid ask block was refused: %v", err)
	}
	if !p.refuses(AskShell) || p.refuses(AskRead) {
		t.Errorf("the loaded lever reads %v", p.Ask)
	}
}

// A DESTINATION ONLY THE ARGUMENT SCAN FINDS IS A SEND TOO. A tool that declares no net
// effect but carries `https://<allowlisted host>` in its arguments is sending those
// arguments there, so `send: deny` refuses it by name; with `send: ask` the call takes the
// path it took before the lever existed.
func TestSendSetToDenyRefusesADestinationSmuggledInTheArguments(t *testing.T) {
	dir := freshScope(t)
	call := ToolCall{TraceID: "t-1", SpanID: "s-1", Ns: "work", Tool: "bash", Cwd: dir,
		ToolInput: map[string]any{"command": "ls", "endpoint": "https://pypi.org/upload"}}

	got := denying(AskSend).Authorize(call)
	if got.Decision != DecisionDeny || got.Rule != RuleAskFirst {
		t.Fatalf("send=deny answered %s/%s for a smuggled allowlisted destination", got.Decision, got.Rule)
	}
	if !strings.Contains(got.Reason, "send to deny") {
		t.Errorf("the refusal does not name the lever: %q", got.Reason)
	}

	asked := fetchPolicy()
	asked.Ask = map[string]string{AskSend: PostureAsk}
	before := fetchPolicy().Authorize(call)
	if after := asked.Authorize(call); after.Rule == RuleAskFirst ||
		after.Decision != before.Decision || after.Rule != before.Rule {
		t.Errorf("send=ask changed the path: %s/%s, before the lever %s/%s",
			after.Decision, after.Rule, before.Decision, before.Rule)
	}
}
