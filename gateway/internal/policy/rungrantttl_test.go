package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// run_grant_ttl_secs is a required security bound: missing, non-integer or out of range refuses
// to load and names the key. Negative control: the same file with a valid value loads.
func TestRunGrantTTLIsRequiredRangedAndNamed(t *testing.T) {
	const head = `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,` +
		`"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"max_action_len":16384,`
	const tail = `"namespaces":{"work":{}}}`
	cases := []struct {
		name, mid string
		ok        bool
	}{
		{"valid", `"run_grant_ttl_secs":1200,`, true},
		{"floor", `"run_grant_ttl_secs":60,`, true},
		{"ceiling", `"run_grant_ttl_secs":86400,`, true},
		{"missing", ``, false},
		{"zero", `"run_grant_ttl_secs":0,`, false},
		{"negative", `"run_grant_ttl_secs":-5,`, false},
		{"below floor", `"run_grant_ttl_secs":59,`, false},
		{"above ceiling", `"run_grant_ttl_secs":86401,`, false},
		{"fractional", `"run_grant_ttl_secs":1200.5,`, false},
		{"string", `"run_grant_ttl_secs":"1200",`, false},
	}
	for _, c := range cases {
		path := filepath.Join(t.TempDir(), "policy.json")
		if err := os.WriteFile(path, []byte(head+c.mid+tail), 0o600); err != nil {
			t.Fatal(err)
		}
		p, err := LoadPolicy(path)
		if c.ok {
			if err != nil {
				t.Errorf("%s: refused: %v", c.name, err)
			} else if p.RunGrantTTLSecs == 0 {
				t.Errorf("%s: loaded with no bound", c.name)
			}
			continue
		}
		if err == nil {
			t.Errorf("%s: loaded, want a refusal", c.name)
		} else if !strings.Contains(err.Error(), "run_grant_ttl_secs") {
			t.Errorf("%s: the refusal does not name run_grant_ttl_secs: %v", c.name, err)
		}
	}
}

// The shipped file carries the documented default, today's value: twenty minutes.
func TestTheShippedPolicyCarriesTheRunGrantTTLDefault(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if got := time.Duration(p.RunGrantTTLSecs) * time.Second; got != 20*time.Minute {
		t.Errorf("shipped run_grant_ttl_secs = %d, want the documented 20 minutes", p.RunGrantTTLSecs)
	}
	if err := SetRunGrantTTLSecs(p.RunGrantTTLSecs); err != nil {
		t.Fatalf("the shipped value is refused when applied: %v", err)
	}
	if RunGrantTTL() != 20*time.Minute {
		t.Errorf("RunGrantTTL() = %v after applying it", RunGrantTTL())
	}
}

func TestSetRunGrantTTLSecsRefusesWhatLoadRefuses(t *testing.T) {
	was := int(RunGrantTTL() / time.Second)
	t.Cleanup(func() { _ = SetRunGrantTTLSecs(was) })
	for _, n := range []int{0, -1, MinRunGrantTTLSecs - 1, MaxRunGrantTTLSecs + 1} {
		err := SetRunGrantTTLSecs(n)
		if err == nil || !strings.Contains(err.Error(), "run_grant_ttl_secs") {
			t.Errorf("SetRunGrantTTLSecs(%d) = %v, want a refusal naming the key", n, err)
		}
		if got := int(RunGrantTTL() / time.Second); got != was {
			t.Errorf("a refused %d moved the live bound from %d to %d", n, was, got)
		}
	}
}

func TestTheRunGrantLastsForTheConfiguredBound(t *testing.T) {
	was := int(RunGrantTTL() / time.Second)
	t.Cleanup(func() { _ = SetRunGrantTTLSecs(was) })
	if err := SetRunGrantTTLSecs(90); err != nil {
		t.Fatal(err)
	}
	dir := freshScope(t)
	p := fetchPolicy()
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })
	p.Authorize(signed(rmCall(dir, "s-1"), "9", "run"))
	if g := LiveGrants(); len(g) != 1 || g[0].Until-g[0].GrantedAt != (90*time.Second).Milliseconds() {
		t.Fatalf("a 90 s bound minted %+v", g)
	}
	withClock(t, func() time.Time { return t0.Add(91 * time.Second) })
	if n := len(LiveGrants()); n != 0 {
		t.Errorf("the grant outlived its 90 s bound: %d listed", n)
	}
}

// A grant lists the approval that gave it (core resolves the decider from that id) and when it
// last covered a call: never, until a repeat of what it admits is decided under it.
func TestAGrantCarriesItsApprovalAndWhenItLastCoveredACall(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	t0 := time.Now().Truncate(time.Millisecond)
	withClock(t, func() time.Time { return t0 })
	p.Authorize(signed(rmCall(dir, "s-1"), "9", "run"))
	g := LiveGrants()[0]
	if g.ApprovalID != "9" || g.LastUsed != 0 {
		t.Fatalf("a fresh grant lists as %+v; want approval 9 and never used", g)
	}

	other := ToolCall{TraceID: "t-1", SpanID: "s-2", Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput: map[string]any{"command": "rm -rf /workspace/other"}}
	withClock(t, func() time.Time { return t0.Add(time.Minute) })
	p.Authorize(other)
	if got := LiveGrants()[0].LastUsed; got != 0 {
		t.Errorf("a call the grant does not cover marked it used at %d", got)
	}

	withClock(t, func() time.Time { return t0.Add(2 * time.Minute) })
	if got := p.Authorize(rmCall(dir, "s-3")); got.Rule != RuleApprovedForTask {
		t.Fatalf("the repeat answered %s/%s", got.Decision, got.Rule)
	}
	withClock(t, func() time.Time { return t0.Add(3 * time.Minute) })
	p.Authorize(rmCall(dir, "s-4"))
	if got, want := LiveGrants()[0].LastUsed, t0.Add(3*time.Minute).UnixMilli(); got != want {
		t.Errorf("last used = %d, want the time of the latest covered call %d", got, want)
	}
}

// Taint is a security boundary, not a grant: the owner tightening the grant knob to its floor
// must not drop a read that a turn of up to 1800 s is still inside.
func TestTaintOutlivesAShortGrantBound(t *testing.T) {
	was := int(RunGrantTTL() / time.Second)
	t.Cleanup(func() { _ = SetRunGrantTTLSecs(was) })
	if err := SetRunGrantTTLSecs(MinRunGrantTTLSecs); err != nil {
		t.Fatal(err)
	}
	if got := TaintTTL(); got != MinTaintTTL {
		t.Fatalf("TaintTTL() = %v at the 60 s grant floor, want %v", got, MinTaintTTL)
	}
	freshTaintScope(t)
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })
	recordTaint("t-short", "bash", "", "")
	withClock(t, func() time.Time { return t0.Add(10 * time.Minute) })
	if len(liveEntries("t-short")) == 0 {
		t.Error("taint was dropped 10 minutes after a read under a 60 s grant bound")
	}
	if err := SetRunGrantTTLSecs(MaxRunGrantTTLSecs); err != nil {
		t.Fatal(err)
	}
	if got := TaintTTL(); got != RunGrantTTL() {
		t.Errorf("TaintTTL() = %v with a long grant bound, want %v", got, RunGrantTTL())
	}
}
