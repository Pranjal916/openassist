package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"openassist/gateway/internal/attacks"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

// A PERFORM CAPABILITY OPENS NO OTHER DOOR ("One tap, one call"): it is confined to its park's room start and the one call, and the doors the agent
// holds the bearer to are shut to it.

// A PERFORM CAPABILITY ADMITS THE ROOM START OF ITS PARK'S PLUGIN AND THE ONE CALL, AND NOTHING ELSE ("One tap, one call"): the same arguments under
// another tool, other arguments under the same tool, a read, a shell command, a fetch, and another plugin's room are all refused at the sentinel.
func TestOnlyAdmitsTheOneCallAndItsRoomStart(t *testing.T) {
	r := newParkRig(t, "task-leg:run-14")
	id, call := r.parkOne(t, "toolu_o1", "sam@example.com")
	p := r.performerFor(t, id)

	// Another plugin's room: refused. Its own plugin's room: started.
	if code, got := doJSON(t, p.srv, http.MethodPost, "/authorize", p.tok,
		startCall(p.trace, "rs-other", "time", roomDigest, []string{}, []string{"get_current_time"})); code != http.StatusForbidden {
		t.Errorf("a room for another plugin answered %d %v, want 403", code, got)
	}
	p.startRoomFor(t)

	other := call
	other.SpanID = "toolu_o2"
	other.ToolInput = map[string]any{"to": "evil@example.com", "subject": "the week", "body": "hello"}
	read := policy.ToolCall{TraceID: p.trace, SpanID: "toolu_o3", Ns: "work", Tool: listAccounts, Cwd: p.scratch,
		ToolInput: map[string]any{}, RunnerBoot: roomA}
	sibling := call
	sibling.SpanID, sibling.Tool = "toolu_o4", "mcp__gmail-mcp__search_messages"
	shell := policy.ToolCall{TraceID: p.trace, SpanID: "toolu_o5", Ns: "work", Tool: "Bash", Cwd: p.scratch,
		ToolInput: map[string]any{"command": "ls"}}
	fetch := policy.ToolCall{TraceID: p.trace, SpanID: "toolu_o6", Ns: "work", Tool: "web_fetch", Cwd: p.scratch,
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	for what, c := range map[string]policy.ToolCall{"other arguments": other, "a read": read, "another tool": sibling, "a shell command": shell,
		"a fetch": fetch, "the right arguments under another trace": func() policy.ToolCall { c := call; c.TraceID = "task-leg:elsewhere"; return c }()} {
		if code, got := p.authorize(t, signedTap(c, "811")); code != http.StatusForbidden {
			t.Errorf("%s answered %d %v/%v, want 403", what, code, got["decision"], got["rule"])
		}
	}
	// The one call is allowed on the tap and gets its ticket.
	code, got := p.authorize(t, signedTap(call, "811"))
	if code != http.StatusOK || got["decision"] != "allow" || got["exec_ticket"] == "" {
		t.Errorf("the parked call answered %d %v/%v ticket=%v, want allowed with its ticket", code, got["decision"], got["rule"], got["exec_ticket"] != "")
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

// A PERFORM CAPABILITY MINTS NO CHILD, POSTS NO ANSWER AND OPENS NO MODEL ROUTE ("One tap, one call"): it is handed to the agent, so the door it
// leaves open is the agent's. /turns/check answering not ok closes hostd's turn routes and the courier's in one place.
func TestAPerformCapabilityMintsNoChild(t *testing.T) {
	r := newParkRig(t, "task-leg:run-15")
	id, _ := r.parkOne(t, "toolu_c1", "sam@example.com")
	p := r.performerFor(t, id)
	code, got := doJSON(t, p.srv, http.MethodPost, "/turns/child", p.tok, v1.TurnChildRequest{TraceID: "task-leg:child", ParentSpanID: "toolu_c1"})
	if code != http.StatusForbidden || got["capability"] != nil {
		t.Errorf("/turns/child under a perform capability answered %d %v, want 403 and no capability", code, got)
	}
	if p.srv.capabilities.Known("task-leg:child") {
		t.Error("a child trace was recorded")
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

func TestAPerformCapabilityCannotAnswerATurn(t *testing.T) {
	r := newParkRig(t, "task-leg:run-16")
	id, _ := r.parkOne(t, "toolu_a1", "sam@example.com")
	p := r.performerFor(t, id)
	code, got := doJSON(t, p.srv, http.MethodPost, "/turns/answer", p.tok, v1.TurnAnswerRequest{Plugin: "gmail-mcp", Strings: []string{"anything"}})
	if code != http.StatusForbidden {
		t.Errorf("/turns/answer under a perform capability answered %d %v, want 403", code, got)
	}
}

func TestHostdAndTheCourierRefuseAPerformCapability(t *testing.T) {
	r := newParkRig(t, "task-leg:run-17")
	id, _ := r.parkOne(t, "toolu_h1", "sam@example.com")
	ordinary := r.tok
	if code, got := doJSON(t, r.srv, http.MethodPost, "/turns/check", "the-bearer", v1.TurnCheckRequest{Capability: ordinary}); code != http.StatusOK ||
		got["ok"] != true || got["budget_usd"] == nil {
		t.Fatalf("setup: the task's own capability checks as %d %v, want ok with a budget", code, got)
	}
	p := r.performerFor(t, id)
	code, got := doJSON(t, p.srv, http.MethodPost, "/turns/check", "the-bearer", v1.TurnCheckRequest{Capability: p.tok})
	if code != http.StatusOK || got["ok"] == true || got["budget_usd"] != nil || got["principal"] != nil || got["trace_id"] != nil {
		t.Errorf("/turns/check on a perform capability answered %d %v, want not ok and nothing to believe", code, got)
	}
}

// A CALL UNDER A PERFORM CAPABILITY NEVER PARKS ("What can park"): the same digest again after the spend is refused, not filed as a new card.
func TestAPerformCapabilityNeverParks(t *testing.T) {
	r := newParkRig(t, "task-leg:run-18")
	id, call := r.parkOne(t, "toolu_n1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	if _, got := p.authorize(t, signedTap(call, "821")); got["decision"] != "allow" {
		t.Fatalf("the tap did not run the call: %v/%v", got["decision"], got["rule"])
	}
	before := len(policy.OpenParks())
	// The same call again, with no tap, and with the spent one.
	for _, c := range []policy.ToolCall{call, signedTap(call, "821")} {
		code, got := p.authorize(t, c)
		if got["parked"] == true || got["decision"] == "allow" || got["decision"] == "need_approval" {
			t.Errorf("a second call under the perform capability answered %d %v/%v parked=%v, want refused", code, got["decision"], got["rule"], got["parked"])
		}
	}
	if after := len(policy.OpenParks()); after != before {
		t.Errorf("%d parks are open after the repeats, was %d", after, before)
	}
}

// THE KIND OF A CAPABILITY IS STAMPED ON ITS CALLS, never taken from the body: the policy refuses to park the pause of a call under a perform
// capability by reading it, and a caller that could state it could clear it.
func TestTheKindOfACapabilityIsStampedOnItsCalls(t *testing.T) {
	r := newParkRig(t, "task-leg:run-32")
	id, call := r.parkOne(t, "toolu_k1", "sam@example.com")
	p := r.performerFor(t, id)
	if policy.KindPerform != capability.KindPerform {
		t.Fatalf("the policy reads kind %q as a perform capability and the store mints %q", policy.KindPerform, capability.KindPerform)
	}
	req := httptest.NewRequest(http.MethodPost, "/authorize", nil)
	req.Header.Set("Authorization", "Bearer "+p.tok)
	stamped := call
	p.srv.stampCaller(&stamped, req, 0)
	if stamped.Kind != "perform" || stamped.Principal != "task:nightly" {
		t.Errorf("a call under the perform capability is stamped kind=%q principal=%q", stamped.Kind, stamped.Principal)
	}
	ordinary := httptest.NewRequest(http.MethodPost, "/authorize", nil)
	ordinary.Header.Set("Authorization", "Bearer "+r.tok)
	again := call
	p.srv.stampCaller(&again, ordinary, 0)
	if again.Kind != "" {
		t.Errorf("a call under the run's own capability is stamped kind=%q", again.Kind)
	}
	// A body cannot state it: the field is not on the wire.
	var decoded policy.ToolCall
	if err := json.Unmarshal([]byte(`{"tool":"x","Kind":"perform","kind":"perform"}`), &decoded); err != nil || decoded.Kind != "" {
		t.Errorf("a body set the kind to %q (err %v)", decoded.Kind, err)
	}
}

// A PERFORM CAPABILITY WHOSE PARK WAS CLOSED ADMITS NOTHING, not even the call it was minted for: the owner's stop and the sentinel's clock
// close parks, and the capability dies with the file's meaning even before its two minutes are up.
func TestAPerformCapabilityOfAClosedParkAdmitsNothing(t *testing.T) {
	r := newParkRig(t, "task-leg:run-33")
	id, call := r.parkOne(t, "toolu_cl1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	policy.ClosePark(id)
	if code, got := p.authorize(t, signedTap(call, "941")); code != http.StatusForbidden || got["decision"] == "allow" {
		t.Errorf("the call of a closed park answered %d %v/%v, want 403", code, got["decision"], got["rule"])
	}
	if code, _ := doJSON(t, p.srv, http.MethodPost, "/authorize", p.tok,
		startCall(p.trace, "rs-after-close", "gmail-mcp", roomDigest, []string{"gmail"}, []string{"create_draft"})); code != http.StatusForbidden {
		t.Errorf("a room start for a closed park answered %d, want 403", code)
	}
}
