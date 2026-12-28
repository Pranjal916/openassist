package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// THE INSTALL JOB MAY READ THE PLUGIN REGISTRY'S RECORD OF ONE SERVER, and nothing else on the network. `registry_get` is granted to
// job:plugin-install under its room-start scope alone, as a GET to the host `tool_hosts` declares, on the one path shape its row names:
// `/v0.1/servers/<registry name, its slash escaped>/versions/latest`. Each refusal has its control, the allowed call itself.
func TestTheShippedPolicyGrantsRegistryGetToThePluginInstallJobAlone(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	const host = "https://registry.modelcontextprotocol.io"
	const good = host + "/v0.1/servers/io.example%2Ffleet-memory/versions/latest"
	ask := func(principal, scope, url, method string) Decision {
		return p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: "registry_get", DeclaredTools: []string{"registry_get"},
			Principal: principal, Scope: scope, ToolInput: map[string]any{"url": url, "method": method}})
	}
	d := ask("job:plugin-install", "room-start", good, "GET")
	if d.Decision != DecisionAllow {
		t.Fatalf("control: job:plugin-install was refused: %s %s", d.Rule, d.Reason)
	}
	if d.Mutating {
		t.Error("a GET of a record is audited as a change")
	}
	for label, c := range map[string]struct{ principal, scope, url, method, rule string }{
		"svc:agent":                        {"svc:agent", "", good, "GET", RuleToolNotAllowed},
		"a terminal":                       {"", "", good, "GET", RuleToolNotAllowed},
		"job:verify-chain":                 {"job:verify-chain", "chain-verify", good, "GET", RuleToolNotAllowed},
		"the install under another scope":  {"job:plugin-install", "gmail-read", good, "GET", RuleToolNotAllowed},
		"another host":                     {"job:plugin-install", "room-start", "https://registry.npmjs.org/v0.1/servers/a.b%2Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a suffix host":                    {"job:plugin-install", "room-start", "https://registry.modelcontextprotocol.io.evil.example/v0.1/servers/a.b%2Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"http":                             {"job:plugin-install", "room-start", "http://registry.modelcontextprotocol.io/v0.1/servers/a.b%2Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a userinfo url":                   {"job:plugin-install", "room-start", "https://u:p" + "@" + "registry.modelcontextprotocol.io/v0.1/servers/a.b%2Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"another port":                     {"job:plugin-install", "room-start", host + ":8443/v0.1/servers/a.b%2Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a POST":                           {"job:plugin-install", "room-start", good, "POST", RuleEgressNotAllowlisted},
		"a query":                          {"job:plugin-install", "room-start", good + "?x=1", "GET", RuleEgressNotAllowlisted},
		"an empty query":                   {"job:plugin-install", "room-start", good + "?", "GET", RuleEgressNotAllowlisted},
		"a fragment":                       {"job:plugin-install", "room-start", good + "#x", "GET", RuleEgressNotAllowlisted},
		"the listing":                      {"job:plugin-install", "room-start", host + "/v0.1/servers", "GET", RuleEgressNotAllowlisted},
		"a search":                         {"job:plugin-install", "room-start", host + "/v0.1/servers?search=memory", "GET", RuleEgressNotAllowlisted},
		"a version that is not the latest": {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%2Fc/versions/1.0.0", "GET", RuleEgressNotAllowlisted},
		"every version":                    {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%2Fc/versions", "GET", RuleEgressNotAllowlisted},
		"an unescaped slash":               {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b/c/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a lowercase escape":               {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%2fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a doubled escape":                 {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%252Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a name that starts with a dot":    {"job:plugin-install", "room-start", host + "/v0.1/servers/..%2F../versions/latest", "GET", RuleEgressNotAllowlisted},
		"a path above it":                  {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%2Fc/versions/latest/x", "GET", RuleEgressNotAllowlisted},
		"another API version":              {"job:plugin-install", "room-start", host + "/v0/servers/a.b%2Fc/versions/latest", "GET", RuleEgressNotAllowlisted},
		"a newline in the name":            {"job:plugin-install", "room-start", host + "/v0.1/servers/a.b%2Fc%0A/versions/latest", "GET", RuleEgressNotAllowlisted},
	} {
		if d := ask(c.principal, c.scope, c.url, c.method); d.Decision != DecisionDeny || d.Rule != c.rule {
			t.Errorf("%s: %s/%s, want deny by %s", label, d.Decision, d.Rule, c.rule)
		}
	}
	d = p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: "registry_get", Principal: "job:plugin-install", Scope: "room-start",
		ToolInput: map[string]any{"url": good, "method": "GET"}})
	if d.Decision != DecisionDeny || d.Rule != RuleToolNotDeclared {
		t.Errorf("nothing declared: %s/%s, want deny by %s", d.Decision, d.Rule, RuleToolNotDeclared)
	}
	if contains(p.Allow, "registry_get") {
		t.Error("registry_get is on the global allow list, which would grant it to every caller")
	}
}

// A path pattern on a job row is held to what it is for: a GET, anchored, naming characters and never "any".
func TestAJobPathPatternIsValidatedAtLoad(t *testing.T) {
	holds := true
	raw := shippedPolicyText(t)
	const pattern = `"path": "^/v0\\.1/servers/[A-Za-z0-9][A-Za-z0-9.-]*%2F[A-Za-z0-9][A-Za-z0-9._-]*/versions/latest$"`
	if !strings.Contains(raw, pattern) {
		t.Fatalf("the shipped policy no longer carries the install job's path pattern")
	}
	for label, edit := range map[string]string{
		"a pattern that is not anchored at the start": `"path": "/v0\\.1/servers/x$"`,
		"a pattern that is not anchored at the end":   `"path": "^/v0\\.1/servers/x"`,
		"a wildcard":                      `"path": "^/v0\\.1/.*$"`,
		"a run of any character":          `"path": "^/v0\\.1/.+$"`,
		"an alternation":                  `"path": "^/v0\\.1/(a|b)$"`,
		"any but a slash":                 `"path": "^/v0\\.1/[^/]*$"`,
		"a run of non-space":              `"path": "^/v0\\.1/\\S+$"`,
		"a run of non-word":               `"path": "^/v0\\.1/\\W+$"`,
		"a run of non-digit":              `"path": "^/v0\\.1/\\D{1,40}$"`,
		"a dot, counted":                  `"path": "^/v0\\.1/.{0,200}$"`,
		"any, by a flag":                  `"path": "^/v0\\.1/(?s:.)*$"`,
		"space and not space":             `"path": "^/v0\\.1/[\\s\\S]*$"`,
		"every printable ASCII":           `"path": "^/v0\\.1/[!-~]*$"`,
		"every ASCII":                     `"path": "^/v0\\.1/[\\x00-\\x7f]*$"`,
		"everything past ASCII, negated":  `"path": "^/v0\\.1/[^\\x80-\\x{10FFFF}]*$"`,
		"a class that holds a slash":      `"path": "^/v0\\.1/[A-Za-z0-9/]+$"`,
		"a class that holds a query mark": `"path": "^/v0\\.1/[A-Za-z0-9?]+$"`,
		"a class that holds a fragment":   `"path": "^/v0\\.1/[A-Za-z0-9#]+$"`,
		"a class across the reserved":     `"path": "^/v0\\.1/[+-9]+$"`,
		"letters folded past ASCII":       `"path": "^/v0\\.1/(?i)[a-z]+$"`,
		"a pattern that does not compile": `"path": "^/v0\\.1/[$"`,
		"a pattern past the bound":        `"path": "^/` + strings.Repeat("a", 300) + `$"`,
	} {
		if _, err := loadFromText(t, strings.Replace(raw, pattern, edit, 1)); err == nil {
			t.Errorf("%s was accepted", label)
			holds = false
		}
	}
	for label, edit := range map[string]string{
		"letters, digits, dot, dash, underscore, tilde and percent": `"path": "^/v0\\.1/[A-Za-z0-9._~%-]+/versions/latest$"`,
		"the word classes": `"path": "^/v0\\.1/\\w+/\\d{1,3}$"`,
	} {
		if _, err := loadFromText(t, strings.Replace(raw, pattern, edit, 1)); err != nil {
			t.Errorf("control: %s was refused: %v", label, err)
			holds = false
		}
	}
	postRow := strings.Replace(raw, `"method": "GET",
        "path"`, `"method": "POST",
        "path"`, 1)
	if postRow == raw {
		t.Fatal("the shipped policy no longer writes the install job's row as a GET with a path")
	}
	if _, err := loadFromText(t, postRow); err == nil {
		t.Error("a path pattern on a POST was accepted")
		holds = false
	}
	if _, err := loadFromText(t, raw); err != nil {
		t.Fatalf("control: the shipped policy no longer loads: %v", err)
	}
	attacks.Check(t, "idn-09", holds)
}
