package policy

import (
	"encoding/json"
	"os"
	"testing"

	"openassist/gateway/internal/egress"
)

// shippedKnownHostsPath is the list of services' API hosts the console infers a plugin's hosts from when it brought none
// (core/plugins/adapters/knownhosts.py reads the same file).
const shippedKnownHostsPath = "../../../config/plugins/known-hosts.json"

// knownHosts is every host the file names, by service.
func knownHosts(t *testing.T, body []byte) map[string][]string {
	t.Helper()
	var list struct {
		Services map[string]struct {
			Hosts []string `json:"hosts"`
		} `json:"services"`
	}
	if err := json.Unmarshal(body, &list); err != nil {
		t.Fatalf("the known hosts do not parse: %v", err)
	}
	found := map[string][]string{}
	for service, row := range list.Services {
		found[service] = row.Hosts
	}
	return found
}

// EVERY INFERRED HOST IS ONE THE SENTINEL ADMITS, as for the checked list: a plugin inferred onto a host the egress allowlist does not
// admit is turned off by the sentinel (`host_not_admitted`), so a host that lands in the known hosts without being listed in the
// policy would install and come up off. The sentinel alone decides which hosts it admits, and nothing in the console keeps a copy.
func TestEveryKnownHostIsOneTheShippedEgressAllowlistAdmits(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	body, err := os.ReadFile(shippedKnownHostsPath)
	if err != nil {
		t.Fatalf("cannot read the shipped known hosts: %v", err)
	}
	known := knownHosts(t, body)
	if len(known) == 0 {
		t.Fatalf("the known hosts name no service, so this test would pass for any file")
	}
	for service, hosts := range known {
		for _, host := range hosts {
			if !egress.HostAllowed(host, p.EgressAllowlist) {
				t.Errorf("%s names %q, which egress_allowlist does not admit: list the host in config/policy.json or drop it from the known hosts", service, host)
			}
		}
	}
	control := knownHosts(t, []byte(`{"services":{"x":{"hosts":["unlisted.example"]}}}`))
	if len(control["x"]) != 1 || egress.HostAllowed(control["x"][0], p.EgressAllowlist) {
		t.Errorf("the control host is admitted, so this test would pass for any file")
	}
}
