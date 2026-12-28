package main

import (
	"openassist/gateway/internal/attacks"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/policy"
)

// sentinelTable is a hop table shaped like deploy/uids.table; the policy package's shipped_test.go
// holds the real file to the shipped policy.
const sentinelTable = `group 65532
service console 65541
service sentinel 65542
service vault 65543
service ghost 65545
service agent 65544
service edge 65547
hop agent sentinel unix
hop console sentinel unix
hop vault sentinel unix
hop sentinel sentinel unix
hop edge sentinel unix
`

func shippedPolicyAndTable(t *testing.T) (*policy.Policy, string) {
	t.Helper()
	t.Setenv("OPENASSIST_DATA_DIR", t.TempDir())
	pol, err := policy.LoadPolicy(filepath.Join("..", "..", "..", "config", "policy.json"))
	if err != nil {
		t.Fatalf("the shipped policy does not load: %v", err)
	}
	return pol, sentinelTable
}

// THE SHIPPED POLICY AND THE SHIPPED HOP TABLE AGREE, and a start on either disagreement is
// refused naming the key. Each refusal has its control: the unedited pair starts.
func TestTheGatewayRefusesToStartWhenThePolicyAndTheHopTableDisagree(t *testing.T) {
	pol, text := shippedPolicyAndTable(t)
	table, err := hops.ParseTable(text)
	if err != nil {
		t.Fatal(err)
	}
	if err := checkServices(pol, table); err != nil {
		t.Fatalf("control: the shipped policy and hop table disagree: %v", err)
	}

	// a new caller of the sentinel with no entry in the policy
	more, err := hops.ParseTable(text + "hop ghost sentinel unix\n")
	if err != nil {
		t.Fatal(err)
	}
	err = checkServices(pol, more)
	if err == nil || !strings.Contains(err.Error(), "services.sentinel.ghost") {
		t.Errorf("a hop-table caller with no entry: %v, want a refusal naming services.sentinel.ghost", err)
	}

	// an entry for a service the table does not list as a caller
	fewer, err := hops.ParseTable(strings.Replace(text, "hop vault sentinel unix\n", "", 1))
	if err != nil {
		t.Fatal(err)
	}
	err = checkServices(pol, fewer)
	if err == nil || !strings.Contains(err.Error(), "services.sentinel.vault") {
		t.Errorf("an entry naming a non-caller: %v, want a refusal naming services.sentinel.vault", err)
	}

	// the upgrade case: a policy file without the block is refused with the key named
	bare := &policy.Policy{}
	err = checkServices(bare, table)
	if err == nil || !strings.Contains(err.Error(), "services.sentinel is required") {
		t.Errorf("a policy without the block: %v, want a refusal saying services.sentinel is required", err)
	}
	attacks.Check(t, "idn-05", !t.Failed())
}
