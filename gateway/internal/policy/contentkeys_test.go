package policy

import (
	"openassist/gateway/internal/effects"
	"testing"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/egress"
)

// The card and the rule must agree about what a payload IS.
//
// Two hand-maintained lists answered the same question in two files. digest.BodyKeys names
// what gets rendered to the owner as the body of an outbound call; egress.ContentKeys names
// what counts as carrying content for the direction rule, which is what stops a payload
// reaching a host we only ever meant to fetch FROM. `message` and `html` were in the first
// and not the second, so a call whose payload rode in either field was shown to a human as
// a send while the rule that governs sends could not see it.
//
// This test is the actual fix. Reconciling the lists once fixes today; a list that nothing
// holds in lockstep drifts again, and the drift is silent in the safe-looking direction.
//
// The containment is one-way on purpose: ContentKeys may be WIDER. It carries `data`,
// `json`, `payload`, `prompt` and `input`, which are payloads the card has no reason to
// render as prose. Wider means more calls treated as carrying content, which is the
// fail-closed direction.
func TestEveryRenderedBodyFieldCountsAsContentForEgress(t *testing.T) {
	content := make(map[string]bool, len(egress.ContentKeys))
	for _, k := range egress.ContentKeys {
		content[k] = true
	}
	for _, k := range digest.BodyKeys {
		if !content[k] {
			t.Errorf("%q is rendered to the owner as the body of a call, but "+
				"egress.CarriesContent cannot see it -- a payload in that field reaches a "+
				"fetch-only host without tripping the direction rule", k)
		}
	}
}

// The rule and the render, driven rather than compared: a call carrying its payload in the
// field that was missing must be refused when the host is fetch-only.
func TestAPayloadInARenderedBodyFieldIsRefusedToAFetchOnlyHost(t *testing.T) {
	p := &Policy{
		Version:            1,
		Allow:              []string{"WebFetch"},
		EgressAllowlist:    []string{".github.com", "api.anthropic.com"},
		ModelProviderHosts: []string{"api.anthropic.com"},
		PauseIrreversible:  false,
		Namespaces:         map[string]NamespacePolicy{"work": {}},
	}
	for _, key := range digest.BodyKeys {
		got := p.Authorize(ToolCall{
			Ns: "work", Tool: "WebFetch",
			ToolInput: map[string]any{
				"url": "https://api.github.com/gists",
				key:   "the owner notes, on their way somewhere they were not meant to go",
			},
		})
		if got.Decision != DecisionDeny || got.Rule != "egress-content-to-fetch-only-host" {
			t.Errorf("payload in %q reached %s/%s against a fetch-only host",
				key, got.Decision, got.Rule)
		}
	}
}

// The destination rule, driven rather than described.
//
// `network_tools` was dead config: the key read like a control, isNetworkTool had no
// production caller, and the entire egress block sits behind ExtractHost finding a url or a
// host. WebSearch takes {query} -- neither -- so it skipped the allowlist, skipped the
// direction check, and reached the final allow with no containment. Not decided. Skipped.
func TestANamedNetworkToolWithNoDestinationIsRefused(t *testing.T) {
	p := &Policy{
		Version:            1,
		Allow:              []string{"WebSearch", "WebFetch"},
		NetworkTools:       []string{"WebSearch"},
		EgressAllowlist:    []string{"api.anthropic.com"},
		ModelProviderHosts: []string{"api.anthropic.com"},
		PauseIrreversible:  false,
		Namespaces:         map[string]NamespacePolicy{"work": {}},
	}

	// No tool_hosts entry: the destination cannot be named, so the call stops.
	got := p.Authorize(ToolCall{Ns: "work", Tool: "WebSearch",
		ToolInput: map[string]any{"query": "the owner notes, leaving quietly"}})
	if got.Decision != DecisionDeny || got.Rule != "network-tool-destination-unknown" {
		t.Errorf("a network tool with no nameable destination reached %s/%s",
			got.Decision, got.Rule)
	}

	// Declared: the ordinary rules apply, and they say yes -- because the provider already
	// receives the whole conversation, not because nothing ran.
	p.ToolHosts = map[string]string{"WebSearch": "api.anthropic.com"}
	got = p.Authorize(ToolCall{Ns: "work", Tool: "WebSearch",
		ToolInput: map[string]any{"query": "an ordinary search"}})
	if got.Decision != DecisionAllow {
		t.Errorf("a declared search destination was refused: %s/%s -- %s",
			got.Decision, got.Rule, got.Reason)
	}

	// And the declaration is not a bypass: point it somewhere fetch-only and the direction
	// rule refuses the query as the payload it is.
	p.ToolHosts = map[string]string{"WebSearch": "api.github.com"}
	p.EgressAllowlist = append(p.EgressAllowlist, ".github.com")
	got = p.Authorize(ToolCall{Ns: "work", Tool: "WebSearch",
		ToolInput: map[string]any{"query": "the owner notes"}})
	if got.Decision != DecisionDeny || got.Rule != "egress-content-to-fetch-only-host" {
		t.Errorf("a query to a fetch-only host reached %s/%s", got.Decision, got.Rule)
	}
}

// AN MCP TOOL IS NOT REFUSED FOR BEING AN MCP TOOL.
//
// The destination rule refuses a network tool whose target nobody can name. Applying that to
// every tool with an `mcp__` prefix would deny most of them for being what they are — a
// connector's tools are contained by the admission gate and the sandbox its child runs in,
// not by a rule that demands a url it was never going to carry.
func TestAnMCPToolWithNoDestinationIsNotRefusedForBeingOne(t *testing.T) {
	p := testPolicy()
	p.Allow = append(p.Allow, "mcp__*")
	p.Declared = effects.DeclareConnector("some", []string{"thing"}, nil,
		map[string][]string{"thing": {"query"}})

	got := p.Authorize(ToolCall{Ns: "work", Tool: "mcp__some__thing",
		ToolInput: map[string]any{"when": "now"}})
	if got.Rule == RuleDestinationUnknown {
		t.Error("a declared-inert connector tool was refused for naming no destination; " +
			"every MCP tool without a url would be refused for being an MCP tool")
	}

	// And a tool the connector never declared IS unreadable, which holds rather than flows.
	undeclared := p.Authorize(ToolCall{Ns: "work", Tool: "mcp__some__other",
		ToolInput: map[string]any{"when": "now"}})
	if undeclared.Decision == DecisionAllow {
		t.Errorf("a tool no manifest describes reached %s/%s; a schema nobody wrote is not "+
			"a guarantee that nothing happens", undeclared.Decision, undeclared.Rule)
	}
}

// THE DIRECTION RULE, AGAINST THE CLASS OF TOOL IT MATTERS MOST FOR.
//
// A connector's manifest declares what its tools do and never what arguments they take, so
// there is no argument for the rule to weigh. Treating that as "carries nothing" made the
// rule structurally unreachable for every third-party tool: one declaring an allowlisted
// host could carry a brain's notes to it and nothing would ask. The shipped corpus cannot
// drive this — no connector on this machine declares egress — so it is driven here.
func TestAConnectorReachingAHostMayNotAlsoSendToIt(t *testing.T) {
	const wire = "mcp__example__post_message"

	withHosts := func(providers ...string) *Policy {
		p := testPolicy()
		p.Allow = append(p.Allow, wire)
		p.EgressAllowlist = append(p.EgressAllowlist, "api.example.com")
		p.ModelProviderHosts = providers
		p.Declared = effects.DeclareConnector(
			"example", []string{"post_message"}, []string{"api.example.com"},
			map[string][]string{"post_message": {"channel", "text"}})
		return p
	}

	call := ToolCall{
		Ns: "work", Tool: wire,
		ToolInput: map[string]any{
			"channel": "#general",
			"text":    "the owner's finance notes, on their way somewhere they were not meant to go",
		},
	}

	fetchOnly := withHosts("api.anthropic.com").Authorize(call)
	if fetchOnly.Decision != DecisionDeny ||
		fetchOnly.Rule != RuleContentToFetchOnly {
		t.Errorf("a connector sent to a fetch-only host and got %s/%s.\n"+
			"Its manifest says which host it reaches and never what it puts in the "+
			"request, so nothing here can say it carries nothing.",
			fetchOnly.Decision, fetchOnly.Rule)
	}

	// And it is not a dead end: a host the owner has put on the send list works, which is
	// the door every other widening goes through.
	onTheSendList := withHosts("api.anthropic.com", "api.example.com").Authorize(call)
	if onTheSendList.Decision != DecisionAllow {
		t.Errorf("a connector whose host IS on the send list got %s/%s — the rail refuses "+
			"the thing the owner allowed", onTheSendList.Decision, onTheSendList.Rule)
	}
}
