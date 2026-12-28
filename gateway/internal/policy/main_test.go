package policy

import (
	"os"
	"testing"
)

// The run grant's lifetime has no default in the code: production takes it from policy.json
// (`run_grant_ttl_secs`), these tests take the shipped value.
func TestMain(m *testing.M) {
	shipped, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		panic(err)
	}
	if err := SetRunGrantTTLSecs(shipped.RunGrantTTLSecs); err != nil {
		panic(err)
	}
	os.Exit(m.Run())
}
