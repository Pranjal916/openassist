package server

import (
	"net/http"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// THE MODE REACHES THE SENTINEL ONLY THROUGH /turns/begin, behind the gateway's own bearer: a turn's capability (all the agent and a room
// ever hold) is refused there, so nothing on their side can bind or widen a mode. policy/modes_test.go holds that no other door binds one
// and that /authorize reads none.
func TestOnlyTheTrustedDoorBindsAMode(t *testing.T) {
	policy.ForgetModes()
	t.Cleanup(policy.ForgetModes)
	srv, _, _ := turnsServer(t, 30*time.Second)

	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "turn-1", SessionID: "chat-1", Mode: policy.ModeAcceptEdits})
	cap, _ := got["capability"].(string)
	if code != http.StatusOK || cap == "" {
		t.Fatalf("/turns/begin with mode accept_edits answered %d: %v", code, got)
	}
	if mode, _ := policy.ModeOf("turn-1"); mode != policy.ModeAcceptEdits {
		t.Fatalf("the mint bound %s", mode)
	}
	// The turn's own capability presenting a wider mode at the door is a 401, and binds nothing.
	code, _ = doJSON(t, srv, http.MethodPost, "/turns/begin", cap,
		v1.TurnBeginRequest{TraceID: "turn-1", SessionID: "chat-1", Mode: policy.ModeAuto})
	if code != http.StatusUnauthorized {
		t.Fatalf("/turns/begin under a turn capability answered %d; want 401", code)
	}
	if mode, _ := policy.ModeOf("turn-1"); mode != policy.ModeAcceptEdits {
		t.Fatalf("a capability's mint moved the mode to %s", mode)
	}
	// A word that is no mode mints nothing.
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "turn-2", SessionID: "chat-1", Mode: "bypass"}); code != http.StatusBadRequest {
		t.Fatalf("mode bypass answered %d; want 400", code)
	}
	// A resume that states none keeps the chat's.
	beginIn(t, srv, "turn-3", "chat-1")
	if mode, _ := policy.ModeOf("turn-3"); mode != policy.ModeAcceptEdits {
		t.Fatalf("a mint stating no mode bound %s; want the chat's accept_edits", mode)
	}
}
