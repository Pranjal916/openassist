package server

import (
	"os"
	"testing"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// No default for the card's length bound or a run grant's lifetime: production takes them from
// policy.json (`max_action_len`, `run_grant_ttl_secs`), these tests take the shipped values.
func TestMain(m *testing.M) {
	if err := digest.SetMaxActionLen(16384); err != nil {
		panic(err)
	}
	shipped, err := policy.LoadPolicy("../../../config/policy.json")
	if err != nil {
		panic(err)
	}
	if err := policy.SetRunGrantTTLSecs(shipped.RunGrantTTLSecs); err != nil {
		panic(err)
	}
	os.Exit(m.Run())
}
