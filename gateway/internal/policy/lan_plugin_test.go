package policy

import (
	"slices"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// A PLUGIN WHOSE ONLY REACH IS A HOST OF THE OWNER'S OWN NETWORK IS HELD AS ONE THAT REACHES A HOST (docs/specs/plugins.md, "The LAN exception"). It has no `egress`, so
// reading `egress` alone made it a plugin that reaches nothing: a write at Allow answered to `write` and not to `send`, so "Send: Deny" ("any tool call that carries content off
// this machine") did not stop a note going to a device on the network; the read check at a host-reaching room's door never ran; the session's exfil leg was not raised.
// The entry's host is counted toward all three, and stays out of egress_allowlist, which is the public internet's: the plugin loads, a call to its own host is no
// "not allowlisted" and a host nobody pinned still is.

func stringArg(names ...string) map[string]any {
	out := map[string]any{}
	for _, name := range names {
		out[name] = map[string]any{"type": "string"}
	}
	return out
}

// reaching is the same two tools under a name and a reach: a write at Allow, which carries a note, and a read, which takes a query and a url.
func reaching(name string, hosts, lan []string) *plugintest.Plugin {
	return &plugintest.Plugin{Name: name, Hosts: hosts, Lan: lan,
		Tools: []plugintest.Tool{
			{Name: "put_note", Direction: "write", Properties: stringArg("note")},
			{Name: "get_note", ReadOnly: true, Properties: stringArg("query", "url")}},
		Postures: map[string]string{"put_note": "allow"}}
}

func lanRig(t *testing.T) *Policy {
	t.Helper()
	p, _ := shippedWithPlugins(t, reaching("hostedctl", []string{"gmail.googleapis.com"}, nil), reaching("lanctl", nil, []string{"node1.home.arpa"}),
		reaching("nonectl", nil, nil))
	p.ReadCheck = &ReadCheck{Words: ReadWordsDefault, Mode: PrivateDecide}
	return p
}

func TestALanOnlyPluginsWriteAnswersToSendLikeAHostedOne(t *testing.T) {
	p := lanRig(t)
	put := func(plugin, trace string) Decision {
		return p.Authorize(pluginCall(trace, "w", "mcp__"+plugin+"__put_note", map[string]any{"note": "buy milk"}))
	}
	if got := put("nonectl", "ln-0"); got.Decision != DecisionAllow {
		t.Fatalf("control: a plugin that reaches nothing, at Allow with send open, answered %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}
	for _, plugin := range []string{"hostedctl", "lanctl"} {
		if got := put(plugin, "ln-1"); got.Decision != DecisionAllow {
			t.Errorf("%s at Allow with send open answered %s/%s (%s), want allow: the public allowlist is not asked of its host", plugin, got.Decision, got.Rule, got.Reason)
		}
	}

	denying := *p
	denying.Ask = map[string]string{AskSend: PostureDeny}
	p = &denying
	hosted := put("hostedctl", "ln-2")
	if hosted.Decision != DecisionDeny || hosted.Rule != RuleAskFirst {
		t.Fatalf("control: the hosted plugin's write under Send: Deny answered %s/%s (%s), want deny/ask-first", hosted.Decision, hosted.Rule, hosted.Reason)
	}
	lan := put("lanctl", "ln-3")
	if lan.Decision != hosted.Decision || lan.Rule != hosted.Rule {
		t.Errorf("the lan-only plugin's write under Send: Deny answered %s/%s (%s), want what the hosted one gets: %s/%s", lan.Decision, lan.Rule, lan.Reason, hosted.Decision, hosted.Rule)
	}
	if got := put("nonectl", "ln-4"); got.Decision != DecisionAllow {
		t.Errorf("the plugin that reaches nothing answered %s/%s under Send: Deny, want allow (it carries nothing out)", got.Decision, got.Rule)
	}
}

func TestALanOnlyPluginsReadIsCheckedForANoteLikeAHostedOnes(t *testing.T) {
	p := lanRig(t)
	noteRead(t, "lr-1", "lr-chat", "look through my house notes")
	for _, plugin := range []string{"hostedctl", "lanctl"} {
		got := p.Authorize(pluginCall("lr-1", "s-"+plugin, "mcp__"+plugin+"__get_note", map[string]any{"query": warrantyLine}))
		wantRead(t, "a note line in "+plugin+"'s read", got, "8 words in a row")
	}
	notRead(t, "a plugin that reaches nothing", p.Authorize(pluginCall("lr-1", "s-none", "mcp__nonectl__get_note", map[string]any{"query": warrantyLine})))
}

func TestALanOnlyPluginRaisesTheSessionsExfilLegAndTheViewSaysSo(t *testing.T) {
	p := lanRig(t)
	for plugin, want := range map[string]bool{"hostedctl": true, "lanctl": true, "nonectl": false} {
		if got := lookup(t, p, "mcp__"+plugin+"__get_note").exfil; got != want {
			t.Errorf("%s: exfil is %t, want %t", plugin, got, want)
		}
	}
	beginTurn("lx-1", "lx-chat", "read what is on the host")
	answered(t, p, pluginCall("lx-1", "a", "mcp__lanctl__get_note", map[string]any{"query": "tasks"}))
	taintMu.Lock()
	flags := sessionPosture[SessionKey("lx-chat")]
	taintMu.Unlock()
	if !slices.Equal(flags.exfil, []string{"lanctl"}) {
		t.Errorf("after the lan-only plugin answered the session holds exfil %q, want its leg", flags.exfil)
	}
}

func TestTheLanHostIsNotAskedOfTheAllowlistAndNothingElseIsLetThrough(t *testing.T) {
	p := lanRig(t)
	if view := lookup(t, p, "mcp__lanctl__put_note"); view.why != "" || view.posture != postureAllow {
		t.Errorf("the lan-only plugin is %q at %q: a host that egress_allowlist does not list is not why it should be off", view.why, view.posture)
	}
	if got := p.Authorize(pluginCall("lh-1", "read", "mcp__lanctl__get_note", map[string]any{"url": "https://node1.home.arpa:8006/api2/json/nodes"})); got.Decision != DecisionAllow {
		t.Errorf("a read of the plugin's own pinned host answered %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	// A destination in an argument the schema does not list is still the public allowlist's to judge, the plugin's own host included: only the declared reach is exempt.
	for _, url := range []string{"https://evil.example.org/x", "https://node1.home.arpa/x"} {
		got := p.Authorize(pluginCall("lh-1", "extra-"+url, "mcp__lanctl__get_note", map[string]any{"query": "x", "opts": map[string]any{"target": url}}))
		if got.Decision == DecisionAllow {
			t.Errorf("%s in an argument the schema never listed answered allow (%s)", url, got.Reason)
		}
	}
}

func TestACardNamesEveryHostOfTheOwnersNetworkAPluginIsPinnedTo(t *testing.T) {
	asking := func(name string, lan ...string) *plugintest.Plugin {
		plugin := reaching(name, nil, lan)
		plugin.Postures = map[string]string{"put_note": "ask"}
		return plugin
	}
	hosted := reaching("hosted", []string{"gmail.googleapis.com"}, nil)
	hosted.Postures = map[string]string{"put_note": "ask"}
	both := reaching("both", []string{"gmail.googleapis.com"}, []string{"ha.local", "node1.home.arpa"})
	both.Postures = map[string]string{"put_note": "ask"}
	p, _ := shippedWithPlugins(t, asking("one", "node1.home.arpa"), asking("two", "ha.local", "node1.home.arpa"), hosted, both)
	// A plugin with a public host and some of the owner's: the call is declared against the public host, which is what its card names.
	for plugin, want := range map[string]string{"one": "node1.home.arpa", "two": "ha.local, node1.home.arpa", "hosted": "gmail.googleapis.com", "both": "gmail.googleapis.com"} {
		got := p.Authorize(pluginCall("cd-"+plugin, "w", "mcp__"+plugin+"__put_note", map[string]any{"note": "buy milk"}))
		if got.Decision != DecisionNeedApproval || got.Host != want {
			t.Errorf("%s: the card is %s and names %q, want a card naming %q", plugin, got.Decision, got.Host, want)
		}
	}
}
