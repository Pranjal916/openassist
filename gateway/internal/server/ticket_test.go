package server

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

func redeem(t *testing.T, srv *gatewayServer, presented v1.RedeemRequest) (int, map[string]any) {
	t.Helper()
	body, err := json.Marshal(presented)
	if err != nil {
		t.Fatalf("encoding: %v", err)
	}
	r := httptest.NewRequest(http.MethodPost, "/redeem", bytes.NewReader(body))
	r.Header.Set("Authorization", "Bearer the-bearer")
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)

	var got map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("decoding %q: %v", w.Body.String(), err)
	}
	return w.Code, got
}

// THE REDEEM DOOR REFUSES THE SAME WAY THE OTHERS DO.
func TestTheRedeemDoorRefusesTheSameWayTheOthersDo(t *testing.T) {
	srv, _ := executeServer(t, t.TempDir(), &policy.Policy{Version: 1, Allow: []string{"Read"},
		Namespaces: map[string]policy.NamespacePolicy{"work": {}}}, false)

	get := httptest.NewRequest(http.MethodGet, "/redeem", nil)
	get.Header.Set("Authorization", "Bearer the-bearer")
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, get)
	if w.Code != http.StatusMethodNotAllowed {
		t.Errorf("GET /redeem answered %d", w.Code)
	}

	body, _ := json.Marshal(v1.RedeemRequest{Ticket: "anything", Slug: "room-secret",
		Method: "START", Path: "turn-1"})
	anonymous := httptest.NewRequest(http.MethodPost, "/redeem", bytes.NewReader(body))
	w = httptest.NewRecorder()
	srv.routes().ServeHTTP(w, anonymous)
	if w.Code != http.StatusUnauthorized {
		t.Errorf("an unauthenticated POST /redeem answered %d", w.Code)
	}
}

// A ROOM START'S TICKET IS REDEEMABLE FOR THAT START ALONE, AND ITS SPENDING IS A ROW OF ITS OWN.
//
// The row names the room start, not a connector read (there is none), and the ticket itself is not in
// the log: it is a live permission for thirty seconds, and a file kept forever and shown on a screen
// would make the log a place to shop for one.
func TestASpentRoomStartTicketIsRecordedAndNeverWritten(t *testing.T) {
	srv, dir, _ := standingServer(t)
	tok := begin(t, srv, "the-bearer", "turn-1")
	_, got := doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "rs-1", "time", roomDigest, []string{"token"}, []string{"get_current_time"}))
	id := ticketOf(got)
	if id == "" {
		t.Fatalf("no ticket to redeem: %v", got)
	}

	// Another slug, another verb: nothing was minted for either, so neither finds the ticket.
	for name, presented := range map[string]v1.RedeemRequest{
		"another slug": {Ticket: id, Slug: "gmail", Method: "START", Path: "turn-1\n" + roomDigest + "\ntoken"},
		"another verb": {Ticket: id, Slug: "room-secret", Method: "GET", Path: "turn-1\n" + roomDigest + "\ntoken"},
	} {
		if code, _ := redeem(t, srv, presented); code != http.StatusForbidden {
			t.Errorf("%s: a room start's ticket was redeemed (%d)", name, code)
		}
	}
	// Each wrong presentation above spent the ticket, so the right one needs a fresh mint.
	_, got = doJSON(t, srv, http.MethodPost, "/authorize", tok,
		startCall("turn-1", "rs-2", "time", roomDigest, []string{"token"}, []string{"get_current_time"}))
	id = ticketOf(got)
	if code := redeemStart(t, srv, id, "turn-1\n"+roomDigest+"\ntoken"); code != http.StatusOK {
		t.Fatalf("the exact presentation: %d", code)
	}

	spent := 0
	for _, row := range auditRows(t, dir) {
		if row["rule"] == policy.RuleTicketSpent {
			spent++
			if row["tool"] != policy.RoomStartTool {
				t.Errorf("the spent-ticket row names tool %v, want %s", row["tool"], policy.RoomStartTool)
			}
		}
	}
	if spent != 1 {
		t.Errorf("%d spent-ticket rows, want 1", spent)
	}
	if auditMentions(t, dir, id) {
		t.Error("the ticket is in the audit log, which is kept forever and shown on a screen")
	}
}
