package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"openassist/gateway/internal/egress"
)

// shippedCheckedDir is the checked catalog the product ships, one file per entry (core/workload/catalog.py reads the same directory).
const shippedCheckedDir = "../../../config/plugins/checked"

// shippedCheckedList is the catalog as one list, `{"plugins": [...]}`, its entries in the sorted order of their files as the console reads
// them. A file whose name starts with `_` is one of the catalog's own lists (`_spaces.json`), not a plugin entry.
func shippedCheckedList(t *testing.T) []byte {
	t.Helper()
	files, err := filepath.Glob(filepath.Join(shippedCheckedDir, "*.json"))
	if err != nil || len(files) == 0 {
		t.Fatalf("cannot read the shipped checked catalog: %v (%d files)", err, len(files))
	}
	sort.Strings(files)
	entries := []json.RawMessage{}
	for _, file := range files {
		if strings.HasPrefix(filepath.Base(file), "_") {
			continue
		}
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		entries = append(entries, raw)
	}
	body, err := json.Marshal(map[string]any{"plugins": entries})
	if err != nil {
		t.Fatal(err)
	}
	return body
}

// checkedHosts is every host any server of any entry of the checked list names, by "entry/server".
func checkedHosts(t *testing.T, body []byte) map[string][]string {
	t.Helper()
	var list struct {
		Plugins []struct {
			Name  string `json:"name"`
			Block struct {
				Servers map[string]struct {
					Hosts []string `json:"hosts"`
				} `json:"servers"`
			} `json:"block"`
		} `json:"plugins"`
	}
	if err := json.Unmarshal(body, &list); err != nil {
		t.Fatalf("the checked list does not parse: %v", err)
	}
	found := map[string][]string{}
	for _, plugin := range list.Plugins {
		for server, row := range plugin.Block.Servers {
			found[plugin.Name+"/"+server] = row.Hosts
		}
	}
	return found
}

// EVERY HOST OF A CHECKED PLUGIN IS ONE THE SENTINEL ADMITS. A plugin whose block names a host the egress allowlist does not
// admit is turned off by the sentinel (`host_not_admitted`), so an entry that lands on the list with such a host would install
// and come up off. The sentinel alone decides which hosts it admits, so the shipped list is held to the shipped allowlist here,
// at build time, and nothing in the console keeps a second copy of the rule. The control is the same check refusing a host the
// allowlist does not list.
func TestEveryHostOfEveryCheckedPluginIsOneTheShippedEgressAllowlistAdmits(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatalf("cannot load the shipped policy: %v", err)
	}
	for server, hosts := range checkedHosts(t, shippedCheckedList(t)) {
		for _, host := range hosts {
			if !egress.HostAllowed(host, p.EgressAllowlist) {
				t.Errorf("%s names %q, which egress_allowlist does not admit: list the host in config/policy.json or drop it from the entry", server, host)
			}
		}
	}
	listed := checkedHosts(t, []byte(`{"plugins":[{"name":"x","block":{"servers":{"s":{"hosts":["unlisted.example"]}}}}]}`))
	if len(listed["x/s"]) != 1 || egress.HostAllowed(listed["x/s"][0], p.EgressAllowlist) {
		t.Errorf("the control host is admitted, so this test would pass for any entry")
	}
}
