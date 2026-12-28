package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// max_action_len is a required security bound: missing, non-integer or out of range refuses
// to load and names the key. Negative control: the same file with a valid value loads.
func TestMaxActionLenIsRequiredRangedAndNamed(t *testing.T) {
	const head = `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,` +
		`"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"run_grant_ttl_secs":1200,`
	const tail = `"namespaces":{"work":{}}}`
	cases := []struct {
		name, mid string
		ok        bool
	}{
		{"valid", `"max_action_len":16384,`, true},
		{"floor", `"max_action_len":1024,`, true},
		{"ceiling", `"max_action_len":1048576,`, true},
		{"missing", ``, false},
		{"zero", `"max_action_len":0,`, false},
		{"negative", `"max_action_len":-5,`, false},
		{"below floor", `"max_action_len":1023,`, false},
		{"above ceiling", `"max_action_len":1048577,`, false},
		{"fractional", `"max_action_len":16384.5,`, false},
		{"string", `"max_action_len":"16384",`, false},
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
			} else if p.MaxActionLen == 0 {
				t.Errorf("%s: loaded with no bound", c.name)
			}
			continue
		}
		if err == nil {
			t.Errorf("%s: loaded, want a refusal", c.name)
		} else if !strings.Contains(err.Error(), "max_action_len") {
			t.Errorf("%s: the refusal does not name max_action_len: %v", c.name, err)
		}
	}
}

// The shipped file writes today's value down rather than leaving it to a code default.
func TestTheShippedPolicyCarriesMaxActionLen(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if p.MaxActionLen != 16384 {
		t.Errorf("shipped max_action_len = %d, want 16384", p.MaxActionLen)
	}
}
