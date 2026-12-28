package server

import (
	"net/http"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/outbound/outboundtest"
	"openassist/gateway/internal/policy"
)

// THE INSTALL JOB'S SEARCH OF THE REGISTRY IS PERFORMED BY THE EDGE AS THE GET IT IS, query and all, under the shipped rows: the query is the
// search's cargo and not a reason to call it a POST, which the edge would refuse. A search in another shape is refused before the edge is
// asked. The control is the allowed call itself.
func TestThePluginInstallJobSearchesTheRegistryThroughTheEdgeAsAGet(t *testing.T) {
	srv, _, _ := standingServer(t)
	shipped, err := policy.LoadPolicy("../../../config/policy.json")
	if err != nil {
		t.Fatal(err)
	}
	pol := srv.currentPolicy()
	pol.ToolHosts, pol.Scopes, pol.Jobs = shipped.ToolHosts, shipped.Scopes, shipped.Jobs
	const listing = `{"servers":[],"metadata":{"count":0}}`
	const url = "https://registry.modelcontextprotocol.io/v0.1/servers?search=slack&limit=100&version=latest"
	edge := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200, ContentType: "application/json", FinalURL: url, Body: listing}}
	srv.out = edge
	mint := func(trace string) string {
		t.Helper()
		code, got := beginJob(t, srv, v1.TurnBeginRequest{TraceID: trace, Job: "plugin-install"})
		tok, _ := got["capability"].(string)
		if code != http.StatusOK || tok == "" {
			t.Fatalf("/turns/begin answered %d %v", code, got)
		}
		return tok
	}
	call := func(trace, target string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: "s-1", Ns: "work", Tool: policy.RegistrySearchToolName,
			DeclaredTools: []string{policy.RegistrySearchToolName}, ToolInput: map[string]any{"url": target, "method": "GET"}}
	}

	code, got := doJSON(t, srv, http.MethodPost, "/execute", mint("rs-1"), call("rs-1", url))
	if code != http.StatusOK || got["ran"] != true || got["body"] != listing {
		t.Fatalf("the install's search of the registry: %d %v", code, got)
	}
	if len(edge.Requests) != 1 {
		t.Fatalf("the edge was asked %d times, want once", len(edge.Requests))
	}
	if asked := edge.Requests[0].(outbound.FetchRequest); asked.URL != url || asked.Method != http.MethodGet {
		t.Errorf("the edge was asked for %s %s, want GET %s", asked.Method, asked.URL, url)
	}

	other := "https://registry.modelcontextprotocol.io/v0.1/servers?search=slack&limit=100&version=latest&cursor=x"
	if _, got := doJSON(t, srv, http.MethodPost, "/execute", mint("rs-2"), call("rs-2", other)); got["ran"] == true || got["decision"] == "allow" {
		t.Errorf("a search in another shape ran: %v", got)
	}
	if len(edge.Requests) != 1 {
		t.Errorf("a refused search reached the edge: %d requests", len(edge.Requests))
	}
}
