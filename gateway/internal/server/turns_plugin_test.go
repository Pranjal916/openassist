package server

import (
	"net/http"
	"testing"
	"time"

	"openassist/gateway/internal/policy"
)

// A plugin's answer is data (`docs/specs/plugins.md`, "What comes back is data"): the turn that called one leaves its session
// internet-tainted for the next turn, whichever plugin it was and whatever else the turn read.
func TestAPluginCallLeavesItsSessionTaintedForTheNextTurn(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	pol := srv.currentPolicy()
	pol.Allow = append(pol.Allow, "mcp__time__get_current_time")
	pol.Declared = policy.DeclareConnector("time", []string{"get_current_time"}, nil, map[string][]string{})

	firstCap, posture := beginIn(t, srv, "turn-1", "chat-1")
	if posture["internet"] != false {
		t.Fatalf("the first turn began with posture %v, want clean", posture)
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", firstCap,
		startCall("turn-1", "rs", "time", roomDigest, nil, []string{"get_current_time"})); code != http.StatusOK {
		t.Fatalf("the room start: %d", code)
	}
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", firstCap, policy.ToolCall{
		TraceID: "turn-1", SpanID: "s-1", Ns: "work", Tool: "mcp__time__get_current_time",
		ToolInput: map[string]any{}})
	if p, _ := got["posture"].(map[string]any); code != http.StatusOK || got["decision"] != "allow" ||
		p["internet"] != true {
		t.Fatalf("the plugin call answered %d %v, want an allow whose posture is internet", code, got)
	}

	if _, posture = beginIn(t, srv, "turn-2", "chat-1"); posture["internet"] != true {
		t.Errorf("turn 2 of the session began with posture %v, want internet", posture)
	}
	if _, posture = beginIn(t, srv, "turn-3", "chat-2"); posture["internet"] != false {
		t.Errorf("a turn of another session began with posture %v, want clean", posture)
	}
}

// A refusal is not a read: a plugin tool the started room's spec does not name is refused before the rule
// chain, so it taints nothing, while the named tool of the same plugin does.
func TestAPluginToolTheRoomHidesRecordsNoRead(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	pol := srv.currentPolicy()
	pol.Allow = append(pol.Allow, "mcp__time__get_current_time", "mcp__time__convert_time")
	pol.Declared = policy.DeclareConnector("time", []string{"get_current_time", "convert_time"}, nil,
		map[string][]string{})

	tok, _ := beginIn(t, srv, "turn-1", "chat-1")
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "rs", "time", roomDigest, nil, []string{"get_current_time"})); code != http.StatusOK {
		t.Fatalf("the room start: %d", code)
	}
	plugin := func(span, tool string) (int, map[string]any) {
		return doJSON(t, srv, http.MethodPost, "/authorize", tok, policy.ToolCall{
			TraceID: "turn-1", SpanID: span, Ns: "work", Tool: tool, ToolInput: map[string]any{}})
	}

	if code, got := plugin("s-1", "mcp__time__convert_time"); code != http.StatusForbidden ||
		ruleOf(got) != policy.RuleRoomToolUnnamed {
		t.Fatalf("the hidden tool answered %d %v, want 403 room-tool-unnamed", code, got)
	}
	if _, posture := beginIn(t, srv, "turn-2", "chat-1"); posture["internet"] != false {
		t.Errorf("a refused plugin call left the session with posture %v, want clean", posture)
	}
	if code, got := plugin("s-2", "mcp__time__get_current_time"); code != http.StatusOK || got["decision"] != "allow" {
		t.Fatalf("the named tool answered %d %v, want allow", code, got)
	}
	if _, posture := beginIn(t, srv, "turn-3", "chat-1"); posture["internet"] != true {
		t.Errorf("the named tool left the session with posture %v, want internet", posture)
	}
}
