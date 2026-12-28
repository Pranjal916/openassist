package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// GET /grants and POST /grants/revoke on the sentinel: the Approvals page's list and revoke, behind
// the standing bearer like /grants/release, and a revoke means the next call asks again.

func listGrants(t *testing.T, srv *gatewayServer, method, bearer string) (int, v1.GrantsResponse) {
	t.Helper()
	r := httptest.NewRequest(method, "/grants", nil)
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.GrantsResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("the list answer is not JSON: %q", w.Body.String())
	}
	return w.Code, got
}

func revoke(t *testing.T, srv *gatewayServer, method, bearer, body string) (int, v1.RevokeResponse) {
	t.Helper()
	r := httptest.NewRequest(method, "/grants/revoke", strings.NewReader(body))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.RevokeResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("the revoke answer is not JSON: %q", w.Body.String())
	}
	return w.Code, got
}

func TestAGrantIsListedAndARevokedOneAsksAgain(t *testing.T) {
	srv, _, scratch := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1,
		Allow: []string{"web_fetch"}, EgressAllowlist: []string{"pypi.org"},
		Ask: map[string]string{policy.AskRead: policy.PostureAsk}})
	fetch := func(span, url string) policy.ToolCall {
		return policy.ToolCall{TraceID: "t-1", SpanID: span, Ns: "work", Tool: "web_fetch",
			Cwd: scratch, ToolInput: map[string]any{"url": url}}
	}
	if code, got := listGrants(t, srv, http.MethodGet, "the-bearer"); code != http.StatusOK || len(got.Grants) != 0 {
		t.Fatalf("an untapped gateway listed %d grants (%d)", len(got.Grants), code)
	}
	expect(t, srv, runTap(fetch("s-1", "https://example.com/"), "41"), "allow",
		policy.RuleApproved, "the tapped read")

	// THE BEARER, like /grants/release's.
	if code, _ := listGrants(t, srv, http.MethodGet, ""); code != http.StatusUnauthorized {
		t.Errorf("a list with no bearer answered %d", code)
	}
	if code, _ := listGrants(t, srv, http.MethodPost, "the-bearer"); code != http.StatusMethodNotAllowed {
		t.Errorf("a list by POST answered %d", code)
	}
	code, got := listGrants(t, srv, http.MethodGet, "the-bearer")
	if code != http.StatusOK || len(got.Grants) != 2 {
		t.Fatalf("one fetch tap listed %d grants (%d); the host and the call were granted", len(got.Grants), code)
	}
	var host v1.Grant
	for _, g := range got.Grants {
		if g.Scope != policy.ScopeRun || g.Until <= g.GrantedAt || g.ID == "" {
			t.Errorf("a conversation's grant lists as %+v", g)
		}
		if g.ApprovalID != "41" || g.LastUsed != 0 {
			t.Errorf("an unrepeated grant lists approval %q, last used %d", g.ApprovalID, g.LastUsed)
		}
		if g.What == "web_fetch · example.com" {
			host = g
		}
	}
	if host.ID == "" {
		t.Fatalf("the host grant is not listed by its host: %+v", got.Grants)
	}

	if code, _ := revoke(t, srv, http.MethodPost, "", `{"id":"`+host.ID+`"}`); code != http.StatusUnauthorized {
		t.Errorf("a revoke with no bearer answered %d", code)
	}
	if code, _ := revoke(t, srv, http.MethodGet, "the-bearer", ""); code != http.StatusMethodNotAllowed {
		t.Errorf("a revoke by GET answered %d", code)
	}
	if code, r := revoke(t, srv, http.MethodPost, "the-bearer", `{"id":"not-a-grant"}`); code != http.StatusNotFound || r.Revoked {
		t.Errorf("a revoke of an unknown id answered %d (revoked %v); want 404", code, r.Revoked)
	}
	if code, r := revoke(t, srv, http.MethodPost, "the-bearer", `{"id":"`+host.ID+`"}`); code != http.StatusOK || !r.Revoked {
		t.Fatalf("revoking the host grant answered %d (revoked %v)", code, r.Revoked)
	}
	if _, after := listGrants(t, srv, http.MethodGet, "the-bearer"); len(after.Grants) != 1 {
		t.Errorf("after one revoke %d grants are listed, want 1", len(after.Grants))
	}
	expect(t, srv, fetch("s-2", "https://example.com/next"), "need_approval",
		policy.RuleEgressAsks, "the same host after its grant was revoked")
}
