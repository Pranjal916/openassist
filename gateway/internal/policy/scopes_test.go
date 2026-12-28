package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// copyShippedConnectors lays the shipped connector manifests beside a policy copied into dir, so the copy is
// loaded against them as the real one is.
func copyShippedConnectors(t *testing.T, dir string) {
	t.Helper()
	src, err := filepath.Glob(filepath.Join("..", "..", "..", "config", ConnectorsDirName, "*.json"))
	if err != nil || len(src) == 0 {
		t.Fatalf("no shipped connector manifests to copy: %v", err)
	}
	dst := filepath.Join(dir, ConnectorsDirName)
	if err := os.MkdirAll(dst, 0o755); err != nil {
		t.Fatal(err)
	}
	for _, file := range src {
		body, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dst, filepath.Base(file)), body, 0o600); err != nil {
			t.Fatal(err)
		}
	}
}

func loadWithScopes(t *testing.T, scopes string) (*Policy, error) {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "policy.json")
	extra := ""
	if scopes != "" {
		extra = `,"scopes":` + scopes
	}
	body := `{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,"max_subagent_depth":1,
	  "max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,"allow":["Read","memory_read","memory_search"],
	  "egress_allowlist":["vendor.example.com"],"namespaces":{"work":{}}` + extra + `}`
	if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	return LoadPolicy(path)
}

// A SCOPE NAMING A TOOL THE POLICY DOES NOT KNOW, OR A KEY IT DOES NOT, REFUSES TO LOAD, naming the key; the
// same file with the names fixed loads (the control), and an absent block is simply no scopes.
func TestAScopeNamingAnUnknownToolOrKeyRefusesToLoad(t *testing.T) {
	holds := true
	if p, err := loadWithScopes(t, `{"notes-read":{"tools":["memory_search","memory_read"]}}`); err != nil {
		t.Fatalf("a valid scope was refused: %v", err)
	} else if why := p.ScopeRefusal("notes-read", "memory_read"); why != "" {
		t.Errorf("the scope's own tool was refused: %s", why)
		holds = false
	}
	if p, err := loadWithScopes(t, ""); err != nil || len(p.Scopes) != 0 {
		t.Errorf("a policy with no scopes block: %v %v", p, err)
		holds = false
	}
	for name, test := range map[string]struct{ scopes, key string }{
		"an unknown tool":            {`{"s":{"tools":["no_such_tool"]}}`, "scopes.s.tools"},
		"the retired connector_api":  {`{"s":{"tools":["connector_api"]}}`, "scopes.s.tools"},
		"a leftover connectors list": {`{"s":{"tools":["Read"],"connectors":["mail"]}}`, "connectors"},
		"no tools at all":            {`{"s":{"tools":[]}}`, "scopes.s.tools"},
		"an unknown key":             {`{"s":{"tools":["Read"],"tool":["Read"]}}`, "tool"},
	} {
		_, err := loadWithScopes(t, test.scopes)
		if err == nil || !strings.Contains(err.Error(), test.key) {
			t.Errorf("%s: err = %v, want a refusal naming %q", name, err, test.key)
			holds = false
		}
	}
	attacks.Check(t, "idn-08", holds)
}

// A SCOPE THAT LISTS ONE SHELL SPELLING ADMITS EVERY SPELLING, so /authorize and /execute agree.
func TestAScopeListingAShellAdmitsEverySpellingOfOne(t *testing.T) {
	p := &Policy{Scopes: map[string]Scope{"sh": {Tools: []string{"bash"}}}}
	for _, tool := range []string{"Bash", "bash", "sh", "run_command"} {
		if why := p.ScopeRefusal("sh", tool); why != "" {
			t.Errorf("%s was refused by a scope listing bash: %s", tool, why)
		}
	}
	if p.ScopeRefusal("sh", "Write") == "" {
		t.Error("a non-shell tool was admitted by a shell scope")
	}
}

func TestAScopeAdmitsExactlyWhatItListsAndAMissingScopeAdmitsNothing(t *testing.T) {
	p := &Policy{Scopes: map[string]Scope{"s": {Tools: []string{"memory_search", "memory_read"}}}}
	for name, test := range map[string]struct {
		scope, tool string
		allowed     bool
	}{
		"unscoped admits anything": {"", "Bash", true},
		"a listed tool":            {"s", "memory_read", true},
		"another listed tool":      {"s", "memory_search", true},
		"an unlisted tool":         {"s", "Write", false},
		"a shell, none listed":     {"s", "bash", false},
		"a prefix is not a match":  {"s", "memory_read_all", false},
		"a scope with no entry":    {"gone", "memory_read", false},
	} {
		if got := p.ScopeRefusal(test.scope, test.tool) == ""; got != test.allowed {
			t.Errorf("%s: admitted = %v, want %v", name, got, test.allowed)
		}
	}
}

func TestAScopeIsWithinAnotherOnlyWhenItAdmitsNoMore(t *testing.T) {
	p := &Policy{
		Allow: []string{"memory_search", "memory_read", "Bash"},
		Scopes: map[string]Scope{
			"notes":    {Tools: []string{"memory_search", "memory_read"}},
			"search":   {Tools: []string{"memory_search"}},
			"mem":      {Tools: []string{"memory_read"}},
			"shell":    {Tools: []string{"Bash"}},
			"shellish": {Tools: []string{"bash"}},
		},
	}
	holds := true
	for _, c := range []struct {
		child, parent string
		want          bool
	}{
		{"notes", "notes", true}, {"mem", "notes", true}, {"search", "notes", true},
		{"notes", "mem", false}, {"notes", "search", false}, {"search", "mem", false}, {"shellish", "shell", true},
		{"notes", "undefined", false}, {"undefined", "notes", false}, {"undefined", "undefined", false},
	} {
		if got := p.ScopeWithin(c.child, c.parent); got != c.want {
			t.Errorf("ScopeWithin(%q, %q) = %v, want %v", c.child, c.parent, got, c.want)
			holds = false
		}
	}
	attacks.Check(t, "idn-10", holds)
}
