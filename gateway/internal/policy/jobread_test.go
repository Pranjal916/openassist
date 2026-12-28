package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func fixedToday(t *testing.T, day string) {
	t.Helper()
	at, err := time.Parse("2006-01-02", day)
	if err != nil {
		t.Fatal(err)
	}
	was := jobReadNow
	jobReadNow = func() time.Time { return at.Add(15 * time.Hour) }
	t.Cleanup(func() { jobReadNow = was })
}

// The shipped policy grants audit_read to job:security-reader alone, inside its stream and its days.
// Each refusal has its control: the allowed call itself.
func TestTheShippedPolicyGrantsAuditReadToTheSecurityReaderAlone(t *testing.T) {
	fixedToday(t, "2026-10-15")
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	ask := func(principal, scope, stream, day string, declared ...string) Decision {
		return p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: "audit_read",
			DeclaredTools: declared, Principal: principal, Scope: scope,
			ToolInput: map[string]any{"stream": stream, "day": day}})
	}
	const reader, scope = "job:security-reader", "audit-read"
	for _, day := range []string{"2026-10-15", "2026-10-14"} {
		if d := ask(reader, scope, "decisions", day, "audit_read"); d.Decision != DecisionAllow {
			t.Fatalf("control: the reader was refused %s: %s %s", day, d.Rule, d.Reason)
		}
	}
	for label, c := range map[string]struct{ principal, scope, stream, day, rule string }{
		"a chat turn (svc:agent)":               {"svc:agent", "", "decisions", "2026-10-14", RuleToolNotAllowed},
		"the console's own principal":           {"svc:console", "", "decisions", "2026-10-14", RuleToolNotAllowed},
		"a terminal":                            {"", "", "decisions", "2026-10-14", RuleToolNotAllowed},
		"another job":                           {"job:verify-chain", "chain-verify", "decisions", "2026-10-14", RuleToolNotAllowed},
		"the reader's name under another scope": {reader, "gmail-read", "decisions", "2026-10-14", RuleToolNotAllowed},
		"a stream the row does not list":        {reader, scope, "vault", "2026-10-14", RuleScopeOutside},
		"no stream":                             {reader, scope, "", "2026-10-14", RuleScopeOutside},
		"a day older than the row allows":       {reader, scope, "decisions", "2026-10-13", RuleScopeOutside},
		"a day in the future":                   {reader, scope, "decisions", "2026-10-16", RuleScopeOutside},
		"a day that is not a date":              {reader, scope, "decisions", "yesterday", RuleScopeOutside},
		"a range instead of a day":              {reader, scope, "decisions", "2026-10-14/2026-10-15", RuleScopeOutside},
	} {
		d := ask(c.principal, c.scope, c.stream, c.day, "audit_read")
		if d.Decision != DecisionDeny || d.Rule != c.rule {
			t.Errorf("%s: %s/%s, want deny by %s", label, d.Decision, d.Rule, c.rule)
		}
	}
	for label, declared := range map[string][]string{"nothing declared": nil, "another tool declared": {"recall_output"}} {
		d := ask(reader, scope, "decisions", "2026-10-14", declared...)
		if d.Decision != DecisionDeny || d.Rule != RuleToolNotDeclared {
			t.Errorf("%s: %s/%s, want deny by %s", label, d.Decision, d.Rule, RuleToolNotDeclared)
		}
	}
	if contains(p.Allow, "audit_read") {
		t.Error("audit_read is on the global allow list, which would grant it to every caller")
	}
}

func TestAJobReadsRowIsValidatedAtLoad(t *testing.T) {
	raw := shippedPolicyText(t)
	for label, edit := range map[string][2]string{
		"a scope that does not list the tool": {`"tools": ["recall_output", "audit_read"]`, `"tools": ["recall_output"]`},
		"no stream":                           {`"streams": ["decisions"]`, `"streams": []`},
		"a negative window":                   {`"days_back_max": 1`, `"days_back_max": -1`},
	} {
		if !strings.Contains(raw, edit[0]) {
			t.Fatalf("%s: the shipped policy no longer carries %q", label, edit[0])
		}
		if _, err := loadFromText(t, strings.Replace(raw, edit[0], edit[1], 1)); err == nil {
			t.Errorf("%s was accepted", label)
		}
	}
	granted := strings.Replace(raw, `"allow": [`, `"allow": ["audit_read", `, 1)
	if granted == raw {
		t.Fatal("the shipped policy no longer has an allow list to put the tool on")
	}
	if _, err := loadFromText(t, granted); err == nil {
		t.Error("a read tool on the global allow list was accepted")
	}
	if _, err := loadFromText(t, raw); err != nil {
		t.Fatalf("control: the shipped policy no longer loads: %v", err)
	}
}

// The request the Python reader really sends (core/security/audit_read.py), pinned as a fixture both sides
// read: tests/security/test_audit_read.py asserts the ask's shape equals it, and this is the gateway's
// decision on that exact shape under the shipped policy.
func TestTheRequestTheReaderSendsIsTheOneTheShippedPolicyAllows(t *testing.T) {
	fixedToday(t, "2026-10-15")
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "audit-read-ask.json"))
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
		Principal: "job:security-reader", Scope: "audit-read"}
	if d := p.Authorize(call); d.Decision != DecisionAllow {
		t.Fatalf("the reader's own request was refused: %s %s", d.Rule, d.Reason)
	}
	call.Principal, call.Scope = "svc:agent", ""
	if d := p.Authorize(call); d.Decision != DecisionDeny {
		t.Fatalf("control: the same request from a chat turn was %s", d.Decision)
	}
}
