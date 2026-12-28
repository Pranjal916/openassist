package server

import (
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// A reload applies the policy's max_action_len to the card, the way startup does; a value the
// loader refuses refuses the reload and the old bound and policy stay live.
func TestAReloadAppliesTheActionBoundAndARefusedOneKeepsTheOld(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	config := filepath.Join(dir, "policy.json")
	write := func(n int) {
		body, _ := json.Marshal(map[string]any{
			"version": 6, "max_live_caller_keys": 64, "per_caller_queue_depth": 4,
			"max_subagent_depth": 1, "max_subagent_slots": 2, "agent": map[string]any{}, "max_action_len": n, "run_grant_ttl_secs": 1200,
			"allow": []string{"Read"}, "namespaces": map[string]any{"work": map[string]any{}},
		})
		if err := os.WriteFile(config, body, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(16384)
	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatal(err)
	}
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	if err := digest.SetMaxActionLen(16384); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = digest.SetMaxActionLen(16384) })
	server := newServer(Options{PolicyPath: config, Policy: pol, Auditor: auditor, Token: "t-reload"})
	long := map[string]any{"command": strings.Repeat("x", 5000)}
	reload := func() int {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/reload", nil)
		r.Header.Set("Authorization", "Bearer t-reload")
		server.handleReload(w, r)
		return w.Code
	}

	write(2048)
	if code := reload(); code != 200 {
		t.Fatalf("a valid changed bound was refused: %d", code)
	}
	if got := len(digest.Action("Bash", long)); got != 2048 {
		t.Fatalf("the card is %d bytes after reloading max_action_len 2048", got)
	}
	// Invalid for the loader: the reload is refused and the previous bound stays.
	write(5)
	if code := reload(); code != 500 {
		t.Fatalf("an invalid bound was not refused: %d", code)
	}
	if got := len(digest.Action("Bash", long)); got != 2048 {
		t.Fatalf("a refused reload changed the card to %d bytes", got)
	}
	if server.currentPolicy().MaxActionLen != 2048 {
		t.Fatal("a refused reload replaced the policy")
	}
}

// One reload is whole: the load, the bound and the policy swap happen under the reload mutex,
// and a second reload is refused (409) rather than queued behind it.
func TestAReloadDuringAReloadIsRefusedNotQueued(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	config := filepath.Join(dir, "policy.json")
	write := func(n int) {
		body, _ := json.Marshal(map[string]any{
			"version": 6, "max_live_caller_keys": 64, "per_caller_queue_depth": 4,
			"max_subagent_depth": 1, "max_subagent_slots": 2, "agent": map[string]any{}, "max_action_len": n, "run_grant_ttl_secs": 1200,
			"allow": []string{"Read"}, "namespaces": map[string]any{"work": map[string]any{}},
		})
		if err := os.WriteFile(config, body, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(16384)
	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatal(err)
	}
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	if err := digest.SetMaxActionLen(16384); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = digest.SetMaxActionLen(16384) })
	server := newServer(Options{PolicyPath: config, Policy: pol, Auditor: auditor, Token: "t-mu"})
	long := map[string]any{"command": strings.Repeat("x", 5000)}
	write(2048) // the file now differs from the running policy
	before := len(digest.Action("Bash", long))
	if before == 2048 {
		t.Fatal("the control is vacuous: the running bound is already 2048")
	}
	reload := func() int {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/reload", nil)
		r.Header.Set("Authorization", "Bearer t-mu")
		server.handleReload(w, r)
		return w.Code
	}
	server.reloadMu.Lock() // a reload is in flight
	done := make(chan int, 1)
	go func() { done <- reload() }()
	select {
	case code := <-done:
		if code != 409 {
			t.Fatalf("a reload during a reload answered %d, want 409", code)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("a reload queued behind a reload in flight instead of being refused")
	}
	if got := len(digest.Action("Bash", long)); got != before {
		t.Fatalf("the refused reload changed the card bound (%d bytes, was %d)", got, before)
	}
	if server.currentPolicy().MaxActionLen != 16384 {
		t.Fatal("the refused reload replaced the policy")
	}
	server.reloadMu.Unlock()
	if code := reload(); code != 200 { // control: with nothing in flight it runs and applies
		t.Fatalf("a reload with nothing in flight answered %d", code)
	}
	if got := len(digest.Action("Bash", long)); got != 2048 {
		t.Fatalf("the unlocked reload did not apply the new bound: card is %d bytes", got)
	}
	if server.currentPolicy().MaxActionLen != 2048 {
		t.Fatal("the unlocked reload did not replace the policy")
	}
}

// The auditor's fairness bounds apply at start only, so a reload that changes either is refused
// naming the key, and the old policy stays live; one that leaves them unchanged succeeds.
func TestAReloadThatChangesAFairnessBoundIsRefused(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	config := filepath.Join(dir, "policy.json")
	write := func(ceiling, depth, slots int) {
		body, _ := json.Marshal(map[string]any{
			"version": 6, "max_live_caller_keys": ceiling, "per_caller_queue_depth": depth,
			"max_subagent_depth": 1, "max_subagent_slots": slots, "agent": map[string]any{}, "max_action_len": 16384, "run_grant_ttl_secs": 1200,
			"allow": []string{"Read"}, "namespaces": map[string]any{"work": map[string]any{}},
		})
		if err := os.WriteFile(config, body, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write(64, 4, 2)
	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatal(err)
	}
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = auditor.Close() })
	server := newServer(Options{PolicyPath: config, Policy: pol, Auditor: auditor, Token: "t-reload"})
	reload := func() (int, string) {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/reload", nil)
		r.Header.Set("Authorization", "Bearer t-reload")
		server.handleReload(w, r)
		return w.Code, w.Body.String()
	}
	for _, c := range []struct {
		name           string
		ceiling, depth int
	}{{"max_live_caller_keys", 32, 4}, {"per_caller_queue_depth", 64, 8}} {
		write(c.ceiling, c.depth, 2)
		if code, body := reload(); code != 500 || !strings.Contains(body, "restart to change "+c.name) {
			t.Fatalf("a changed %s: %d %s", c.name, code, body)
		}
		if p := server.currentPolicy(); p.MaxLiveCallerKeys != 64 || p.PerCallerQueueDepth != 4 {
			t.Fatalf("a refused reload replaced the policy: %+v", p)
		}
	}
	// Unchanged bounds, another field changed: accepted and applied.
	write(64, 4, 3)
	if code, body := reload(); code != 200 {
		t.Fatalf("a reload leaving the bounds alone was refused: %d %s", code, body)
	}
	if server.currentPolicy().MaxSubagentSlots != 3 {
		t.Fatal("an accepted reload did not apply")
	}
}
