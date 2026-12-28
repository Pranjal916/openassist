package policy

import (
	"strings"
	"testing"
)

// THE INSTALL JOB MAY SEARCH THE PLUGIN REGISTRY BY NAME, in one shape and no other. `registry_search` is granted to job:plugin-install
// under its room-start scope alone, as a GET of `/v0.1/servers` whose whole query is `search=<one value>&limit=100&version=latest`: a value
// can hold escapes but never a literal & or =, so the owner's words can never become a second parameter. A query pattern is held to a path
// pattern's rules when the policy loads. Each refusal has its control, the allowed call itself.
func TestTheShippedPolicyLetsThePluginInstallJobSearchTheRegistryInOneShape(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	const host = "https://registry.modelcontextprotocol.io"
	const good = host + "/v0.1/servers?search=slack&limit=100&version=latest"
	ask := func(principal, scope, url, method string) Decision {
		return p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: RegistrySearchToolName, DeclaredTools: []string{RegistrySearchToolName},
			Principal: principal, Scope: scope, ToolInput: map[string]any{"url": url, "method": method}})
	}
	for _, url := range []string{good, host + "/v0.1/servers?search=io.github.acme%2Fweather%20mcp&limit=100&version=latest"} {
		if d := ask("job:plugin-install", "room-start", url, "GET"); d.Decision != DecisionAllow || d.Mutating {
			t.Fatalf("control: %s was refused or audited as a change: %s %s", url, d.Rule, d.Reason)
		}
	}
	for label, c := range map[string]struct{ principal, scope, url, method, rule string }{
		"svc:agent":                  {"svc:agent", "", good, "GET", RuleToolNotAllowed},
		"another job":                {"job:verify-chain", "chain-verify", good, "GET", RuleToolNotAllowed},
		"the install, another scope": {"job:plugin-install", "gmail-read", good, "GET", RuleToolNotAllowed},
		"a POST":                     {"job:plugin-install", "room-start", good, "POST", RuleEgressNotAllowlisted},
		"another host":               {"job:plugin-install", "room-start", "https://registry.npmjs.org/v0.1/servers?search=slack&limit=100&version=latest", "GET", RuleEgressNotAllowlisted},
		"no query":                   {"job:plugin-install", "room-start", host + "/v0.1/servers", "GET", RuleEgressNotAllowlisted},
		"a bare question mark":       {"job:plugin-install", "room-start", host + "/v0.1/servers?", "GET", RuleEgressNotAllowlisted},
		"a parameter of its own":     {"job:plugin-install", "room-start", good + "&cursor=x", "GET", RuleEgressNotAllowlisted},
		"an & in the value":          {"job:plugin-install", "room-start", host + "/v0.1/servers?search=a&b=c&limit=100&version=latest", "GET", RuleEgressNotAllowlisted},
		"another limit":              {"job:plugin-install", "room-start", host + "/v0.1/servers?search=slack&limit=1000&version=latest", "GET", RuleEgressNotAllowlisted},
		"no version":                 {"job:plugin-install", "room-start", host + "/v0.1/servers?search=slack&limit=100", "GET", RuleEgressNotAllowlisted},
		"one letter":                 {"job:plugin-install", "room-start", host + "/v0.1/servers?search=s&limit=100&version=latest", "GET", RuleEgressNotAllowlisted},
		"a plus for a space":         {"job:plugin-install", "room-start", host + "/v0.1/servers?search=a+b&limit=100&version=latest", "GET", RuleEgressNotAllowlisted},
		"a fragment":                 {"job:plugin-install", "room-start", good + "#x", "GET", RuleEgressNotAllowlisted},
		"a record's path":            {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%2Fc/versions/latest?search=slack&limit=100&version=latest", "GET", RuleEgressNotAllowlisted},
		"a path above it":            {"job:plugin-install", "room-start", host + "/v0.1/servers/x?search=slack&limit=100&version=latest", "GET", RuleEgressNotAllowlisted},
	} {
		if d := ask(c.principal, c.scope, c.url, c.method); d.Decision != DecisionDeny || d.Rule != c.rule {
			t.Errorf("%s: %s/%s, want deny by %s", label, d.Decision, d.Rule, c.rule)
		}
	}
	// The record's row is untouched: the search's query never rides `registry_get`.
	if d := p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: "registry_get", DeclaredTools: []string{"registry_get"},
		Principal: "job:plugin-install", Scope: "room-start", ToolInput: map[string]any{"url": good, "method": "GET"}}); d.Decision != DecisionDeny {
		t.Errorf("registry_get took the search's shape: %s/%s", d.Decision, d.Rule)
	}
	if contains(p.Allow, RegistrySearchToolName) {
		t.Error("registry_search is on the global allow list, which would grant it to every caller")
	}

	raw := shippedPolicyText(t)
	const query = `"query": "^search=[A-Za-z0-9._~%-]{2,192}&limit=100&version=latest$"`
	if !strings.Contains(raw, query) {
		t.Fatalf("the shipped policy no longer carries the search's query pattern")
	}
	for label, edit := range map[string]string{
		"a class that holds an &":       `"query": "^search=[A-Za-z0-9&]{2,192}&limit=100&version=latest$"`,
		"a class that holds an =":       `"query": "^search=[A-Za-z0-9=]{2,192}&limit=100&version=latest$"`,
		"any character":                 `"query": "^search=.{2,192}&limit=100&version=latest$"`,
		"a negated class":               `"query": "^search=[^&]{2,192}&limit=100&version=latest$"`,
		"an alternation":                `"query": "^search=(a|b)&limit=100&version=latest$"`,
		"not anchored at the start":     `"query": "search=[a-z]{2,192}&limit=100&version=latest$"`,
		"not anchored at the end":       `"query": "^search=[a-z]{2,192}&limit=100&version=latest"`,
		"a pattern that does not parse": `"query": "^search=[a-z$"`,
	} {
		if _, err := loadFromText(t, strings.Replace(raw, query, edit, 1)); err == nil {
			t.Errorf("%s was accepted", label)
		}
	}
	noPath := strings.Replace(raw, `"path": "^/v0\\.1/servers$",`, ``, 1)
	if noPath == raw {
		t.Fatal("the shipped policy no longer writes the search's row with its path")
	}
	if _, err := loadFromText(t, noPath); err == nil {
		t.Error("a query on a row that names no path was accepted")
	}
}
