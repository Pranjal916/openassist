package server

import (
	"net/http"
	"openassist/gateway/internal/attacks"
	"path/filepath"
	"testing"

	"openassist/gateway/internal/policy"
)

// THE SETTLE AND THE CLOSE ("One tap, one call" and "The card follows the file"): the card says what happened only after the capability is dead and the tap cannot spend, and only the owner's
// routes and the clock close a park.

// SETTLE REVOKES WITH NO GRACE AND TAKES BACK THE TAP ("One tap, one call"): after the card has been told, the capability the agent holds is dead and a
// presentation that was already past its checks cannot spend. An unspent park stays open and answers spent=false.
func TestSettleRevokesWithNoGraceAndVoidsAnInFlightSpend(t *testing.T) {
	r := newParkRig(t, "task-leg:run-23")
	id, call := r.parkOne(t, "toolu_x1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	// The console ends its own interest in the capability first, as it does when the agent answered "failed"; End leaves a grace.
	p.srv.capabilities.End(p.trace)
	if _, ok := p.srv.capabilities.Grant(p.tok, p.srv.turnGrace); !ok {
		t.Fatal("setup: End should leave the grace window")
	}
	code, got := doJSON(t, p.srv, http.MethodPost, "/parks/settle", "the-bearer", map[string]any{"id": id, "approval_id": "871"})
	if code != http.StatusOK || got["spent"] != false {
		t.Fatalf("settling an unspent park answered %d %v, want spent=false", code, got)
	}
	if _, ok := p.srv.capabilities.Grant(p.tok, p.srv.turnGrace); ok {
		t.Error("the capability still answers inside its grace after a settle")
	}
	// A presentation of that tap arriving now: no capability, and even under the standing bearer the voided tap spends nothing.
	if c, out := doJSON(t, p.srv, http.MethodPost, "/authorize", "the-bearer", signedTap(call, "871")); out["decision"] == "allow" {
		t.Errorf("the voided tap was honoured after the settle: %d %v", c, out)
	}
	if policy.ParkSpent(id) {
		t.Error("the park reads as spent though nothing ran")
	}
	if _, open := policy.ParkedNow(id); !open {
		t.Error("an unspent park did not stay open")
	}
	// The next tap, with a new approval number, works.
	p2 := r.performerForEnded(t, id)
	p2.startRoomFor(t)
	if _, out := p2.authorize(t, signedTap(call, "872")); out["decision"] != "allow" {
		t.Errorf("a later tap on the same park answered %v/%v, want allowed", out["decision"], out["rule"])
	}
	code, got = doJSON(t, p.srv, http.MethodPost, "/parks/settle", "the-bearer", map[string]any{"id": id, "approval_id": "872"})
	if code != http.StatusOK || got["spent"] != true {
		t.Errorf("settling a spent park answered %d %v, want spent=true", code, got)
	}
}

// THE AGENT HAS NO CLOSE ROUTE ("The card follows the file"): a closed file is not filed again, so closing is the owner's and the clock's alone. The shipped
// policy grants /parks/ to the console and to nobody else.
func TestTheAgentHasNoCloseRoute(t *testing.T) {
	srv := shippedGrantsServer(t)
	call := serveNamed(t, srv)
	for _, path := range []string{"/parks/close", "/parks/settle"} {
		for _, caller := range []string{"agent", "vault", "edge"} {
			if code, body := call(caller, path, "the-bearer", `{"id":"park-00000000000000000000"}`); code != http.StatusForbidden {
				t.Errorf("%s calling %s answered %d %s, want 403", caller, path, code, body)
			}
		}
		if code, body := call("console", path, "the-bearer", `{"id":"park-00000000000000000000"}`); code == http.StatusForbidden {
			t.Errorf("the console calling %s was refused by the gate: %s", path, body)
		}
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

// A CLOSE REMOVES THE FILE AND LEAVES A FACT IN THE LOG, and a capability the park's trace held goes with it.
func TestAParkCloseIsAnAuditedFactAndRemovesTheFile(t *testing.T) {
	r := newParkRig(t, "task-leg:run-26")
	id, _ := r.parkOne(t, "toolu_z1", "sam@example.com")
	code, got := doJSON(t, r.srv, http.MethodPost, "/parks/close", "the-bearer", map[string]any{"id": id, "reason": "the owner denied it"})
	if code != http.StatusOK || got["closed"] != true {
		t.Fatalf("closing answered %d %v", code, got)
	}
	if files := parkFiles(t, r.auditDir); len(files) != 0 {
		t.Errorf("%d park files are left after a close", len(files))
	}
	seen := false
	for _, row := range auditRows(t, filepath.Dir(r.auditDir)) {
		if row["rule"] == policy.RuleParkClosed {
			seen = true
		}
	}
	if !seen {
		t.Error("the close left no fact in the audit log")
	}
	if code, _ := doJSON(t, r.srv, http.MethodPost, "/parks/close", "the-bearer", map[string]any{"id": id}); code != http.StatusNotFound {
		t.Errorf("closing a closed park answered %d, want 404", code)
	}
	if code, _ := doJSON(t, r.srv, http.MethodPost, "/parks/close", "", map[string]any{"id": id}); code != http.StatusUnauthorized {
		t.Errorf("closing with no bearer answered %d, want 401", code)
	}
	if code, _ := doJSON(t, r.srv, http.MethodPost, "/parks/close", r.tok, map[string]any{"id": id}); code != http.StatusUnauthorized {
		t.Errorf("closing under the run's own capability answered %d, want 401", code)
	}
}

// SETTLE TAKES BACK A TAP ALREADY PAST ITS CHECKS: a presentation that has been accepted but not yet spent cannot spend once the settle has
// answered, so the card may say what it says. The park stays open and a later tap with a new approval number works.
func TestSettleVoidsAPresentationAlreadyPastItsChecks(t *testing.T) {
	r := newParkRig(t, "task-leg:run-30")
	id, call := r.parkOne(t, "toolu_v1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	// What /authorize builds, up to the moment it would spend.
	pol := p.srv.currentPolicy()
	inFlight := signedTap(call, "921")
	inFlight.Principal, inFlight.Kind = "task:nightly", "perform"
	verdict := pol.Decide(inFlight)
	if !verdict.Spends() || verdict.Decision.Decision != "allow" {
		t.Fatalf("setup: the tap was %v/%v spends=%v, want accepted and not yet spent", verdict.Decision.Decision, verdict.Decision.Rule, verdict.Spends())
	}
	if code, got := doJSON(t, p.srv, http.MethodPost, "/parks/settle", "the-bearer", map[string]any{"id": id, "approval_id": "921"}); code != http.StatusOK || got["spent"] != false {
		t.Fatalf("settling answered %d %v", code, got)
	}
	if got, spent := pol.Spend(inFlight, verdict); spent || got.Decision == "allow" {
		t.Errorf("the voided presentation spent after the settle: %v/%v spent=%v", got.Decision, got.Rule, spent)
	}
	if policy.ParkSpent(id) {
		t.Error("the voided presentation burned the park")
	}
	attacks.Check(t, "rt-59", !t.Failed())
}
