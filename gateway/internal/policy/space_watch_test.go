package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// THE SPACE-WATCH JOB IS THE SECOND WALL ON A WATCH RULE (`docs/specs/spaces.md`). A space's watch rule reads a plugin on the console's clock;
// the console checks the plugin's files, and an Allow sets the sentinel's direction rule aside, so the sentinel holds its own wall. The read is minted as
// `job:space-watch`, whose scope admits a room start and a plugin's DECLARED READS and nothing else, so a tool the plugin does not declare as a read is
// refused here whatever the console believed. The scope is the policy's own and is held to the same bars as any other: a name the policy does not know
// loads no scope, and a scope never admits more than its parent's.

func shippedSpaceWatch(t *testing.T) *Policy {
	t.Helper()
	p, _ := shippedWithPlugins(t, plugintest.GmailMCP(), plugintest.Time())
	return p
}

func TestTheShippedSpaceWatchJobAdmitsARoomStartAndAPluginsDeclaredReadsOnly(t *testing.T) {
	p := shippedSpaceWatch(t)
	job, ok := p.Jobs["space-watch"]
	if !ok || !job.RootOnly || job.Scope != "space-watch" {
		t.Fatalf("the space-watch job is %+v (present %v), want a root-only job under the space-watch scope", job, ok)
	}
	holds := true
	admit := func(tool string, want bool) {
		t.Helper()
		if got := p.ScopeRefusal(job.Scope, tool) == ""; got != want {
			t.Errorf("space-watch admits %q = %v, want %v", tool, got, want)
			holds = false
		}
	}
	// What a watch read does: start the plugin's room, then call a tool the plugin declares as a read.
	admit(RoomStartTool, true)
	admit(pluginGmailRead, true)
	admit(pluginGmailFind, true)
	admit(pluginTimeNow, true)
	// What it never does: a plugin's write or send, a tool the plugin did not declare, a plugin the store does not hold, a name that only looks like a read.
	admit(pluginGmailDraft, false)
	admit("mcp__gmail-mcp__delete_everything", false)
	admit("mcp__ghost__read_message", false)
	admit("mcp__gmail-mcp__", false)
	admit("mcp__gmail-mcp__read_message ", false)
	admit("mcp__gmail-mcp__READ_MESSAGE", false)
	// Nor anything that is not a plugin's: a shell in every spelling, the web, the notes, and the whole global allow list.
	for _, tool := range append([]string{"bash", "Bash", "sh", "web_fetch", "web_search", "memory_read", "memory_write", "spawn", "registry_get"}, p.Allow...) {
		admit(tool, false)
	}
	for name, other := range p.Jobs {
		if name != "space-watch" && other.Scope == job.Scope {
			t.Errorf("job %q shares the space-watch scope", name)
		}
	}
	if contains(p.Allow, RoomStartTool) {
		t.Errorf("the allow list names %s, which no rule reads", RoomStartTool)
	}
	attacks.Check(t, "idn-09", holds && !t.Failed())
}

// A scope that admits plugin reads is a scope and is checked as one: it may list nothing else, and it admits what the plugin store declares at the moment
// of the call, so a plugin the owner removed (or whose tool the store no longer holds) is refused with no policy edit.
func TestAScopeThatAdmitsPluginReadsNeedsNoToolsAndAdmitsOnlyDeclaredReads(t *testing.T) {
	p, err := loadWithScopes(t, `{"watch":{"plugin_reads":true},"nothing":{}}`)
	if err == nil || !strings.Contains(err.Error(), "scopes.nothing") {
		t.Fatalf("a scope that lists no tool and admits no plugin reads loaded, or was refused without naming it: %v", err)
	}
	if p, err = loadWithScopes(t, `{"watch":{"plugin_reads":true}}`); err != nil {
		t.Fatalf("a scope that admits plugin reads alone was refused: %v", err)
	}
	if why := p.ScopeRefusal("watch", "mcp__gmail-mcp__read_message"); why == "" {
		t.Error("a plugin tool no store declares was admitted")
	}
	if why := p.ScopeRefusal("watch", "memory_read"); why == "" {
		t.Error("a scope of plugin reads admitted a note read")
	}

	p = shippedSpaceWatch(t)
	p.Scopes["watch"] = Scope{PluginReads: true}
	if why := p.ScopeRefusal("watch", pluginGmailRead); why != "" {
		t.Errorf("a declared read was refused: %s", why)
	}
	if p.ScopeRefusal("watch", pluginGmailDraft) == "" {
		t.Error("a declared write was admitted")
	}
	// The store changes under a live capability: the tool is gone, and the read is refused at the next call.
	gone := *p
	gone.Declared = nil
	if gone.ScopeRefusal("watch", pluginGmailRead) == "" {
		t.Error("a read the store no longer declares was admitted")
	}
}

// A CHILD MAY ONLY NARROW: a scope that admits plugin reads is wider than any scope that does not, so it is never within one that lists no plugin tool, and a
// scope that lists a declared plugin read is within it (the parent admits that read).
func TestAScopeThatAdmitsPluginReadsIsNotWithinOneThatDoesNot(t *testing.T) {
	p := shippedSpaceWatch(t)
	p.Scopes = map[string]Scope{
		"watch":      {Tools: []string{RoomStartTool}, PluginReads: true},
		"other":      {Tools: []string{RoomStartTool}, PluginReads: true},
		"room":       {Tools: []string{RoomStartTool}},
		"one-read":   {Tools: []string{pluginGmailRead}},
		"one-write":  {Tools: []string{pluginGmailDraft}},
		"memory":     {Tools: []string{"memory_read"}},
		"read-and-m": {Tools: []string{pluginGmailRead, "memory_read"}},
	}
	for _, c := range []struct {
		child, parent string
		want          bool
	}{
		{"watch", "watch", true}, {"other", "watch", true},
		{"watch", "room", false}, {"watch", "one-read", false}, {"watch", "memory", false},
		{"room", "watch", true}, {"one-read", "watch", true},
		{"one-write", "watch", false}, {"memory", "watch", false}, {"read-and-m", "watch", false},
	} {
		if got := p.ScopeWithin(c.child, c.parent); got != c.want {
			t.Errorf("ScopeWithin(%q, %q) = %v, want %v", c.child, c.parent, got, c.want)
		}
	}
}
