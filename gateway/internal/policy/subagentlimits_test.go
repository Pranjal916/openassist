package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE SUBAGENT BOUNDS ARE REQUIRED KEYS: a policy file without them, or with a value that is
// not a positive integer, refuses to load and names the key. Nothing falls back.
func TestTheSubagentBoundsAreRequiredAndNamed(t *testing.T) {
	const fair = `"max_live_caller_keys":64,"per_caller_queue_depth":4,`
	const tail = `"namespaces":{"work":{}}}`
	cases := []struct {
		name, body, key string
	}{
		{"missing depth", `{"version":6,` + fair + `"max_subagent_slots":2,"agent":{},` + tail, "max_subagent_depth"},
		{"missing slots", `{"version":6,` + fair + `"max_subagent_depth":1,` + tail, "max_subagent_slots"},
		{"zero depth", `{"version":6,` + fair + `"max_subagent_depth":0,"max_subagent_slots":2,"agent":{},` + tail, "max_subagent_depth"},
		{"negative slots", `{"version":6,` + fair + `"max_subagent_depth":1,"max_subagent_slots":-1,` + tail, "max_subagent_slots"},
		{"fractional depth", `{"version":6,` + fair + `"max_subagent_depth":1.5,"max_subagent_slots":2,"agent":{},` + tail, "max_subagent_depth"},
		{"string slots", `{"version":6,` + fair + `"max_subagent_depth":1,"max_subagent_slots":"2",` + tail, "max_subagent_slots"},
	}
	for _, c := range cases {
		path := filepath.Join(t.TempDir(), "policy.json")
		if err := os.WriteFile(path, []byte(c.body), 0o600); err != nil {
			t.Fatal(err)
		}
		_, err := LoadPolicy(path)
		if err == nil {
			t.Errorf("%s: loaded, want a refusal", c.name)
			continue
		}
		if !strings.Contains(err.Error(), c.key) {
			t.Errorf("%s: the refusal does not name %s: %v", c.name, c.key, err)
		}
	}
}

// The shipped file carries both explicitly: today's values, written down, not a code default.
func TestTheShippedPolicyCarriesTheSubagentBounds(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if p.MaxSubagentDepth != 1 || p.MaxSubagentSlots != 2 {
		t.Errorf("shipped bounds = %d/%d, want 1/2", p.MaxSubagentDepth, p.MaxSubagentSlots)
	}
}

// THE DEPTH IS READ, NOT REMEMBERED: a spawn claiming depth one and no parent is refused as
// nested under a ceiling of one and is not under a ceiling of two. Negative control: a claim
// of depth two is refused under both.
func TestTheDepthCeilingIsTheLoadedValue(t *testing.T) {
	dir := freshScope(t)
	spawnAt := func(depth int) ToolCall {
		c := spawnCall(dir, map[string]any{"task": "x", "title": "y"})
		c.Depth = depth
		return c
	}
	one := subagentPolicy()
	one.MaxSubagentDepth = 1
	two := subagentPolicy()
	two.MaxSubagentDepth = 2
	for _, c := range []struct {
		name   string
		p      *Policy
		depth  int
		nested bool
	}{
		{"depth 1 under one", one, 1, true},
		{"depth 1 under two", two, 1, false},
		{"depth 2 under two", two, 2, true},
		{"depth 2 under one", one, 2, true},
	} {
		got := c.p.Authorize(spawnAt(c.depth))
		if (got.Rule == RuleSpawnNested) != c.nested {
			t.Errorf("%s answered %s/%s; nested refusal should be %v", c.name, got.Decision, got.Rule, c.nested)
		}
	}
}
