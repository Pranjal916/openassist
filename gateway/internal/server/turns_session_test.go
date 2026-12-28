package server

import (
	"net/http"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// A session's posture is the memory rule's input: a turn that reads the web leaves its session
// internet-tainted for the session's next turn, another session stays clean, and Start clean
// (the session key released at /grants/release) is the only thing that lowers it.

func beginIn(t *testing.T, srv *gatewayServer, trace, session string) (string, map[string]any) {
	t.Helper()
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: trace, SessionID: session})
	cap, _ := got["capability"].(string)
	if code != http.StatusOK || cap == "" {
		t.Fatalf("/turns/begin for %q answered %d: %v", trace, code, got)
	}
	posture, _ := got["posture"].(map[string]any)
	return cap, posture
}

func TestASessionsInternetPostureHoldsIntoItsNextTurn(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)

	firstCap, posture := beginIn(t, srv, "turn-1", "chat-1")
	if posture["memory"] != false || posture["internet"] != false {
		t.Fatalf("the first turn of a new session began with posture %v, want both flags false", posture)
	}
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", firstCap, authorizeCall("turn-1"))
	if p, _ := got["posture"].(map[string]any); code != http.StatusOK || p["internet"] != true {
		t.Fatalf("the answer to the tainting fetch itself carries posture %v (%d), want internet", got["posture"], code)
	}

	if _, posture = beginIn(t, srv, "turn-2", "chat-1"); posture["internet"] != true {
		t.Errorf("turn 2 of the session began with posture %v, want internet", posture)
	}
	if _, posture = beginIn(t, srv, "turn-3", "chat-2"); posture["internet"] != false {
		t.Errorf("a turn of another session began with posture %v, want internet false", posture)
	}
	if _, posture = beginIn(t, srv, "turn-4", ""); posture["internet"] != false {
		t.Errorf("a turn naming no session began with posture %v, want internet false", posture)
	}
}

func TestStartCleanLetsTheNextTurnBeginClean(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)

	firstCap, _ := beginIn(t, srv, "turn-1", "chat-1")
	doJSON(t, srv, http.MethodPost, "/authorize", firstCap, authorizeCall("turn-1"))

	code, got := doJSON(t, srv, http.MethodPost, "/grants/release", "the-bearer",
		v1.ReleaseRequest{Keys: []string{policy.SessionKey("chat-1")}})
	if released, _ := got["taint_released"].(float64); code != http.StatusOK || released == 0 {
		t.Fatalf("Start clean answered %d %v, want it to release the session's posture", code, got)
	}
	if _, posture := beginIn(t, srv, "turn-2", "chat-1"); posture["internet"] != false {
		t.Errorf("the turn after Start clean began with posture %v, want internet false", posture)
	}
}

func TestAChildAnswersWithItsParentsSessionPosture(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, scratch := turnsServer(t, 30*time.Second)

	// The child is spawned before the parent reads anything, so what it learns can only come
	// from the session.
	parentCap, _ := beginIn(t, srv, "turn-1", "chat-1")
	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "child-1", ParentSpanID: "s-0"})
	childCap, _ := got["capability"].(string)
	if code != http.StatusOK || childCap == "" {
		t.Fatalf("/turns/child answered %d %v", code, got)
	}
	doJSON(t, srv, http.MethodPost, "/authorize", parentCap, authorizeCall("turn-1"))

	code, got = doJSON(t, srv, http.MethodPost, "/authorize", childCap, policy.ToolCall{
		TraceID: "child-1", ParentTraceID: "turn-1", ParentSpanID: "s-0", SpanID: "c-1", Ns: "work",
		Cwd: scratch, Tool: "Read", ToolInput: map[string]any{"file_path": scratch + "/none.txt"}})
	if p, _ := got["posture"].(map[string]any); code != http.StatusOK || p["internet"] != true {
		t.Errorf("a child's answer carries posture %v (%d), want its parent's session's internet", got["posture"], code)
	}
}

func TestARetryMintedUnderAParentWithNoSessionReadsForTheParentsSession(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)

	// Turn 1 taints the session; turn 2 is a clean trace of it that spawns a task, so the
	// retry's posture can only come from the session.
	firstCap, _ := beginIn(t, srv, "turn-1", "chat-1")
	doJSON(t, srv, http.MethodPost, "/authorize", firstCap, authorizeCall("turn-1"))
	beginIn(t, srv, "turn-2", "chat-1")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", v1.TurnBeginRequest{
		TraceID: "retry-1", ParentTraceID: "turn-2", ParentSpanID: "s-0", Depth: 1})
	posture, _ := got["posture"].(map[string]any)
	if code != http.StatusOK || posture["internet"] != true {
		t.Fatalf("a retry under turn 2 began with posture %v (%d), want its parent's session's internet",
			got["posture"], code)
	}
	retryCap, _ := got["capability"].(string)
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", retryCap, policy.ToolCall{
		TraceID: "retry-1", ParentTraceID: "turn-2", ParentSpanID: "s-0", SpanID: "r-1", Ns: "work",
		Tool: "memory_read", ToolInput: map[string]any{"path": "notes/a.md"}})
	if p, _ := got["posture"].(map[string]any); p["internet"] != true {
		t.Errorf("the retry's answer carries posture %v (%d), want the session's internet", got["posture"], code)
	}

	// The negative control: a parent that is in no session gives its child none.
	beginIn(t, srv, "turn-3", "")
	_, got = doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", v1.TurnBeginRequest{
		TraceID: "retry-2", ParentTraceID: "turn-3", ParentSpanID: "s-0", Depth: 1})
	if p, _ := got["posture"].(map[string]any); p["internet"] != false {
		t.Errorf("a retry under a parent with no session began with posture %v, want clean", got["posture"])
	}
}
