package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The sentinel's loader is strict, and the edge's bounds live in the same file: a policy that
// carries the `edge` block must load here, or the sentinel refuses to start on the very file the
// edge needs. The control: a block this build does not know is still refused, so the strictness
// that makes the first half matter is intact.
func TestAPolicyCarryingTheEdgeBlockLoadsAndAnUnknownBlockStillRefuses(t *testing.T) {
	const base = `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,` +
		`"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,`
	load := func(extra string) error {
		path := filepath.Join(t.TempDir(), "policy.json")
		if err := os.WriteFile(path, []byte(base+extra+`"namespaces":{"work":{}}}`), 0o600); err != nil {
			t.Fatal(err)
		}
		_, err := LoadPolicy(path)
		return err
	}
	if err := load(`"edge":{"body_bytes_max":2000000},`); err != nil {
		t.Fatalf("a policy with an edge block: %v", err)
	}
	if err := load(`"surprise":{"x":1},`); err == nil || !strings.Contains(err.Error(), "surprise") {
		t.Fatalf("control, an unknown block: %v, want a refusal naming it", err)
	}
}
