package server

import (
	"net/http"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/outbound/outboundtest"
	"openassist/gateway/internal/policy"
)

// THE INSTALL JOB'S READ OF THE PLUGIN REGISTRY IS PERFORMED BY THE EDGE AND ANSWERED WITH ITS BODY, under the shipped rows. The
// registry's record of one server is fetched at the exact url asked (its escaped slash kept, since the registry reads the name as one
// path segment), a redirect to any other place or shape is refused by the same rows, and the same call under the standing bearer, or
// under another job's capability, is refused before the edge is asked. The control is the allowed call itself.
func TestThePluginInstallJobReadsTheRegistryThroughTheEdgeAndNowhereElse(t *testing.T) {
	srv, _, _ := standingServer(t)
	shipped, err := policy.LoadPolicy("../../../config/policy.json")
	if err != nil {
		t.Fatal(err)
	}
	pol := srv.currentPolicy()
	pol.ToolHosts, pol.Scopes, pol.Jobs = shipped.ToolHosts, shipped.Scopes, shipped.Jobs
	const record = `{"server":{"name":"io.example/fleet-memory"}}`
	const url = "https://registry.modelcontextprotocol.io/v0.1/servers/io.example%2Ffleet-memory/versions/latest"
	edge := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200, ContentType: "application/json", FinalURL: url, Body: record}}
	srv.out = edge

	mint := func(trace, job string) string {
		t.Helper()
		code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: trace, Job: job})
		tok, _ := got["capability"].(string)
		if code != http.StatusOK || tok == "" {
			t.Fatalf("/turns/begin for %s answered %d %v", job, code, got)
		}
		return tok
	}
	call := func(trace, span, target string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "registry_get", DeclaredTools: []string{"registry_get"},
			ToolInput: map[string]any{"url": target, "method": "GET"}}
	}

	code, got := doJSON(t, srv, http.MethodPost, "/execute", mint("pi-1", "plugin-install"), call("pi-1", "s-1", url))
	if code != http.StatusOK || got["ran"] != true || got["body"] != record || got["status"] != float64(200) {
		t.Fatalf("the install's read of the registry: %d %v", code, got)
	}
	if len(edge.Requests) != 1 {
		t.Fatalf("the edge was asked %d times, want once", len(edge.Requests))
	}
	if asked := edge.Requests[0].(outbound.FetchRequest); asked.URL != url || asked.Method != http.MethodGet {
		t.Errorf("the edge was asked for %s %s, want GET %s", asked.Method, asked.URL, url)
	}

	reg := "https://registry.modelcontextprotocol.io/v0.1/servers/"
	for _, c := range []struct{ label, bearer, trace, target string }{
		{"the standing bearer", "the-bearer", "sb-1", url},
		{"another job", mint("pm-1", "verify-chain"), "pm-1", url},
		{"the install, another host", mint("pi-2", "plugin-install"), "pi-2", "https://registry.npmjs.org/v0.1/servers/io.example%2Ffleet-memory/versions/latest"},
		{"the install, a search", mint("pi-3", "plugin-install"), "pi-3", reg + "?search=memory"},
	} {
		if code, got := doJSON(t, srv, http.MethodPost, "/execute", c.bearer, call(c.trace, "s-2", c.target)); got["ran"] == true || got["decision"] == "allow" {
			t.Errorf("%s: the read ran: %d %v", c.label, code, got)
		}
	}
	if len(edge.Requests) != 1 {
		t.Errorf("a refused read reached the edge: %d requests", len(edge.Requests))
	}

	// A redirect is decided again under the same job's rows: the registry's own path shape passes, any other place or shape does not.
	held := call("pi-1", "s-3", url)
	held.Principal, held.Scope = "job:plugin-install", "room-start"
	if err := srv.mayReach(held, pol, "https://registry.modelcontextprotocol.io/v0.1/servers/io.example%2Ffleet-memory-2/versions/latest"); err != nil {
		t.Errorf("a redirect to the registry's own shape was refused: %v", err)
	}
	for label, to := range map[string]string{
		"another host":  "https://registry.npmjs.org/v0.1/servers/io.example%2Ffleet-memory/versions/latest",
		"another shape": "https://registry.modelcontextprotocol.io/v0.1/servers",
		"http":          "http://registry.modelcontextprotocol.io/v0.1/servers/io.example%2Ffleet-memory/versions/latest",
	} {
		if err := srv.mayReach(held, pol, to); err == nil {
			t.Errorf("a redirect to %s was followed", label)
		}
	}
}

// THE INSTALL JOB'S READ OF A PACKAGE'S LATEST VERSION IS PERFORMED BY THE EDGE, which is what the npm_get and pypi_get effect rows are
// for: each derives exactly one exact net GET, so /execute picks the fetch arm and the edge is asked for the url itself. Without the rows
// the tool is Unknown, the arm is none, and the read the policy allows never happens; the policy's own test cannot see that.
func TestThePluginInstallJobReadsAPackagesLatestVersionThroughTheEdge(t *testing.T) {
	srv, _, _ := standingServer(t)
	shipped, err := policy.LoadPolicy("../../../config/policy.json")
	if err != nil {
		t.Fatal(err)
	}
	pol := srv.currentPolicy()
	pol.ToolHosts, pol.Scopes, pol.Jobs = shipped.ToolHosts, shipped.Scopes, shipped.Jobs
	for i, c := range []struct{ tool, url string }{
		{"npm_get", "https://registry.npmjs.org/@modelcontextprotocol%2Fserver-filesystem/latest"},
		{"pypi_get", "https://pypi.org/pypi/mcp-server-fetch/json"},
	} {
		call := policy.ToolCall{TraceID: c.tool, SpanID: "s-1", Ns: "work", Tool: c.tool, DeclaredTools: []string{c.tool},
			ToolInput: map[string]any{"url": c.url, "method": "GET"}}
		fx := pol.EffectsOf(call)
		if len(fx) != 1 || fx[0].Kind != v1.KindNet || fx[0].Certainty != v1.Exact {
			t.Fatalf("%s derives %+v, want exactly one exact net effect", c.tool, fx)
		}
		if got, why := srv.armFor(c.tool, fx); got != armFetch {
			t.Fatalf("%s reached arm %d, want the fetch arm: %s", c.tool, got, why)
		}
		const body = `{"version":"1.0.0"}`
		edge := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200, ContentType: "application/json", FinalURL: c.url, Body: body}}
		srv.out = edge
		code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: c.tool, Job: "plugin-install"})
		tok, _ := got["capability"].(string)
		if code != http.StatusOK || tok == "" {
			t.Fatalf("/turns/begin answered %d %v", code, got)
		}
		if code, got := doJSON(t, srv, http.MethodPost, "/execute", tok, call); code != http.StatusOK || got["ran"] != true || got["body"] != body {
			t.Fatalf("case %d: the install's %s read: %d %v", i, c.tool, code, got)
		}
		if len(edge.Requests) != 1 || edge.Requests[0].(outbound.FetchRequest).URL != c.url {
			t.Errorf("%s: the edge was asked %v, want one GET of %s", c.tool, edge.Requests, c.url)
		}
	}
}
