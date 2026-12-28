package main

import (
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/policy"
)

// checkServices holds the policy's `services.sentinel` block to the hop table: every unix caller
// of the sentinel has an entry and every entry names such a caller. A gateway that is not behind
// a hop table never calls it.
func checkServices(pol *policy.Policy, table hops.Table) error {
	return pol.ServiceGrants.CheckCallers(table.Callers(hopCallee))
}
