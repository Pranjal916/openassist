package server

import (
	"testing"

	"openassist/gateway/internal/plugintest"
	"openassist/gateway/internal/policy"
)

// A PLUGIN'S READ IS ALLOWED AND THE GATEWAY STILL DOES NOT PERFORM IT.
//
// A tool the server labels read-only stops sending, which is what lets the direction rule pass
// it. The fetch arm performs a net effect that sends nothing by GET, so a read that derived a GET
// would have this door fetch the plugin's bare host and answer with the page as though it were
// the tool's result. The declared effect is the plugin's own call, so it stays a POST and the
// answer for an allowed read is `not_performed_here`, the same as before the direction existed.
func TestAPluginsDeclaredReadIsAllowedAndNotFetchedByTheGateway(t *testing.T) {
	data, scratch := runScratch(t)
	pol := &policy.Policy{Version: 1, EgressAllowlist: []string{"api.acme.example"}, PauseIrreversible: true,
		Namespaces: map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}}
	policyDir := t.TempDir()
	str := map[string]any{"type": "string"}
	(&plugintest.Plugin{Name: "acme", Hosts: []string{"api.acme.example"}, Tools: []plugintest.Tool{
		{Name: "list", ReadOnly: true, Properties: map[string]any{"q": str}},
		{Name: "post", Properties: map[string]any{"to": str, "body": str}}}}).Install(t, policyDir)
	if err := pol.LoadPlugins(plugintest.Dir(policyDir)); err != nil {
		t.Fatalf("loading the plugin store: %v", err)
	}
	srv, _ := executeServer(t, data, pol, true)

	read := policy.ToolCall{Ns: "work", Tool: "mcp__acme__list", SpanID: "s-read",
		ToolInput: map[string]any{"q": "anything"}}
	if got, why := srv.armFor(read.Tool, pol.EffectsOf(read)); got != armNone {
		t.Errorf("a plugin's declared read reached arm %d, so this gateway would fetch %s itself: %s",
			got, "https://api.acme.example", why)
	}
	_, got := post(t, srv, "/execute", read)
	if got.Decision != "allow" || got.Ran || got.NotRun == "" {
		t.Errorf("the declared read answers decision=%q ran=%v not_run=%q, want an allow that ran nothing",
			got.Decision, got.Ran, got.NotRun)
	}

	send := policy.ToolCall{Ns: "work", Tool: "mcp__acme__post", SpanID: "s-send",
		ToolInput: map[string]any{"to": "x@example.com", "body": "hi"}}
	if _, got := post(t, srv, "/execute", send); got.Decision != "need_approval" || got.Ran {
		t.Errorf("the declared send answers decision=%q ran=%v, want a card that ran nothing",
			got.Decision, got.Ran)
	}
}
