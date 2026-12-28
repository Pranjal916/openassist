package server

import (
	"net/http"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// THE AUDIT READ IS DECIDED FOR ONE PRINCIPAL, through the real /authorize route: job:security-reader naming
// the decision stream and a day in its window is allowed and leaves an allow row naming audit_read; the same
// ask from an unscoped bearer (a chat turn or a terminal) and from job:mail is refused, and the reader asking
// for another stream or a day outside its window is refused too. The control is the allowed call itself.
func TestOnlyTheSecurityReaderJobPrincipalMayReadTheAudit(t *testing.T) {
	srv, dir := scopeServer(t)
	pol := srv.currentPolicy()
	pol.Scopes["audit-read"] = policy.Scope{Tools: []string{"audit_read"}}
	pol.Jobs = map[string]policy.Job{
		"mail": {Scope: "gmail-read", TTLSecsMax: 600},
		"security-reader": {Scope: "audit-read", TTLSecsMax: 600,
			Reads: []policy.JobRead{{Tool: "audit_read", Streams: []string{"decisions"}, DaysBackMax: 1}}},
	}
	_, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: "sr-1", Job: "security-reader"})
	reader, _ := got["capability"].(string)
	_, got = beginJob(t, srv, v1.TurnBeginRequest{TraceID: "mail-1", Job: "mail"})
	mail, _ := got["capability"].(string)
	if reader == "" || mail == "" {
		t.Fatalf("the jobs were not minted: %v", got)
	}
	plain := begin(t, srv, "the-bearer", "plain-1")
	today := time.Now().UTC().Format("2006-01-02")
	old := time.Now().UTC().AddDate(0, 0, -9).Format("2006-01-02")

	ask := func(trace, span, stream, day string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "memory", Tool: "audit_read",
			DeclaredTools: []string{"audit_read"}, ToolInput: map[string]any{"stream": stream, "day": day}}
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

	if code, dec, rule := decide(reader, ask("sr-1", "ok", "decisions", today)); code != 200 || dec != "allow" {
		t.Fatalf("job:security-reader was not allowed: %d %s %s", code, dec, rule)
	}
	refused := []struct {
		label, bearer, trace, stream, day, rule string
	}{
		{"a chat turn or terminal (an unscoped bearer)", plain, "plain-1", "decisions", today, policy.RuleToolNotAllowed},
		{"job:mail", mail, "mail-1", "decisions", today, policy.RuleScopeOutside},
		{"another stream", reader, "sr-1", "vault", today, policy.RuleScopeOutside},
		{"a day outside the window", reader, "sr-1", "decisions", old, policy.RuleScopeOutside},
	}
	for i, c := range refused {
		code, dec, rule := decide(c.bearer, ask(c.trace, "no-"+string(rune('a'+i)), c.stream, c.day))
		if dec == "allow" || rule != c.rule {
			t.Errorf("%s: %d %s/%s, want a refusal by %s", c.label, code, dec, rule, c.rule)
		}
	}
	allowed, denied := false, 0
	for _, row := range auditRows(t, dir) {
		if row["tool"] != "audit_read" {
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
