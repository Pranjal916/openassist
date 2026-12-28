package server

import (
	"net/http"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
	"openassist/gateway/internal/policy"
)

// A PLUGIN'S ANSWER IS POSTED UNDER THE TURN'S OWN CAPABILITY, AND ONLY EVER ADDS PASSES FOR THAT PLUGIN'S OWN STRINGS
// (rt-42). The door is bounded, it refuses what it cannot place in the bearer's own session, and a refused
// post leaves the next call the card it was. These rows run the shipped policy through the real handlers.

const (
	answerOwner = "owner@example.com"
	answerID    = "18f3a9c2"
)

func answerServer(t *testing.T) *gatewayServer {
	t.Helper()
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	return shippedGrantsServer(t, plugintest.Time(), plugintest.GmailMCP())
}

// plugin calls a plugin tool for `trace` under its capability.
func plugin(t *testing.T, srv *gatewayServer, cap, trace, span, tool string, input map[string]any) map[string]any {
	t.Helper()
	call := policy.ToolCall{TraceID: trace, SpanID: span, Ns: "memory", Tool: tool, ToolInput: input}
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, call)
	return got
}

func readMessage(t *testing.T, srv *gatewayServer, cap, trace, span, id string) map[string]any {
	return plugin(t, srv, cap, trace, span, "mcp__gmail-mcp__read_message",
		map[string]any{"account": answerOwner, "message_id": id})
}

// startRoom is the room start a plugin call needs in its trace: the turn asks under its own capability.
func startRoom(t *testing.T, srv *gatewayServer, cap, trace, plugin string, tools ...string) {
	t.Helper()
	call := startCall(trace, trace+"-start-"+plugin, plugin, roomDigest, nil, tools)
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, call); code != http.StatusOK {
		t.Fatalf("starting %s's room for %s: %d %v", plugin, trace, code, got)
	}
}

// chatThatReadTheTimeAndGmail begins a turn in `session` whose owner asked for both, and lets both plugins answer.
func chatThatReadTheTimeAndGmail(t *testing.T, srv *gatewayServer, trace, session string) string {
	t.Helper()
	cap := beginSaying(t, srv, trace, session, "find the lunch mail and say what time it is in Asia/Tokyo, from "+answerOwner)
	startRoom(t, srv, cap, trace, "time", "get_current_time")
	startRoom(t, srv, cap, trace, "gmail-mcp", "list_accounts", "search_messages", "read_message")
	for span, c := range map[string]struct {
		tool  string
		input map[string]any
	}{
		"time":  {"mcp__time__get_current_time", map[string]any{"timezone": "Asia/Tokyo"}},
		"gmail": {"mcp__gmail-mcp__search_messages", map[string]any{"account": answerOwner, "query": "lunch"}},
	} {
		if got := plugin(t, srv, cap, trace, trace+span, c.tool, c.input); got["decision"] != "allow" {
			t.Fatalf("%s answered %v/%v (%v), want allow", c.tool, got["decision"], got["rule"], got["reason"])
		}
	}
	return cap
}

func postAnswer(t *testing.T, srv *gatewayServer, bearer string, body any) (int, map[string]any) {
	t.Helper()
	return doJSON(t, srv, http.MethodPost, "/turns/answer", bearer, body)
}

func TestAnOversizedOrMalformedAnswerPostIsRefusedAndTheCallStillCards(t *testing.T) {
	srv := answerServer(t)
	cap := chatThatReadTheTimeAndGmail(t, srv, "an-1", "an-chat")
	gmail := func(strs ...string) map[string]any { return map[string]any{"plugin": "gmail-mcp", "strings": strs} }

	many := make([]string, policy.MaxAnswerStrings+1)
	for i := range many {
		many[i] = "m"
	}
	half := strings.Repeat("x", policy.MaxAnswerBytes/2+1)
	holds := true
	for name, c := range map[string]struct {
		body any
		want int
		says string
	}{
		"a body over the door's cap":         {gmail(answerID, strings.Repeat("x", 600<<10)), http.StatusRequestEntityTooLarge, "the body is over"},
		"more strings than a post may carry": {gmail(append(many, answerID)...), http.StatusRequestEntityTooLarge, "at most"},
		"more text than a post may carry":    {gmail(answerID, half, half), http.StatusRequestEntityTooLarge, "at most"},
		"a body that is not an object":       {"{", http.StatusBadRequest, "could not be read"},
		"strings that are not strings":       {map[string]any{"plugin": "gmail-mcp", "strings": []any{answerID, 7}}, http.StatusBadRequest, "could not be read"},
		"a field the door has no place for":  {map[string]any{"plugin": "gmail-mcp", "strings": []string{answerID}, "kept": 9}, http.StatusBadRequest, "unknown field"},
		"a plugin the session never read":    {map[string]any{"plugin": "gadgets", "strings": []string{answerID}}, http.StatusConflict, "not read"},
		"no plugin":                          {map[string]any{"strings": []string{answerID}}, http.StatusConflict, "not read"},
	} {
		code, got := postAnswer(t, srv, cap, c.body)
		if said, _ := got["error"].(string); code != c.want || said == "" || !strings.Contains(said, c.says) {
			holds = false
			t.Errorf("%s: answered %d %v, want %d saying %q", name, code, got, c.want, c.says)
		}
		read := readMessage(t, srv, cap, "an-1", "r-"+name, answerID)
		if read["decision"] != "need_approval" || read["rule"] != policy.RuleOutboundStringAsks {
			holds = false
			t.Errorf("after %s the read of Gmail's own id answered %v/%v, want the card", name, read["decision"], read["rule"])
		}
	}

	// The bounds are not tighter than they say: a post of the most text it may carry, every byte escaped to six, is read.
	if code, got := postAnswer(t, srv, cap, gmail(strings.Repeat("\x01", policy.MaxAnswerBytes))); code != http.StatusOK {
		holds = false
		t.Errorf("a post of %d control bytes answered %d %v, want 200", policy.MaxAnswerBytes, code, got)
	}

	// The control: the same id in a post inside every bound is kept, and the same read passes. A number is posted as the plugin wrote it
	// and passes as the call spells it; a literal no float64 holds is kept as nothing.
	body := map[string]any{"plugin": "gmail-mcp", "strings": []string{answerID, " ", answerID}, "numbers": []string{"4417029.0", "1e999"}}
	code, got := postAnswer(t, srv, cap, body)
	if code != http.StatusOK || got["kept"] != float64(2) {
		t.Fatalf("a post inside the bounds answered %d %v, want 200 and two values kept", code, got)
	}
	if read := readMessage(t, srv, cap, "an-1", "r-ok", answerID); read["decision"] != "allow" {
		holds = false
		t.Errorf("after a good post the read answered %v/%v, want allow", read["decision"], read["rule"])
	}
	if read := readMessage(t, srv, cap, "an-1", "r-num", "4417029"); read["decision"] != "allow" {
		holds = false
		t.Errorf("after a post of 4417029.0 the read of 4417029 answered %v/%v, want allow", read["decision"], read["rule"])
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}

func TestAnAnswerPostLandsInTheSessionOfItsBearerAlone(t *testing.T) {
	srv := answerServer(t)
	capA := chatThatReadTheTimeAndGmail(t, srv, "ab-a", "chat-a")
	capB := chatThatReadTheTimeAndGmail(t, srv, "ab-b", "chat-b")
	body := map[string]any{"plugin": "gmail-mcp", "strings": []string{answerID}}
	holds := true
	refused := func(name string, code, want int, got map[string]any) {
		if code != want || got["error"] == nil {
			holds = false
			t.Errorf("%s answered %d %v, want %d with a reason", name, code, got, want)
		}
	}

	// Nobody, a stranger, and the standing bearer, which belongs to no session, are refused.
	code, got := postAnswer(t, srv, "", body)
	refused("no bearer", code, http.StatusUnauthorized, got)
	code, got = postAnswer(t, srv, "not-a-capability", body)
	refused("a bearer nobody minted", code, http.StatusUnauthorized, got)
	code, got = postAnswer(t, srv, "the-bearer", body)
	refused("the standing bearer", code, http.StatusForbidden, got)

	// A turn cannot name another session or trace: there is no field for it.
	for _, field := range []string{"session_id", "trace_id"} {
		code, got = postAnswer(t, srv, capA, map[string]any{"plugin": "gmail-mcp", "strings": []string{answerID},
			field: map[string]string{"session_id": "chat-b", "trace_id": "ab-b"}[field]})
		refused("a post naming "+field, code, http.StatusBadRequest, got)
	}

	// A turn bound to no session has no place to keep anything.
	capNone := begin(t, srv, "the-bearer", "ab-none")
	startRoom(t, srv, capNone, "ab-none", "gmail-mcp", "list_accounts")
	if got := plugin(t, srv, capNone, "ab-none", "g", "mcp__gmail-mcp__list_accounts", map[string]any{}); got["decision"] != "allow" {
		t.Fatalf("a read in a session-less turn answered %v/%v", got["decision"], got["rule"])
	}
	code, got = postAnswer(t, srv, capNone, body)
	refused("a trace bound to no session", code, http.StatusConflict, got)

	// None of that put the id anywhere: session B, whose own capability never posted it, is asked.
	if read := readMessage(t, srv, capB, "ab-b", "r1", answerID); read["rule"] != policy.RuleOutboundStringAsks {
		holds = false
		t.Errorf("session B read the id after refused posts and answered %v/%v, want the card", read["decision"], read["rule"])
	}
	// A's own post lands in A, and B is asked still.
	if code, got = postAnswer(t, srv, capA, body); code != http.StatusOK || got["kept"] != float64(1) {
		t.Fatalf("session A's post answered %d %v, want 200 and one kept", code, got)
	}
	if read := readMessage(t, srv, capA, "ab-a", "r2", answerID); read["decision"] != "allow" {
		holds = false
		t.Errorf("session A read its own id and answered %v/%v, want allow", read["decision"], read["rule"])
	}
	if read := readMessage(t, srv, capB, "ab-b", "r3", answerID); read["rule"] != policy.RuleOutboundStringAsks {
		holds = false
		t.Errorf("session B read the id session A posted and answered %v/%v, want the card", read["decision"], read["rule"])
	}

	// The route is the agent's: the policy's services block grants it to the agent and to the console, and to no one else.
	call := serveNamed(t, srv)
	if code, out := call("agent", "/turns/answer", capA, `{"plugin":"gmail-mcp","strings":["x"]}`); code != http.StatusOK {
		holds = false
		t.Errorf("the agent on /turns/answer: HTTP %d %s, want 200", code, out)
	}
	for _, caller := range []string{"vault", "edge", "room"} {
		if code, out := call(caller, "/turns/answer", capA, `{"plugin":"gmail-mcp","strings":["x"]}`); !refusedAsNotGranted(code, out) {
			holds = false
			t.Errorf("%s on /turns/answer: HTTP %d %s, want 403 service-not-granted", caller, code, out)
		}
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}
