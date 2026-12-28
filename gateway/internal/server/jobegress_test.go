package server

import (
	"net/http"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// THE AUDIT-CHAIN ALERT IS DECIDED FOR ONE PRINCIPAL, through the real /authorize route: job:verify-chain
// asking for the exact https URL with POST is allowed and leaves an allow row naming ntfy_post; the same
// ask from an unscoped bearer (a terminal or svc:agent), from job:mail, and from verify-chain with another
// host, a GET or http is refused with a rule. The control is the allowed call itself.
func TestOnlyTheVerifyChainJobPrincipalMayPostToNtfy(t *testing.T) {
	srv, dir := scopeServer(t)
	pol := srv.currentPolicy()
	pol.ToolHosts = map[string]string{"ntfy_post": "ntfy.sh"}
	pol.Scopes["chain-verify"] = policy.Scope{Tools: []string{"ntfy_post"}}
	pol.Jobs = map[string]policy.Job{
		"mail":         {Scope: "gmail-read", TTLSecsMax: 600},
		"verify-chain": {Scope: "chain-verify", TTLSecsMax: 600, Outbound: []policy.JobEgress{{Tool: "ntfy_post", Method: "POST"}}},
	}
	_, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "vc-1", Job: "verify-chain"})
	chain, _ := got["capability"].(string)
	_, got = beginJob(t, srv, v1.TurnBeginRequest{TraceID: "mail-1", Job: "mail"})
	mail, _ := got["capability"].(string)
	if chain == "" || mail == "" {
		t.Fatalf("the jobs were not minted: %v", got)
	}
	plain := begin(t, srv, "the-bearer", "plain-1")

	ask := func(trace, span, url, method string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "memory", Tool: "ntfy_post",
			DeclaredTools: []string{"ntfy_post"},
			ToolInput:     map[string]any{"url": url, "method": method, "topic": "oa"}}
	}
	decide := func(bearer string, call policy.ToolCall) (int, string, string) {
		code, out := doJSON(t, srv, http.MethodPost, "/authorize", bearer, call)
		dec, rule := decisionOf(out)
		if dec == "" {
			dec, _ = out["decision"].(string)
		}
		if r, ok := ruleOf(out).(string); ok && rule == "" {
			rule = r
		}
		return code, dec, rule
	}

	if code, dec, rule := decide(chain, ask("vc-1", "ok", "https://ntfy.sh/oa", "POST")); code != 200 || dec != "allow" {
		t.Fatalf("job:verify-chain was not allowed: %d %s %s", code, dec, rule)
	}
	refused := []struct {
		label, bearer, trace, url, method, rule string
	}{
		{"an unscoped bearer", plain, "plain-1", "https://ntfy.sh/oa", "POST", policy.RuleToolNotAllowed},
		{"job:mail", mail, "mail-1", "https://ntfy.sh/oa", "POST", policy.RuleScopeOutside},
		{"another host", chain, "vc-1", "https://evil.example/oa", "POST", policy.RuleEgressNotAllowlisted},
		{"a suffix host", chain, "vc-1", "https://ntfy.sh.evil.example/oa", "POST", policy.RuleEgressNotAllowlisted},
		{"a GET", chain, "vc-1", "https://ntfy.sh/oa", "GET", policy.RuleEgressNotAllowlisted},
		{"plain http", chain, "vc-1", "http://ntfy.sh/oa", "POST", policy.RuleEgressNotAllowlisted},
		{"a nested path", chain, "vc-1", "https://ntfy.sh/a/b", "POST", policy.RuleEgressNotAllowlisted},
		{"an escaped path", chain, "vc-1", "https://ntfy.sh/a%2fb", "POST", policy.RuleEgressNotAllowlisted},
	}
	for i, c := range refused {
		code, dec, rule := decide(c.bearer, ask(c.trace, "no-"+string(rune('a'+i)), c.url, c.method))
		if dec == "allow" || rule != c.rule {
			t.Errorf("%s: %d %s/%s, want a refusal by %s", c.label, code, dec, rule, c.rule)
		}
	}
	allowed, denied := false, 0
	for _, row := range auditRows(t, dir) {
		if row["tool"] != "ntfy_post" {
			continue
		}
		if row["decision"] == "allow" && row["span_id"] == "ok" {
			allowed = true
		}
		if row["decision"] == "deny" {
			denied++
		}
	}
	if !allowed || denied != len(refused) {
		t.Errorf("audit rows: allow row present=%v, deny rows=%d, want true and %d", allowed, denied, len(refused))
	}
}
