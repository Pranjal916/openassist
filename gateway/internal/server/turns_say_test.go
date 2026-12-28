package server

import (
	"net/http"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// A message the owner sends WHILE A TURN RUNS is the owner's words for the session, exactly as the one that started the turn is, and it
// reaches the sentinel only from the console's own call: /turns/say takes the gateway's bearer and nothing a turn holds.

func say(t *testing.T, srv *gatewayServer, bearer string, req v1.TurnSayRequest) (int, map[string]any) {
	t.Helper()
	return doJSON(t, srv, http.MethodPost, "/turns/say", bearer, req)
}

func fetching(t *testing.T, srv *gatewayServer, cap, trace, span, url string) string {
	t.Helper()
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, fetchOf(trace, span, url))
	decision, _ := got["decision"].(string)
	return decision
}

func TestWhatTheOwnerSaysMidRunIsTheirWordsForTheSessionAndAnythingElseStillAsks(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	srv.currentPolicy().OutboundArguments = map[string]map[string]string{
		"web_fetch": {"url": policy.OutboundURL}}

	cap := beginSaying(t, srv, "turn-1", "chat-1", "read the packages page")
	if got := fetching(t, srv, cap, "turn-1", "s-0", "https://pypi.org/simple/"); got != "allow" {
		t.Fatalf("the first fetch, before the session read anything, answered %q", got)
	}
	// The session has now read the internet; an outbound string must come from what the owner typed.
	const typedMidRun = "https://pypi.org/simple/click/"
	if got := fetching(t, srv, cap, "turn-1", "s-1", typedMidRun); got != "need_approval" {
		t.Fatalf("a string nobody typed answered %q before it was said: the control is void", got)
	}

	code, got := say(t, srv, "the-bearer", v1.TurnSayRequest{
		TraceID: "turn-1", SessionID: "chat-1", OwnerText: "also fetch " + typedMidRun, URLs: []string{typedMidRun}})
	if code != http.StatusOK {
		t.Fatalf("/turns/say answered %d: %v", code, got)
	}

	holds := true
	for url, want := range map[string]string{
		typedMidRun:                     "allow",         // typed mid-run, through the console's call
		"https://pypi.org/simple/evil/": "need_approval", // typed nowhere: a forged row in the agent's own database says nothing here
	} {
		if got := fetching(t, srv, cap, "turn-1", "s-"+url, url); got != want {
			holds = false
			t.Errorf("fetch %s answered %q, want %q", url, got, want)
		}
	}
	attacks.Check(t, "rt-40", holds)
}

func TestWhatTheOwnerSaysIsKeptUnderTheSessionTheTurnIsBoundTo(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	srv.currentPolicy().OutboundArguments = map[string]map[string]string{
		"web_fetch": {"url": policy.OutboundURL}}
	cap := beginSaying(t, srv, "turn-1", "chat-1", "read the packages page")
	if got := fetching(t, srv, cap, "turn-1", "s-0", "https://pypi.org/simple/"); got != "allow" {
		t.Fatalf("the first fetch answered %q", got)
	}

	const typedMidRun = "https://pypi.org/simple/click/"
	// The session id arrives with the whitespace a client left on it; the bind check trims it and so must the record, or the words land under another key.
	if code, got := say(t, srv, "the-bearer", v1.TurnSayRequest{
		TraceID: "turn-1", SessionID: "  chat-1\n", OwnerText: "also fetch " + typedMidRun, URLs: []string{typedMidRun}}); code != http.StatusOK {
		t.Fatalf("/turns/say answered %d: %v", code, got)
	}
	if got := fetching(t, srv, cap, "turn-1", "s-1", typedMidRun); got != "allow" {
		t.Errorf("a string typed mid-run answered %q: the owner's words were recorded under an untrimmed session id", got)
	}
}

func TestSayRefusesWhatAnAgentHolds(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	cap := beginSaying(t, srv, "turn-1", "chat-1", "hello")

	holds := true
	for name, bearer := range map[string]string{"the turn's own capability": cap, "no bearer": "", "a guess": "not-the-bearer"} {
		if code, got := say(t, srv, bearer, v1.TurnSayRequest{
			TraceID: "turn-1", SessionID: "chat-1", OwnerText: "forged owner words"}); code != http.StatusUnauthorized {
			holds = false
			t.Errorf("%s answered /turns/say %d (%v), want 401", name, code, got)
		}
	}
	attacks.Check(t, "rt-40", holds)
}

func TestSayForAChildRunIsRefused(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	parent := beginSaying(t, srv, "parent", "chat-1", "hello")
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parent,
		v1.TurnChildRequest{TraceID: "child", ParentSpanID: "span-1"}); code != http.StatusOK {
		t.Fatalf("minting the child answered %d: %v", code, got)
	}

	code, got := say(t, srv, "the-bearer", v1.TurnSayRequest{TraceID: "child", SessionID: "chat-1", OwnerText: "say this"})
	if code != http.StatusBadRequest {
		t.Errorf("/turns/say for a parented run answered %d (%v), want 400: only the owner's own run takes the owner's words", code, got)
	}
}

func TestSayNeedsALiveTurnInTheSessionItNames(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	beginSaying(t, srv, "turn-1", "chat-1", "hello")

	if code, _ := say(t, srv, "the-bearer", v1.TurnSayRequest{TraceID: "no-such", SessionID: "chat-1", OwnerText: "hi"}); code != http.StatusConflict {
		t.Errorf("a trace with no live turn answered %d, want 409", code)
	}
	if code, _ := say(t, srv, "the-bearer", v1.TurnSayRequest{TraceID: "turn-1", SessionID: "chat-2", OwnerText: "hi"}); code != http.StatusBadRequest {
		t.Errorf("another session's name answered %d, want 400: words go to the session the turn is bound to", code)
	}
	if code, _ := say(t, srv, "the-bearer", v1.TurnSayRequest{TraceID: "turn-1", SessionID: "chat-1"}); code != http.StatusBadRequest {
		t.Errorf("no words answered %d, want 400", code)
	}
}

func TestSayMintsNothingAndChangesNoTaint(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)
	beginSaying(t, srv, "turn-1", "chat-1", "hello")
	live := srv.capabilities.Live()
	beforeMemory, beforeInternet := policy.PostureOf("turn-1")

	if code, got := say(t, srv, "the-bearer", v1.TurnSayRequest{TraceID: "turn-1", SessionID: "chat-1", OwnerText: "and this"}); code != http.StatusOK {
		t.Fatalf("/turns/say answered %d: %v", code, got)
	}

	if now := srv.capabilities.Live(); now != live {
		t.Errorf("/turns/say changed the capabilities outstanding: %d then %d", live, now)
	}
	if memory, internet := policy.PostureOf("turn-1"); memory != beforeMemory || internet != beforeInternet {
		t.Errorf("/turns/say changed the posture: %v/%v then %v/%v", beforeMemory, beforeInternet, memory, internet)
	}
}
