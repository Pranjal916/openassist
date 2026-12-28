package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The `agent` block is the agent's own limits, read only by the Python side. The gateway
// requires the block and that it is a JSON object, and types nothing inside it: that is what
// lets a new agent-only limit land without touching this package. Control: absent and
// non-object values are refused naming the key; any object loads.
func TestAgentBlockIsRequiredAndPassesThroughUntyped(t *testing.T) {
	const head = `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,` +
		`"max_subagent_depth":1,"max_subagent_slots":2,"max_action_len":16384,"run_grant_ttl_secs":1200,`
	const tail = `"namespaces":{"work":{}}}`
	cases := []struct {
		name, mid string
		ok        bool
	}{
		{"absent", ``, false},
		{"null", `"agent":null,`, false},
		{"array", `"agent":[],`, false},
		{"scalar", `"agent":5,`, false},
		{"string", `"agent":"x",`, false},
		{"empty object", `"agent":{},`, true},
		// The whole point: a key this package has never heard of loads.
		{"future limit", `"agent":{"future_limit":3},`, true},
		// Loads at the Go level. The Python reader (rails.agent_optional_positive_int) is the
		// one that refuses a zero; the gateway does not look inside the block.
		{"zero strikes", `"agent":{"max_chain_strikes":0},`, true},
	}
	for _, c := range cases {
		path := filepath.Join(t.TempDir(), "policy.json")
		if err := os.WriteFile(path, []byte(head+c.mid+tail), 0o600); err != nil {
			t.Fatal(err)
		}
		_, err := LoadPolicy(path)
		if c.ok && err != nil {
			t.Errorf("%s: refused: %v", c.name, err)
		}
		if !c.ok && (err == nil || !strings.Contains(err.Error(), "agent")) {
			t.Errorf("%s: want a refusal naming agent, got %v", c.name, err)
		}
	}
}
