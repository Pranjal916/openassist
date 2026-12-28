package policy

import "testing"

// THE INSTALL JOB MAY READ ONE PACKAGE'S LATEST VERSION, for a pasted line that names none: `npm_get` the `latest` record of one npm
// package, `pypi_get` one project's JSON, each a GET by job:plugin-install under room-start to the host `tool_hosts` declares. Each refusal
// has its control, the allowed call itself.
func TestTheShippedPolicyGrantsThePackageLatestReadsToThePluginInstallJobAlone(t *testing.T) {
	p, err := LoadPolicy(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	ask := func(tool, principal, url string) Decision {
		return p.Authorize(ToolCall{TraceID: "t", SpanID: "s", Ns: "memory", Tool: tool, DeclaredTools: []string{tool},
			Principal: principal, Scope: "room-start", ToolInput: map[string]any{"url": url, "method": "GET"}})
	}
	const npm, pypi = "https://registry.npmjs.org", "https://pypi.org"
	for _, c := range []struct{ tool, url string }{
		{"npm_get", npm + "/@modelcontextprotocol%2Fserver-filesystem/latest"},
		{"npm_get", npm + "/mcp-server-kubernetes/latest"},
		{"pypi_get", pypi + "/pypi/mcp-server-fetch/json"},
	} {
		if d := ask(c.tool, "job:plugin-install", c.url); d.Decision != DecisionAllow || d.Mutating {
			t.Fatalf("control: %s %s was refused: %s %s", c.tool, c.url, d.Rule, d.Reason)
		}
	}
	for label, c := range map[string]struct{ tool, principal, url string }{
		"the agent":            {"npm_get", "svc:agent", npm + "/x/latest"},
		"another job":          {"pypi_get", "job:verify-chain", pypi + "/pypi/x/json"},
		"a tarball":            {"npm_get", "job:plugin-install", npm + "/x/-/x-1.0.0.tgz"},
		"a version":            {"npm_get", "job:plugin-install", npm + "/x/1.0.0"},
		"an unescaped scope":   {"npm_get", "job:plugin-install", npm + "/@a/b/latest"},
		"a query":              {"npm_get", "job:plugin-install", npm + "/x/latest?write=1"},
		"npm's host for pypi":  {"pypi_get", "job:plugin-install", npm + "/pypi/x/json"},
		"pypi's other pages":   {"pypi_get", "job:plugin-install", pypi + "/simple/x/"},
		"a path above it":      {"pypi_get", "job:plugin-install", pypi + "/pypi/x/json/x"},
		"a dot-segment escape": {"pypi_get", "job:plugin-install", pypi + "/pypi/..%2F../json"},
	} {
		if d := ask(c.tool, c.principal, c.url); d.Decision != DecisionDeny {
			t.Errorf("%s: %s/%s, want deny", label, d.Decision, d.Rule)
		}
	}
	if contains(p.Allow, "npm_get") || contains(p.Allow, "pypi_get") {
		t.Error("a package read is on the global allow list, which would grant it to every caller")
	}
}
