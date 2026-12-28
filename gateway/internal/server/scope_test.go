package server

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// scopeServer is the standing server with one notes scope defined: it may read a note and search nothing.
func scopeServer(t *testing.T) (*gatewayServer, string) {
	t.Helper()
	srv, dir, _ := standingServer(t)
	pol := srv.currentPolicy()
	pol.Allow = append(pol.Allow, "memory_read", "memory_search")
	pol.Scopes = map[string]policy.Scope{"notes-read": {Tools: []string{"memory_read"}}}
	return srv, dir
}

func beginScoped(t *testing.T, srv *gatewayServer, trace, scope string) string {
	t.Helper()
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: trace, Scope: scope})
	tok, _ := got["capability"].(string)
	if code != http.StatusOK || tok == "" {
		t.Fatalf("/turns/begin for %q scope %q answered %d: %v", trace, scope, code, got)
	}
	return tok
}

func noteRead(trace, span string) policy.ToolCall {
	return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "memory_read",
		ToolInput: map[string]any{"path": "notes/a.md"}}
}

func noteSearch(trace, span string) policy.ToolCall {
	return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "memory_search",
		ToolInput: map[string]any{"query": "x"}}
}

func ruleOf(got map[string]any) any {
	if d, ok := got["decision"].(map[string]any); ok {
		return d["rule"]
	}
	return got["rule"]
}

// A SCOPED CAPABILITY'S OUT-OF-SCOPE CALL IS REFUSED ON EVERY ROUTE that takes a capability:
// /authorize and /execute each answer 403 scope-outside and leave a deny row under the
// capability's own queue. The controls are the same calls under an
// unscoped capability (not refused by the scope check) and the in-scope call under the scoped one.
func TestACapabilityIsRefusedOutsideItsScopeOnEveryRoute(t *testing.T) {
	srv, dir := scopeServer(t)
	holds := true
	scoped := beginScoped(t, srv, "scoped-1", "notes-read")
	free := begin(t, srv, "the-bearer", "free-1")

	refused := func(label, path, bearer string, call policy.ToolCall) {
		t.Helper()
		code, got := doJSON(t, srv, http.MethodPost, path, bearer, call)
		if code != http.StatusForbidden || ruleOf(got) != policy.RuleScopeOutside {
			t.Errorf("%s: %s = %d/%v, want 403/%s", label, path, code, ruleOf(got), policy.RuleScopeOutside)
			holds = false
		}
	}
	notScopeRefused := func(label, path, bearer string, call policy.ToolCall) {
		t.Helper()
		_, got := doJSON(t, srv, http.MethodPost, path, bearer, call)
		if ruleOf(got) == policy.RuleScopeOutside {
			t.Errorf("%s: %s was refused by the scope check", label, path)
			holds = false
		}
	}
	fetch := func(trace, span string) policy.ToolCall { return standingFetch(trace, span) }

	for _, path := range []string{"/authorize", "/execute"} {
		refused("a tool outside the scope", path, scoped, fetch("scoped-1", "out-"+path))
		refused("a note search outside the scope", path, scoped, noteSearch("scoped-1", "cal-"+path))
		// CONTROLS: the same calls unscoped, and the in-scope call scoped.
		notScopeRefused("the same tool, unscoped", path, free, fetch("free-1", "free-"+path))
		notScopeRefused("the same search, unscoped", path, free, noteSearch("free-1", "freecal-"+path))
		notScopeRefused("the scope's own tool", path, scoped, noteRead("scoped-1", "in-"+path))
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", scoped,
		noteRead("scoped-1", "in-allow")); code != http.StatusOK {
		t.Errorf("the in-scope note read was not served: %d %v", code, got)
		holds = false
	}

	// AUDITED: one deny row per refusal, under the rule, never the standing bearer's key.
	seen := map[string]bool{}
	for _, row := range auditRows(t, dir) {
		if row["rule"] == policy.RuleScopeOutside && row["decision"] == "deny" {
			seen[row["tool"].(string)] = true
		}
	}
	for _, tool := range []string{"web_fetch", "memory_search"} {
		if !seen[tool] {
			t.Errorf("no %s audit row for %s", policy.RuleScopeOutside, tool)
			holds = false
		}
	}
	if callers := auditCallersFor(t, dir, "out-/authorize"); len(callers) == 0 || callers[0] == "bearer:trusted" {
		t.Errorf("the refusal was audited under %v, want the capability's own queue", callers)
		holds = false
	}
	attacks.Check(t, "idn-08", holds)
}

// A CHILD MINTED FROM A SCOPED PARENT IS SCOPED THE SAME, and so is a /turns/begin re-mint of the
// live scoped trace, and the principal is the hop caller's. Controls: an unscoped parent's child is
// unscoped, a re-mint naming another scope is refused, and a scope the policy lacks mints nothing.
func TestAChildAndAReMintKeepTheirScope(t *testing.T) {
	srv, _ := scopeServer(t)
	srv.currentPolicy().Scopes["other"] = policy.Scope{Tools: []string{"memory_search"}}
	holds := true
	parent := beginScoped(t, srv, "parent-1", "notes-read")
	if g, ok := srv.capabilities.Grant(parent, srv.turnGrace); !ok || g.Scope != "notes-read" || g.Principal != "svc:trusted" {
		t.Fatalf("the parent's grant = %+v %v, want gmail-read by svc:trusted", g, ok)
	}

	// The mint names the hop caller.
	if code := doJSONAs(t, srv, "web", "/turns/begin", "the-bearer", `{"trace_id":"by-web"}`); code != http.StatusOK {
		t.Fatalf("a begin from web: %d", code)
	}

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parent,
		map[string]any{"trace_id": "child-1", "parent_span_id": "s-1"})
	child, _ := got["capability"].(string)
	if code != http.StatusOK || child == "" {
		t.Fatalf("minting a child: %d %v", code, got)
	}
	if g, _ := srv.capabilities.Grant(child, srv.turnGrace); g.Scope != "notes-read" || g.Principal != "svc:trusted" {
		t.Errorf("the child's grant = %+v, want its parent's", g)
		holds = false
	}
	outside := standingFetch("child-1", "c-out")
	outside.ParentTraceID, outside.ParentSpanID = "parent-1", "s-1"
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", child, outside); code != http.StatusForbidden ||
		ruleOf(got) != policy.RuleScopeOutside {
		t.Errorf("the child's out-of-scope call = %d/%v, want 403/%s", code, ruleOf(got), policy.RuleScopeOutside)
		holds = false
	}
	// A re-mint, with no scope asked or with the same one, keeps it.
	for _, scope := range []string{"", "notes-read"} {
		again := beginScoped(t, srv, "parent-1", scope)
		if g, _ := srv.capabilities.Grant(again, srv.turnGrace); g.Scope != "notes-read" {
			t.Errorf("a re-mint asking scope %q dropped the scope: %+v", scope, g)
			holds = false
		}
		if code, got := doJSON(t, srv, http.MethodPost, "/authorize", again, standingFetch("parent-1", "r-"+scope)); code != http.StatusForbidden ||
			ruleOf(got) != policy.RuleScopeOutside {
			t.Errorf("the re-minted capability served an out-of-scope call: %d/%v", code, ruleOf(got))
			holds = false
		}
	}
	// ENDED, THEN RE-MINTED: the lineage remembers it.
	srv.capabilities.End("parent-1")
	if g, _ := srv.capabilities.Grant(beginScoped(t, srv, "parent-1", ""), srv.turnGrace); g.Scope != "notes-read" {
		t.Errorf("a re-mint after the end dropped the scope: %+v", g)
		holds = false
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "parent-1", Scope: "other"}); code != http.StatusConflict {
		t.Errorf("a re-mint swapping the scope answered %d, want 409", code)
		holds = false
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "nobody-1", Scope: "no-such-scope"}); code != http.StatusBadRequest || srv.capabilities.Known("nobody-1") {
		t.Errorf("an undefined scope minted (%d) or was remembered", code)
		holds = false
	}

	// THE SECOND CHILD DOOR: a fresh trace /turns/begin names a scoped parent for, asking no scope,
	// inherits the parent's; asking another is refused; the same one is fine.
	code, got = doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "begun-child", ParentTraceID: "parent-1", ParentSpanID: "s-2", Depth: 1})
	begunChild, _ := got["capability"].(string)
	if g, ok := srv.capabilities.Grant(begunChild, srv.turnGrace); code != http.StatusOK || !ok || g.Scope != "notes-read" {
		t.Errorf("a /turns/begin child of a scoped parent = %d %+v, want scope gmail-read", code, g)
		holds = false
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "begun-other", ParentTraceID: "parent-1", ParentSpanID: "s-3", Depth: 1,
			Scope: "other"}); code != http.StatusConflict || srv.capabilities.Known("begun-other") {
		t.Errorf("a /turns/begin child naming another scope than its parent's = %d, want 409 and nothing minted", code)
		holds = false
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "begun-same", ParentTraceID: "parent-1", ParentSpanID: "s-4", Depth: 1,
			Scope: "notes-read"}); code != http.StatusOK {
		t.Errorf("a child naming its parent's own scope = %d, want 200", code)
		holds = false
	}

	// CONTROL: an unscoped parent's child is unscoped, and nothing is refused by scope.
	free := begin(t, srv, "the-bearer", "free-p")
	_, got = doJSON(t, srv, http.MethodPost, "/turns/child", free,
		map[string]any{"trace_id": "free-c", "parent_span_id": "s-1"})
	freeChild, _ := got["capability"].(string)
	if g, ok := srv.capabilities.Grant(freeChild, srv.turnGrace); !ok || g.Scope != "" {
		t.Errorf("an unscoped parent's child = %+v %v, want unscoped", g, ok)
		holds = false
	}
	attacks.Check(t, "idn-08", holds)
}

// A /RELOAD THAT REMOVES A LIVE CAPABILITY'S SCOPE REFUSES ITS CALLS: the capability stores the
// scope's name and the entry is read from the policy in force, so the capability fails closed
// rather than falling back to unscoped. Controls: before the reload the in-scope call is served,
// an unscoped capability is untouched by the reload, and a reload that edits the entry (drops the
// tool) narrows the live capability at once.
func TestAReloadThatRemovesAScopeFailsItsCapabilitiesClosed(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	config := filepath.Join(dir, "policy.json")
	write := func(scopes map[string]any) {
		doc := map[string]any{
			"version": 6, "max_live_caller_keys": 64, "per_caller_queue_depth": 4,
			"max_subagent_depth": 1, "max_subagent_slots": 2, "agent": map[string]any{},
			"max_action_len": 16384, "run_grant_ttl_secs": 1200, "egress_allowlist": []string{"pypi.org"},
			"allow":      []string{"memory_read", "memory_search"},
			"namespaces": map[string]any{"work": map[string]any{}},
		}
		if scopes != nil {
			doc["scopes"] = scopes
		}
		body, _ := json.Marshal(doc)
		if err := os.WriteFile(config, body, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(map[string]any{"notes-read": map[string]any{"tools": []string{"memory_read", "memory_search"}}})
	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatal(err)
	}
	srv, _ := executeServer(t, dir, pol, false)
	srv.policyPath = config
	holds := true

	scoped := beginScoped(t, srv, "scoped-r", "notes-read")
	free := begin(t, srv, "the-bearer", "free-r")
	read := func(tok, trace, span string) (int, any) {
		code, got := doJSON(t, srv, http.MethodPost, "/authorize", tok, noteRead(trace, span))
		return code, ruleOf(got)
	}
	reload := func() int {
		code, got := doJSON(t, srv, http.MethodPost, "/reload", "the-bearer", map[string]any{})
		if code != http.StatusOK {
			t.Logf("reload: %v", got)
		}
		return code
	}
	if code, rule := read(scoped, "scoped-r", "before"); code != http.StatusOK {
		t.Fatalf("before the reload the in-scope call was refused: %d/%v", code, rule)
	}

	// An edit to the entry narrows the live capability at once.
	write(map[string]any{"notes-read": map[string]any{"tools": []string{"memory_search"}}})
	if reload() != http.StatusOK {
		t.Fatal("the narrowing reload was refused")
	}
	if code, rule := read(scoped, "scoped-r", "narrowed"); code != http.StatusForbidden || rule != policy.RuleScopeOutside {
		t.Errorf("after the entry dropped memory_read the call = %d/%v, want 403/%s", code, rule, policy.RuleScopeOutside)
		holds = false
	}

	// Removing the scope outright: the capability may do nothing, not everything.
	write(nil)
	if reload() != http.StatusOK {
		t.Fatal("the removing reload was refused")
	}
	if _, ok := srv.currentPolicy().Scopes["notes-read"]; ok {
		t.Fatal("the reload did not drop the scope")
	}
	for _, span := range []string{"removed-1", "removed-2"} {
		if code, rule := read(scoped, "scoped-r", span); code != http.StatusForbidden || rule != policy.RuleScopeOutside {
			t.Errorf("after the scope was removed the call = %d/%v, want 403/%s", code, rule, policy.RuleScopeOutside)
			holds = false
		}
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", scoped,
		noteSearch("scoped-r", "removed-mem")); code != http.StatusForbidden || ruleOf(got) != policy.RuleScopeOutside {
		t.Errorf("even a tool the scope once listed is refused after removal: %d/%v", code, ruleOf(got))
		holds = false
	}
	// CONTROL: the unscoped capability is not touched by the reload.
	if code, rule := read(free, "free-r", "free-after"); code != http.StatusOK {
		t.Errorf("the unscoped control was refused after the reload: %d/%v", code, rule)
		holds = false
	}
	attacks.Check(t, "idn-08", holds)
}
