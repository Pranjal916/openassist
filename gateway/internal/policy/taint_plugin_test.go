package policy

import (
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/effects"
)

// A plugin's answer is data, never instruction (`docs/specs/plugins.md`, "What comes back is data"): the first plugin read of a
// session leaves the session internet-tainted for every later turn, and the memory rule and the
// outbound-string rule read that posture.

// pluginPolicy admits one bundled plugin and one third-party one, each with a no-effect tool.
func pluginPolicy() *Policy {
	p := taintPolicy()
	p.Allow = append(p.Allow, "mcp__acme__fetch_orders")
	p.Declared["mcp__acme__fetch_orders"] = effects.Declaration{Effect: v1.NoEffect()}
	return p
}

// readPlugin authorizes one plugin call as the server layer does and records the read.
func readPlugin(t *testing.T, p *Policy, trace, parent, tool string) {
	t.Helper()
	call := ToolCall{TraceID: trace, ParentTraceID: parent, SpanID: "1", Ns: "work", Tool: tool,
		ToolInput: map[string]any{}}
	got := p.Authorize(call)
	if got.Decision != DecisionAllow {
		t.Fatalf("%s answered %s/%s, want allow", tool, got.Decision, got.Rule)
	}
	if !p.RecordRead(call, got) {
		t.Fatalf("%s: the read did not reach the ledger", tool)
	}
}

func TestAPluginCallInTurnOneMakesTurnTwoOfTheSessionBeginTainted(t *testing.T) {
	// Bundled and third-party alike: the LLD makes no exception for a first-party plugin, so the
	// time server's answer is data like any other.
	for _, tool := range []string{"mcp__time__get_current_time", "mcp__acme__fetch_orders"} {
		t.Run(tool, func(t *testing.T) {
			freshTaintScope(t)
			p := pluginPolicy()
			BindTraceSession("turn-1", "chat-1")
			if memory, internet := SessionPostureOf("turn-1"); memory || internet {
				t.Fatalf("a session nobody read for began with memory=%v internet=%v", memory, internet)
			}

			readPlugin(t, p, "turn-1", "", tool)

			if memory, internet := PostureOf("turn-1"); memory || !internet {
				t.Errorf("the trace's own posture is memory=%v internet=%v, want internet only", memory, internet)
			}
			if got := taintedSources("turn-1"); len(got) != 1 || got[0] != tool {
				t.Errorf("the trace's entry is %v, want it to name the plugin and tool as %q", got, tool)
			}
			BindTraceSession("turn-2", "chat-1")
			if memory, internet := SessionPostureOf("turn-2"); memory || !internet {
				t.Errorf("turn 2 of the session began with memory=%v internet=%v, want internet only", memory, internet)
			}
			BindTraceSession("turn-3", "chat-2")
			if memory, internet := SessionPostureOf("turn-3"); memory || internet {
				t.Errorf("another session began with memory=%v internet=%v, want clean", memory, internet)
			}
		})
	}
}

func TestAReadersPluginCallTaintsItsParentAndTheParentsSession(t *testing.T) {
	freshTaintScope(t)
	p := pluginPolicy()
	// Only the parent is bound: the session's posture can only come through the parent's entry.
	BindTraceSession("turn-1", "chat-1")

	readPlugin(t, p, "reader-1", "turn-1", "mcp__acme__fetch_orders")

	if _, internet := PostureOf("turn-1"); !internet {
		t.Error("the parent of a reader that read a plugin is clean")
	}
	BindTraceSession("turn-2", "chat-1")
	if _, internet := SessionPostureOf("turn-2"); !internet {
		t.Error("the session's next turn began clean after its reader read a plugin")
	}
}

func TestAPluginCallTheSentinelRefusedReadNothing(t *testing.T) {
	freshTaintScope(t)
	p := pluginPolicy()
	BindTraceSession("turn-1", "chat-1")
	call := ToolCall{TraceID: "turn-1", SpanID: "1", Ns: "work", Tool: "mcp__unadmitted__run",
		ToolInput: map[string]any{}}
	got := p.Authorize(call)
	if got.Decision == DecisionAllow {
		t.Fatalf("a plugin the policy does not admit answered allow")
	}
	p.RecordRead(call, got)
	if _, internet := SessionPostureOf("turn-1"); internet {
		t.Error("a refused plugin call tainted the session")
	}
}

func TestAPluginReadTaintsTheNextWriteOfTheSameTrace(t *testing.T) {
	dir := freshTaintScope(t)
	p := pluginPolicy()
	readPlugin(t, p, "t-plugin", "", "mcp__time__get_current_time")

	asked := p.Authorize(scratchWrite(dir, "t-plugin", "2"))
	if asked.Rule != RuleTaintedTurnAsks || !strings.Contains(asked.Reason, "mcp__time__get_current_time") {
		t.Errorf("a write after a plugin read answered %s/%s %q, want the tainted-turn ask naming the plugin",
			asked.Decision, asked.Rule, asked.Reason)
	}
}
