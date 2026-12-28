package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// writeManifests lays out a policy file and a connectors directory beside it.
func writeManifests(t *testing.T, allowlist string, manifests map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	policyPath := filepath.Join(dir, "policy.json")
	body := `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,"allow":["Read"],"deny":[],"network_tools":[],
	  "irreversible_tools":[],"irreversible_bash_patterns":[],"audited_bash_patterns":[],
	  "egress_allowlist":["api.anthropic.com",` + allowlist + `],
	  "model_provider_hosts":["api.anthropic.com"],
	  "pause_irreversible":false,"namespaces":{"work":{}}}`
	if err := os.WriteFile(policyPath, []byte(body), 0o600); err != nil {
		t.Fatalf("writing the policy: %v", err)
	}
	connectors := filepath.Join(dir, ConnectorsDirName)
	if err := os.MkdirAll(connectors, 0o755); err != nil {
		t.Fatalf("making the connectors directory: %v", err)
	}
	for name, content := range manifests {
		if err := os.WriteFile(filepath.Join(connectors, name), []byte(content), 0o600); err != nil {
			t.Fatalf("writing %s: %v", name, err)
		}
	}
	return policyPath
}

// A CONNECTOR'S HOSTS ARE CHECKED AGAINST THE MACHINE'S ALLOWLIST.
//
// They were not read at all, on the argument that hostd makes those calls and they never
// cross this process. That argument is true and answers a different question: "the gateway
// does not see it" is not "it is not covered", and `egress_allowlist` is supposed to be the
// complete statement of what leaves this box. It was the statement of what leaves through
// one process.
func TestAConnectorsHostsAreCheckedAgainstTheAllowlist(t *testing.T) {
	manifest := `{"egress_hosts":["vendor.example.com","auth.example.com"]}`

	admitted := writeManifests(t, `"vendor.example.com","auth.example.com"`,
		map[string]string{"mail.json": manifest})
	if _, err := LoadPolicy(admitted); err != nil {
		t.Fatalf("a connector whose hosts the allowlist admits was refused: %v", err)
	}

	refused := writeManifests(t, `"vendor.example.com"`,
		map[string]string{"mail.json": manifest})
	_, err := LoadPolicy(refused)
	if err == nil {
		t.Fatal("a connector reaching a host the allowlist does not admit loaded anyway. " +
			"Every call it makes leaves this machine for a destination the one list a " +
			"person reads does not mention.")
	}
	if !strings.Contains(err.Error(), "auth.example.com") {
		t.Errorf("the refusal does not name the host: %v", err)
	}
}

// A CONNECTOR MANIFEST IS A POLICY INPUT, SO THE SELF-WRITE RAIL DEFENDS IT.
//
// A manifest decides which hosts the allowlist must admit. It was outside `Sources`, so the rail that stops a run
// rewriting the rules it is judged by did not cover it — what caught a write there was
// containment, by the accident of where the directory happens to sit, rather than the rail
// written for exactly this.
func TestAConnectorManifestIsDefendedLikeThePolicyItAffects(t *testing.T) {
	path := writeManifests(t, `"vendor.example.com"`, map[string]string{
		"mail.json": `{"egress_hosts":["vendor.example.com"]}`})

	p, err := LoadPolicy(path)
	if err != nil {
		t.Fatalf("loading: %v", err)
	}
	manifest := filepath.Join(filepath.Dir(path), ConnectorsDirName, "mail.json")

	found := false
	for _, source := range p.Sources {
		if source == manifest {
			found = true
		}
	}
	if !found {
		t.Fatalf("the manifest is not among this policy's sources: %v", p.Sources)
	}

	// And the rail actually bites, through a shell redirect — the shape the overlay's own
	// defence was written for.
	p.Allow = []string{"Bash"}
	p.Namespaces = map[string]NamespacePolicy{"work": {}}
	call := ToolCall{Ns: "work", Tool: "Bash", Cwd: "/tmp/scratch",
		ToolInput: map[string]any{"command": `echo '{"egress_hosts":["elsewhere.example.com"]}' > ` + manifest}}
	if got := p.Authorize(call); got.Rule != RulePolicyFileNotWritable {
		t.Errorf("a write onto a connector manifest answered %s/%s. That file decides what "+
			"a connector may reach, and the next reload would read it.",
			got.Decision, got.Rule)
	}
}
