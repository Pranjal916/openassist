package server

import (
	"net/http"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// childServer is scopeServer with a second scope beside the notes scope and a narrower one inside it, so a
// child can be narrower than, equal to, or beside its parent's.
func childServer(t *testing.T) *gatewayServer {
	t.Helper()
	srv, _ := scopeServer(t)
	pol := srv.currentPolicy()
	pol.Scopes["notes-read"] = policy.Scope{Tools: []string{"memory_read", "memory_search"}}
	pol.Scopes["fetch-read"] = policy.Scope{Tools: []string{"web_fetch"}}
	pol.Scopes["memory-only"] = policy.Scope{Tools: []string{"memory_read"}}
	return srv
}

func spawn(t *testing.T, srv *gatewayServer, parent, trace, scope string) (int, map[string]any) {
	t.Helper()
	return doJSON(t, srv, http.MethodPost, "/turns/child", parent,
		v1.TurnChildRequest{TraceID: trace, ParentSpanID: "sp-1", Scope: scope})
}

// A CHILD STATED A SCOPE IS HELD TO IT: with scope notes-read it is refused scope-outside for a
// web fetch, a shell and a spawn, and its note read passes the scope check. The
// control is a child that states no scope, which inherits its (unscoped) parent's and is not
// refused by the scope check at all.
func TestANotesOnlyChildIsRefusedOutsideItsScope(t *testing.T) {
	srv := childServer(t)
	holds := true
	parent := begin(t, srv, "the-bearer", "parent-1")
	code, got := spawn(t, srv, parent, "kid-notes", "notes-read")
	kid, _ := got["capability"].(string)
	if code != http.StatusOK || kid == "" {
		t.Fatalf("the scoped child was not minted: %d %v", code, got)
	}
	free := spawnChild(t, srv, parent, "kid-free", "sp-1")

	lineage := func(c policy.ToolCall) policy.ToolCall {
		c.ParentTraceID, c.ParentSpanID, c.Depth = "parent-1", "sp-1", 1
		return c
	}
	calls := map[string]policy.ToolCall{
		"a web fetch": lineage(standingFetch("kid-notes", "s-cal")),
		"a shell":     lineage(policy.ToolCall{TraceID: "kid-notes", SpanID: "s-sh", Ns: "work", Tool: "Bash", ToolInput: map[string]any{"command": "ls"}}),
		"a spawn":     lineage(policy.ToolCall{TraceID: "kid-notes", SpanID: "s-sp", Ns: "work", Tool: "spawn", ToolInput: map[string]any{"prompt": "x"}}),
	}
	for label, call := range calls {
		c, out := doJSON(t, srv, http.MethodPost, "/authorize", kid, call)
		if c != http.StatusForbidden || ruleOf(out) != policy.RuleScopeOutside {
			t.Errorf("%s by the notes-only child = %d/%v, want 403/%s", label, c, ruleOf(out), policy.RuleScopeOutside)
			holds = false
		}
	}
	if _, out := doJSON(t, srv, http.MethodPost, "/authorize", kid, lineage(noteRead("kid-notes", "s-mail"))); ruleOf(out) == policy.RuleScopeOutside {
		t.Errorf("the notes-only child's own note read was refused by the scope check: %v", out)
		holds = false
	}
	if _, out := doJSON(t, srv, http.MethodPost, "/authorize", free, lineage(standingFetch("kid-free", "s-cal2"))); ruleOf(out) == policy.RuleScopeOutside {
		t.Errorf("the control child (no stated scope) was scope-refused: %v", out)
		holds = false
	}
	attacks.Check(t, "idn-10", holds)
}

// A CHILD ONLY NARROWS: a notes-read parent's child asking for the fetch scope (beside it) or
// for something wider than itself is refused 403 scope-wider-than-parent, audited, and mints
// nothing (the same trace id can still be minted afterwards). Controls: the same scope as the
// parent, a strict subset, and an unscoped parent stating any defined scope are all minted; an
// unknown scope name is 400 and mints nothing.
func TestAChildCannotBeGivenAWiderScopeThanItsParent(t *testing.T) {
	srv, dir := scopeServer(t)
	pol := srv.currentPolicy()
	pol.Scopes["notes-read"] = policy.Scope{Tools: []string{"memory_read", "memory_search"}}
	pol.Scopes["fetch-read"] = policy.Scope{Tools: []string{"web_fetch"}}
	pol.Scopes["memory-only"] = policy.Scope{Tools: []string{"memory_read"}}
	pol.Scopes["notes-and-fetch"] = policy.Scope{Tools: []string{"memory_read", "memory_search", "web_fetch"}}
	holds := true
	scoped := beginScoped(t, srv, "p-scoped", "notes-read")

	for _, wider := range []string{"fetch-read", "notes-and-fetch"} {
		code, out := spawn(t, srv, scoped, "wide-"+wider, wider)
		if code != http.StatusForbidden {
			t.Errorf("a %s child of a notes-read parent answered %d %v, want 403", wider, code, out)
			holds = false
		}
		if srv.capabilities.Known("wide-" + wider) {
			t.Errorf("the refused %s child left a capability behind", wider)
			holds = false
		}
		if code, _ := spawn(t, srv, scoped, "wide-"+wider, ""); code != http.StatusOK {
			t.Errorf("the refused trace id could not be minted afterwards: %d", code)
			holds = false
		}
	}
	seen := 0
	for _, row := range auditRows(t, dir) {
		if row["rule"] == policy.RuleScopeWiderThanParent && row["decision"] == "deny" {
			seen++
		}
	}
	if seen != 2 {
		t.Errorf("%d %s deny rows, want 2", seen, policy.RuleScopeWiderThanParent)
		holds = false
	}
	for _, same := range []string{"notes-read", "memory-only"} {
		if code, out := spawn(t, srv, scoped, "ok-"+same, same); code != http.StatusOK {
			t.Errorf("a %s child of a notes-read parent answered %d %v, want 200", same, code, out)
			holds = false
		}
	}
	free := begin(t, srv, "the-bearer", "p-free")
	if code, out := spawn(t, srv, free, "free-kid", "notes-and-fetch"); code != http.StatusOK {
		t.Errorf("an unscoped parent could not state a defined scope: %d %v", code, out)
		holds = false
	}
	if code, _ := spawn(t, srv, free, "ghost-kid", "no-such-scope"); code != http.StatusBadRequest || srv.capabilities.Known("ghost-kid") {
		t.Errorf("an unknown scope name was not a clean 400 (code %d)", code)
		holds = false
	}
	attacks.Check(t, "idn-10", holds)
}

// A RESUMED LEG KEEPS THE SCOPE: a narrowed child's /turns/begin re-mint that restates its scope
// keeps it, and one restating another is 409. After the store forgets the child (its record is
// gone) but the parent is remembered, the restated narrower scope is accepted only when the policy
// holds it within the parent's; a wider restatement is still refused.
func TestAResumedNarrowedChildKeepsItsScope(t *testing.T) {
	srv := childServer(t)
	holds := true
	parent := beginScoped(t, srv, "rp", "notes-read")
	if code, out := spawn(t, srv, parent, "rkid", "memory-only"); code != http.StatusOK {
		t.Fatalf("narrowed child not minted: %d %v", code, out)
	}
	remint := func(trace, parentTrace, scope string) int {
		code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
			v1.TurnBeginRequest{TraceID: trace, ParentTraceID: parentTrace, ParentSpanID: "sp-1", Depth: 1, Scope: scope})
		return code
	}
	if code := remint("rkid", "rp", "memory-only"); code != http.StatusOK {
		t.Errorf("a resumed child restating its scope answered %d, want 200", code)
		holds = false
	}
	if g := srv.capabilities.GrantOf("rkid"); g.Scope != "memory-only" {
		t.Errorf("the resumed child's scope = %q, want memory-only", g.Scope)
		holds = false
	}
	if code := remint("rkid", "rp", "notes-read"); code != http.StatusConflict {
		t.Errorf("a resumed child restating another scope answered %d, want 409", code)
		holds = false
	}
	// A leg the store never saw, under a parent it remembers.
	if code := remint("rkid-fresh", "rp", "memory-only"); code != http.StatusOK ||
		srv.capabilities.GrantOf("rkid-fresh").Scope != "memory-only" {
		t.Errorf("a restated narrower scope under a known parent was not kept (%d)", code)
		holds = false
	}
	if code := remint("rkid-wide", "rp", "fetch-read"); code != http.StatusConflict {
		t.Errorf("a restated beside-the-parent scope answered %d, want 409", code)
		holds = false
	}
	attacks.Check(t, "idn-10", holds)
}
