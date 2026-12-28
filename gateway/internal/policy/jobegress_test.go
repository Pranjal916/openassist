package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The shipped policy grants ntfy_post to job:verify-chain alone. Each refusal has its control: the
// allowed call itself.
func TestTheShippedPolicyGrantsNtfyPostToTheVerifyChainJobAlone(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	ask := func(principal, scope, url, method string) Decision {
		return p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: "ntfy_post",
			DeclaredTools: []string{"ntfy_post"}, Principal: principal, Scope: scope,
			ToolInput: map[string]any{"url": url, "method": method, "topic": "oa"}})
	}
	const good = "https://ntfy.sh/oa"
	if d := ask("job:verify-chain", "chain-verify", good, "POST"); d.Decision != DecisionAllow {
		t.Fatalf("control: job:verify-chain was refused: %s %s", d.Rule, d.Reason)
	}
	for label, c := range map[string]struct{ principal, scope, url, method, rule string }{
		"svc:agent":  {"svc:agent", "", good, "POST", RuleToolNotAllowed},
		"a terminal": {"", "", good, "POST", RuleToolNotAllowed},
		"job:mail":   {"job:mail", "gmail-read", good, "POST", RuleToolNotAllowed},
		"a claimed principal under the wrong scope": {"job:verify-chain", "gmail-read", good, "POST", RuleToolNotAllowed},
		"another host":   {"job:verify-chain", "chain-verify", "https://example.com/oa", "POST", RuleEgressNotAllowlisted},
		"a GET":          {"job:verify-chain", "chain-verify", good, "GET", RuleEgressNotAllowlisted},
		"http":           {"job:verify-chain", "chain-verify", "http://ntfy.sh/oa", "POST", RuleEgressNotAllowlisted},
		"a userinfo url": {"job:verify-chain", "chain-verify", "https://u:p" + "@" + "ntfy.sh/oa", "POST", RuleEgressNotAllowlisted},
		"a query":        {"job:verify-chain", "chain-verify", good + "?x=1", "POST", RuleEgressNotAllowlisted},
	} {
		d := ask(c.principal, c.scope, c.url, c.method)
		if d.Decision != DecisionDeny || d.Rule != c.rule {
			t.Errorf("%s: %s/%s, want deny by %s", label, d.Decision, d.Rule, c.rule)
		}
	}
	for label, declared := range map[string][]string{"nothing declared": nil, "another tool declared": {"recall_output"}} {
		d := p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: "ntfy_post", DeclaredTools: declared,
			Principal: "job:verify-chain", Scope: "chain-verify",
			ToolInput: map[string]any{"url": good, "method": "POST", "topic": "oa"}})
		if d.Decision != DecisionDeny || d.Rule != RuleToolNotDeclared {
			t.Errorf("%s: %s/%s, want deny by %s", label, d.Decision, d.Rule, RuleToolNotDeclared)
		}
	}
	if contains(p.Allow, "ntfy_post") {
		t.Error("ntfy_post is on the global allow list, which would grant it to every caller")
	}
}

func TestAJobOutboundRowIsValidatedAtLoad(t *testing.T) {
	raw := shippedPolicyText(t)
	for label, edit := range map[string][2]string{
		"a tool with no declared host":   {`"ntfy_post": "ntfy.sh"`, `"other_tool": "ntfy.sh"`},
		"a verb that is not allowed":     {`"method": "POST"`, `"method": "DELETE"`},
		"a tool the scope does not list": {`"tools": ["recall_output", "ntfy_post"]`, `"tools": ["recall_output"]`},
	} {
		if !strings.Contains(raw, edit[0]) {
			t.Fatalf("%s: the shipped policy no longer carries %q", label, edit[0])
		}
		if _, err := loadFromText(t, strings.Replace(raw, edit[0], edit[1], 1)); err == nil {
			t.Errorf("%s was accepted", label)
		}
	}
	if _, err := loadFromText(t, raw); err != nil {
		t.Fatalf("control: the shipped policy no longer loads: %v", err)
	}
}

func shippedPolicyText(t *testing.T) string {
	t.Helper()
	raw, err := os.ReadFile(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

// loadFromText loads policy text beside the shipped connector manifests.
func loadFromText(t *testing.T, text string) (*Policy, error) {
	t.Helper()
	dir := t.TempDir()
	copyShippedConnectors(t, dir)
	path := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	return LoadPolicy(path)
}

// The request the Python job really sends (core/jobs/ntfy.py), pinned as a fixture both sides read:
// tests/jobs/test_verify_chain_job.py asserts the job's ask equals it, and this is the gateway's decision
// on that exact shape under the shipped policy.
func TestTheRequestTheJobSendsIsTheOneTheShippedPolicyAllows(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "ntfy-post-ask.json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Tool          string         `json:"tool"`
		Ns            string         `json:"ns"`
		DeclaredTools []string       `json:"declared_tools"`
		ToolInput     map[string]any `json:"tool_input"`
	}
	if err := json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	call := ToolCall{TraceID: "t", SpanID: "s", Ns: fixture.Ns, Tool: fixture.Tool,
		DeclaredTools: fixture.DeclaredTools, ToolInput: fixture.ToolInput, Unattended: true,
		Principal: "job:verify-chain", Scope: "chain-verify"}
	if d := p.Authorize(call); d.Decision != DecisionAllow {
		t.Fatalf("the job's own request was refused: %s %s", d.Rule, d.Reason)
	}
	call.Principal, call.Scope = "svc:agent", ""
	if d := p.Authorize(call); d.Decision != DecisionDeny {
		t.Fatalf("control: the same request from svc:agent was %s", d.Decision)
	}
}

// A path is matched whole or not at all: the forms a server could read as another path are refused rather than
// decoded. The control is the clean path.
func TestCanonicalPathRefusesWhatAServerCouldReadAsAnotherPath(t *testing.T) {
	if !CanonicalPath("/v1/things/") || !CanonicalPath("/topic") {
		t.Fatal("control: a clean path was refused")
	}
	for _, p := range []string{"", "v1/x", "/v1/../admin", "/v1/./x", "/v1/%2e%2e/admin", "/v1//x", `/v1\x`, "/v1/..;/admin",
		"/v1/.;/x", "/v1/a;b/x", "/v1/x?y", "/v1/x#y", "/v1/x y"} {
		if CanonicalPath(p) {
			t.Errorf("%q was taken as canonical", p)
		}
	}
}
