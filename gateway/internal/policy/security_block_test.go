package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// security is the Python side's block of owner bounds: absent loads, an object loads, anything
// else is refused naming the key.
func TestSecurityBlockMustBeAnObjectWhenPresent(t *testing.T) {
	const head = `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,` +
		`"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,`
	const tail = `"namespaces":{"work":{}}}`
	for _, c := range []struct {
		name, mid string
		ok        bool
	}{
		{"absent", ``, true},
		{"object", `"security":{"verdict_max_age_secs":604800},`, true},
		{"array", `"security":[],`, false},
		{"scalar", `"security":7,`, false},
	} {
		path := filepath.Join(t.TempDir(), "policy.json")
		if err := os.WriteFile(path, []byte(head+c.mid+tail), 0o600); err != nil {
			t.Fatal(err)
		}
		_, err := LoadPolicy(path)
		if c.ok && err != nil {
			t.Errorf("%s: refused: %v", c.name, err)
		}
		if !c.ok && (err == nil || !strings.Contains(err.Error(), "security")) {
			t.Errorf("%s: want a refusal naming security, got %v", c.name, err)
		}
	}
}
