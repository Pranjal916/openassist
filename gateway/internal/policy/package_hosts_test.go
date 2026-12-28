package policy

import (
	"slices"
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// A PACKAGE'S HOST IS ADMITTED FOR ITS OWN ROOM BY THE OWNER'S TAP ON THE INSTALL CARD, FROM ITS SEALED SPEC (docs/specs/plugins.md,
// "The sealed room"). `egress_allowlist` is the agent's `web_fetch` reach and a package's host never enters it; the sentinel reads the room's own
// hosts out of the spec the tap sealed and admits them for that plugin's calls alone. A plugin of the checked list or the registry still needs its hosts on the
// allowlist (the Go build holds the shipped lists to it), so only an origin of `package:` takes this path.

const aPackagesOrigin = "package:https://downloads.example.org/pkg-1.0.tgz#sha256=" + "ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12cd34ef56ab12"

func packaged(name, origin string, hosts ...string) *plugintest.Plugin {
	plugin := reaching(name, hosts, nil)
	plugin.Origin = origin
	return plugin
}

func packageRig(t *testing.T) *Policy {
	t.Helper()
	p, _ := shippedWithPlugins(t,
		packaged("pkgctl", aPackagesOrigin, "api.pkg.example"),
		packaged("sameorigin", aPackagesOrigin, "api.pkg.example"),
		reaching("hostedctl", []string{"gmail.googleapis.com"}, nil),
		packaged("pkgprivate", aPackagesOrigin, "printer.local"))
	return p
}

func TestAPackagesHostNeedsNothingOnTheAllowlistToLoadAndItsCallsToItPass(t *testing.T) {
	p := packageRig(t)
	if slices.Contains(p.EgressAllowlist, "api.pkg.example") {
		t.Fatal("the premise is a host that is not on the allowlist")
	}
	health := map[string]bool{}
	for _, h := range p.PluginHealth() {
		health[h.Name] = h.On
		if h.Name == "pkgctl" && (!h.On || h.Code != "") {
			t.Errorf("the package whose host the tap admitted reads %+v, want on", h)
		}
	}
	if !health["pkgctl"] {
		t.Fatalf("the package is off: %v", health)
	}
	if view := lookup(t, p, "mcp__pkgctl__get_note"); view.why != "" || !view.exfil {
		t.Errorf("the package's tool reads %q, exfil %t: a host it was admitted is still a host it can carry content to", view.why, view.exfil)
	}
	got := p.Authorize(pluginCall("ph-1", "r", "mcp__pkgctl__get_note", map[string]any{"url": "https://api.pkg.example/v1/notes"}))
	if got.Decision != DecisionAllow {
		t.Errorf("a read of the package's own admitted host answered %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	// A destination in an argument the schema never listed is the allowlist's to judge, and the package's own host is a host it admits: the call still
	// asks (the effect is not understood), and is not refused as an unlisted host.
	nested := p.Authorize(pluginCall("ph-3", "n", "mcp__pkgctl__get_note", map[string]any{"query": "x", "opts": map[string]any{"target": "https://api.pkg.example/v1"}}))
	if nested.Rule == RuleEgressNotAllowlisted || nested.Decision == DecisionDeny {
		t.Errorf("its own host in an argument the schema never listed answered %s/%s (%s), want it asked and not refused as an unlisted host", nested.Decision, nested.Rule, nested.Reason)
	}
	put := p.Authorize(pluginCall("ph-2", "w", "mcp__pkgctl__put_note", map[string]any{"note": "buy milk"}))
	if put.Decision != DecisionAllow {
		t.Errorf("its write at Allow answered %s/%s (%s): the host is its own, as a listed host is a checked plugin's", put.Decision, put.Rule, put.Reason)
	}
}

func TestOnlyAPackagesSpecIsAdmittedItsHostsAndOnlyForItsOwnCalls(t *testing.T) {
	p := packageRig(t)
	// Another plugin that names the package's host in an argument it takes is refused: the host is the package's room's, nobody else's.
	other := p.Authorize(pluginCall("po-1", "r", "mcp__hostedctl__get_note", map[string]any{"query": "x", "opts": map[string]any{"target": "https://api.pkg.example/v1/notes"}}))
	if other.Decision != DecisionDeny || other.Rule != RuleEgressNotAllowlisted {
		t.Errorf("another plugin's call to the package's host answered %s/%s (%s), want deny/egress-not-allowlisted", other.Decision, other.Rule, other.Reason)
	}
	// And the package's own call to a host it was never admitted is the allowlist's to judge, as ever.
	for _, url := range []string{"https://evil.example.org/x", "https://api.pkg.example.evil.example/x", "https://pkg.example/x"} {
		got := p.Authorize(pluginCall("po-2", "r-"+url, "mcp__pkgctl__get_note", map[string]any{"query": "x", "opts": map[string]any{"target": url}}))
		if got.Decision == DecisionAllow {
			t.Errorf("the package's call to %s answered allow (%s)", url, got.Reason)
		}
	}
	// The same host on a plugin that is no package's is still off the list: a host `egress_allowlist` does not name keeps it off.
	q, _ := shippedWithPlugins(t, packaged("registryctl", "registry:ai.example/server", "api.pkg.example"), packaged("noorigin", "", "api.pkg.example"))
	for _, h := range q.PluginHealth() {
		if h.On || h.Code != "host_not_admitted" {
			t.Errorf("%s, whose origin is not a package, reads %+v, want off with host_not_admitted", h.Name, h)
		}
	}
}

func TestAPackagesAdmittedHostDoesNotWidenTheAgentsOwnReach(t *testing.T) {
	p := packageRig(t)
	p.Ask = map[string]string{AskRead: PostureAsk}
	dir := freshScope(t)
	got := p.Authorize(fetchCall(dir, "pw-1", "s-1", "https://api.pkg.example/v1/notes"))
	if got.Decision != DecisionNeedApproval {
		t.Errorf("the agent's own fetch of the package's host answered %s/%s (%s): it is still a host this machine does not fetch from without asking", got.Decision, got.Rule, got.Reason)
	}
	for _, host := range p.EgressAllowlist {
		if strings.Contains(host, "pkg.example") {
			t.Errorf("the allowlist names %s", host)
		}
	}
}

func TestAPackageNeverAdmitsAHostNoRoomCanBeGiven(t *testing.T) {
	p := packageRig(t)
	for _, h := range p.PluginHealth() {
		if h.Name == "pkgprivate" && (h.On || h.Code != "host_not_admitted") {
			t.Errorf("a package that names printer.local reads %+v, want off with host_not_admitted: only a public name is admitted", h)
		}
	}
}
