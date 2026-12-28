package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// max_bash_seconds is optional (absent loads) but when present must not be negative. Negative
// control: the same file without the key, and with a positive value, loads.
func TestMaxBashSecondsRefusesNegativeAndAllowsAbsent(t *testing.T) {
	const head = `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,` +
		`"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,`
	const tail = `"namespaces":{"work":{}}}`
	cases := []struct {
		name, mid string
		ok        bool
	}{
		{"absent", ``, true},
		{"positive", `"max_bash_seconds":3600,`, true},
		{"negative", `"max_bash_seconds":-1,`, false},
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
		if !c.ok && (err == nil || !strings.Contains(err.Error(), "max_bash_seconds")) {
			t.Errorf("%s: want a refusal naming max_bash_seconds, got %v", c.name, err)
		}
	}
}
