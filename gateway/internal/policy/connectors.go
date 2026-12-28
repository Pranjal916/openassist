package policy

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"openassist/gateway/internal/egress"
)

// ConnectorsDirName is where a connector's manifest lives, beside the policy file. One
// manifest per connector: the process it starts, the tools it offers, the hosts it reaches.
const ConnectorsDirName = "connectors"

// connectorManifest is the part of a manifest the gateway reads; the pin, vet hash, vendor, scopes and consent-card
// prose belong to the admission gate and the consent layer. The tools a plugin offers are not
// declared here; they come from the plugin store (plugins.go). Both declare where they reach and are checked against the
// machine's allowlist, which is what makes `egress_allowlist` the complete statement of what leaves this box, not only
// what leaves through this process.
type connectorManifest struct {
	// EgressHosts is a connector's vendor endpoints — the field the consent card
	// renders verbatim, so it is the one the owner actually agreed to.
	EgressHosts []string `json:"egress_hosts"`
}

// connectorSet is everything the manifests beside the policy file contribute.
type connectorSet struct {
	// Hosts is every host any manifest declares, checked against the machine's allowlist.
	Hosts []string
	// Sources are the manifest paths, absolute — policy inputs, so files to defend.
	Sources []string
}

// loadConnectors reads every manifest beside the policy file.
// An absent directory is the ordinary case; a manifest that exists and cannot be read is an
// error, because degrading to "declares nothing" would be a boundary quietly enforcing a
// different file than the one on disk.
func loadConnectors(policyPath string) (connectorSet, error) {
	dir := filepath.Join(filepath.Dir(policyPath), ConnectorsDirName)
	entries, err := os.ReadDir(dir)
	if err != nil {
		if os.IsNotExist(err) {
			return connectorSet{}, nil
		}
		return connectorSet{}, fmt.Errorf("reading connector manifests in %q: %w", dir, err)
	}

	var hosts []string
	// Every manifest is a policy input, so a file this gateway defends: it decides which hosts
	// the allowlist must admit.
	var sources []string
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		if !entry.IsDir() && strings.HasSuffix(entry.Name(), ".json") {
			names = append(names, entry.Name())
		}
	}
	// Sorted, so an error is reported against the same manifest on every machine rather than
	// against whichever the filesystem listed first.
	sort.Strings(names)

	for _, name := range names {
		path := filepath.Join(dir, name)
		if abs, absErr := filepath.Abs(path); absErr == nil {
			sources = append(sources, filepath.Clean(abs))
		}
		body, readErr := os.ReadFile(path)
		if readErr != nil {
			return connectorSet{}, fmt.Errorf("reading connector manifest %q: %w", path, readErr)
		}
		var manifest connectorManifest
		if jsonErr := json.Unmarshal(body, &manifest); jsonErr != nil {
			return connectorSet{}, fmt.Errorf("parsing connector manifest %q: %w", path, jsonErr)
		}
		hosts = append(hosts, manifest.EgressHosts...)
	}
	return connectorSet{Hosts: hosts, Sources: sources}, nil
}

func contains(haystack []string, needle string) bool {
	for _, item := range haystack {
		if item == needle {
			return true
		}
	}
	return false
}

// validateConnectorEgress refuses a manifest that declares a host the machine's allowlist does
// not admit: otherwise the connector installs and every call is refused one check later with
// nothing saying why.
func validateConnectorEgress(hosts []string, allowlist []string) error {
	for _, host := range hosts {
		h := strings.TrimSpace(host)
		if h == "" {
			continue
		}
		if !egress.HostAllowed(h, allowlist) {
			return fmt.Errorf("a connector declares egress to %q, which egress_allowlist "+
				"does not admit. Every call it makes would be refused one check later, so "+
				"the connector is installed and cannot work — add the host, or stop "+
				"declaring it", h)
		}
	}
	return nil
}
