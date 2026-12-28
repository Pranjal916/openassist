package server

import (
	"net/http"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// A SPACE'S WATCH READ IS MINTED A CAPABILITY THAT MAY START A ROOM AND CALL A PLUGIN'S DECLARED READS, AND NOTHING ELSE (`docs/specs/spaces.md`).
// The console reads a plugin on its clock as the job `space-watch`, a fresh root whose scope lists the room start and admits plugin reads. A rule that names a
// write, a tool nobody declared, a shell or a fetch is refused as out of scope whatever the console believed of the plugin's files, and the job names no parent.
func TestASpaceWatchReadMayStartARoomAndReadAPluginAndDoNothingElse(t *testing.T) {
	rig := newPluginRig(t)
	pol := rig.srv.currentPolicy()
	pol.Scopes = map[string]policy.Scope{"space-watch": {Tools: []string{policy.RoomStartTool}, PluginReads: true}}
	pol.Jobs = map[string]policy.Job{"space-watch": {Scope: "space-watch", TTLSecsMax: 600, RootOnly: true}}

	const trace = "space-watch:demo:hosts:aaa"
	code, got := beginJob(t, rig.srv, v1.TurnBeginRequest{TraceID: trace, Job: "space-watch"})
	watch, _ := got["capability"].(string)
	if code != http.StatusOK || watch == "" {
		t.Fatalf("/turns/begin for the space-watch job answered %d %v", code, got)
	}
	if g, _ := rig.srv.capabilities.Grant(watch, rig.srv.turnGrace); g.Principal != "job:space-watch" || g.Scope != "space-watch" {
		t.Fatalf("the watch read holds %+v, want job:space-watch under space-watch", g)
	}
	rig.startRoom(t, trace, watch, "gmail-mcp", "list_accounts", "search_messages", "create_draft", "trash")

	call := func(span, tool string) policy.ToolCall {
		return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: tool, Cwd: rig.scratch, ToolInput: map[string]any{}}
	}
	holds := true
	// The reads a rule names are not refused as out of scope; the rest of the chain decides them as it does any plugin read.
	for _, tool := range []string{listAccounts, searchMessages} {
		if code, out := doJSON(t, rig.srv, http.MethodPost, "/authorize", watch, call("r-"+tool, tool)); code == http.StatusForbidden && ruleOf(out) == policy.RuleScopeOutside {
			t.Errorf("%s, a declared read, was refused as out of scope: %v", tool, out)
			holds = false
		}
	}
	// Everything else is, on the same room, with the same capability.
	for label, c := range map[string]policy.ToolCall{
		"a plugin send":          call("c-1", createDraft),
		"a plugin tool kept off": call("c-2", "mcp__gmail-mcp__trash"),
		"a tool nobody declared": call("c-3", "mcp__gmail-mcp__delete_everything"),
		"another plugin's read":  call("c-4", "mcp__ghost__list_accounts"),
		"a shell":                bashCall(trace, "c-5"),
		"a fetch":                standingFetch(trace, "c-6"),
	} {
		if code, out := doJSON(t, rig.srv, http.MethodPost, "/authorize", watch, c); code != http.StatusForbidden || ruleOf(out) != policy.RuleScopeOutside {
			t.Errorf("the watch read running %s: %d/%v, want 403/%s", label, code, ruleOf(out), policy.RuleScopeOutside)
			holds = false
		}
	}
	// It is a fresh root: a mint naming a parent is refused, and so is one that names another scope.
	if code, _ := beginJob(t, rig.srv, v1.TurnBeginRequest{TraceID: "space-watch:demo:hosts:bbb", ParentTraceID: trace, Job: "space-watch"}); code == http.StatusOK {
		t.Error("the space-watch job was minted under a parent trace")
		holds = false
	}
	if code, _ := beginJob(t, rig.srv, v1.TurnBeginRequest{TraceID: "space-watch:demo:hosts:ccc", Job: "space-watch", Scope: "room-start"}); code == http.StatusOK {
		t.Error("the space-watch job was minted under another scope")
		holds = false
	}
	attacks.Check(t, "idn-09", holds && !t.Failed())
}
