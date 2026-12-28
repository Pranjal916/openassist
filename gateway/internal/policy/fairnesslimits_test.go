package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE AUDIT FAIRNESS BOUNDS ARE REQUIRED KEYS: a policy file without them, or with a value
// that is not a positive integer, refuses to load and names the key. Nothing falls back.
func TestTheFairnessBoundsAreRequiredAndNamed(t *testing.T) {
	const tail = `"namespaces":{"work":{}}}`
	cases := []struct {
		name, body, key string
	}{
		{"missing ceiling", `{"version":6,"per_caller_queue_depth":4,` + tail, "max_live_caller_keys"},
		{"missing depth", `{"version":6,"max_live_caller_keys":64,` + tail, "per_caller_queue_depth"},
		{"zero ceiling", `{"version":6,"max_live_caller_keys":0,"per_caller_queue_depth":4,` + tail, "max_live_caller_keys"},
		{"negative depth", `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":-1,` + tail, "per_caller_queue_depth"},
		{"fractional ceiling", `{"version":6,"max_live_caller_keys":6.5,"per_caller_queue_depth":4,` + tail, "max_live_caller_keys"},
		{"string depth", `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":"4",` + tail, "per_caller_queue_depth"},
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

// The shipped file carries both explicitly: the documented values, not a code default.
func TestTheShippedPolicyCarriesTheFairnessBounds(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	if p.MaxLiveCallerKeys != 64 || p.PerCallerQueueDepth != 4 {
		t.Errorf("shipped bounds = %d/%d, want 64/4", p.MaxLiveCallerKeys, p.PerCallerQueueDepth)
	}
}
