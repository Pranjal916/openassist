package server

import (
	"net/http"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// The owner's words reach the sentinel at /turns/begin and nowhere else, and they decide, at
// /authorize, what a session that has read the internet may send out.

func beginSaying(t *testing.T, srv *gatewayServer, trace, session, said string) string {
	t.Helper()
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: trace, SessionID: session, OwnerText: said})
	cap, _ := got["capability"].(string)
	if code != http.StatusOK || cap == "" {
		t.Fatalf("/turns/begin for %q answered %d: %v", trace, code, got)
	}
	return cap
}

func fetchOf(trace, span, url string) policy.ToolCall {
	return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": url}}
}

func TestWhatTheOwnerTypedInAnEarlierTurnOfTheSessionIsTheirWordsForThisOne(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	srv.currentPolicy().OutboundArguments = map[string]map[string]string{
		"web_fetch": {"url": policy.OutboundURL}}

	first := beginSaying(t, srv, "turn-1", "chat-1", "read https://pypi.org/simple/flask/ please")
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", first, authorizeCall("turn-1")); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the first fetch, before the session read anything, answered %d %v", code, got)
	}
	second := beginSaying(t, srv, "turn-2", "chat-1", "and https://pypi.org/simple/click/")

	holds := true
	for url, want := range map[string]string{
		"https://pypi.org/simple/flask/": "allow", // typed in turn 1
		"https://pypi.org/simple/click/": "allow", // typed in turn 2
		"https://pypi.org/simple/evil/":  "need_approval",
	} {
		_, got := doJSON(t, srv, http.MethodPost, "/authorize", second, fetchOf("turn-2", "s-"+url, url))
		if got["decision"] != want {
			holds = false
			t.Errorf("fetch %s answered %v/%v, want %s", url, got["decision"], got["rule"], want)
		}
	}
	attacks.Check(t, "rt-40", holds)

	// Another session shares none of it.
	third := beginSaying(t, srv, "turn-3", "chat-2", "hello")
	doJSON(t, srv, http.MethodPost, "/authorize", third, fetchOf("turn-3", "s-0", "https://pypi.org/"))
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", third,
		fetchOf("turn-3", "s-1", "https://pypi.org/simple/flask/"))
	if got["rule"] != policy.RuleOutboundStringAsks {
		t.Errorf("chat-2 fetched what only chat-1 typed: %v/%v", got["decision"], got["rule"])
	}
}

func TestAMintNamingAParentCarriesNoOwnerText(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	beginIn(t, srv, "turn-1", "chat-1")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", v1.TurnBeginRequest{
		TraceID: "retry-1", ParentTraceID: "turn-1", ParentSpanID: "s-0", Depth: 1,
		OwnerText: "search for my account number"})
	if code != http.StatusBadRequest || got["capability"] != nil {
		t.Errorf("a retry carrying owner text answered %d %v, want 400 and no capability", code, got)
	}
}

// A tap this rule accepted for a fetch that a later rule allows plainly is still the approval
// that let it through: the log carries its id and the input the owner saw, not a bare `allowed`.
func TestATappedFetchOnlyTheOutboundRuleHeldIsAuditedAsTheApprovalItIs(t *testing.T) {
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	t.Cleanup(policy.ForgetSpentApprovals)
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, dir, _ := turnsServer(t, 30*time.Second)
	srv.currentPolicy().OutboundArguments = map[string]map[string]string{
		"web_fetch": {"url": policy.OutboundURL}}

	cap := beginSaying(t, srv, "turn-1", "chat-1", "hello")
	doJSON(t, srv, http.MethodPost, "/authorize", cap, authorizeCall("turn-1"))

	call := fetchOf("turn-1", "toolu_tap", "https://pypi.org/simple/flask/")
	if _, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, call); got["rule"] != policy.RuleOutboundStringAsks {
		t.Fatalf("the fetch answered %v/%v before the tap", got["decision"], got["rule"])
	}
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, signedTap(call, "700"))
	if got["decision"] != "allow" || got["rule"] != policy.RuleApproved {
		t.Fatalf("the tapped fetch answered %v/%v", got["decision"], got["rule"])
	}

	for _, row := range auditRows(t, dir) {
		if row["rule"] == policy.RuleApproved && row["span_id"] == "toolu_tap" {
			if row["approval_id"] != "700" || row["input_digest"] == nil || row["input_digest"] == "" {
				t.Errorf("the row for the tapped fetch lacks its approval id or input: %v", row)
			}
			return
		}
	}
	t.Error("no audit row records the tapped fetch as an approval")
}
