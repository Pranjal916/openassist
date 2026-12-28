package audit

import (
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// Background tasks in the record: a row names the run that started it, and a held spawn is shown as the call.

func webSpawn() policy.ToolCall {
	// A cwd, as the room sends one on every call.
	return policy.ToolCall{TraceID: "t-parent", SpanID: "toolu_spawn", Ns: "work",
		Cwd: "/workspace", Tool: policy.SpawnToolName, ToolInput: map[string]any{
			"task": "find the three newest papers on X", "title": "Research X", "web": true}}
}

// A SPAWN HELD FOR ANY REASON SHOWS THE CALL: it has no card of its own text any more, so a spawn the gateway could not read is shown as
// the call it is.
func TestAPauseOnASpawnShowsTheCall(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()

	call := webSpawn()
	call.ToolInput["priority"] = "high"
	if err := auditor.Record(call, policy.Decision{Decision: policy.DecisionNeedApproval,
		Rule: policy.RuleEffectNotUnderstood}, 1); err != nil {
		t.Fatalf("Record: %v", err)
	}
	record := readHeld(t, filepath.Join(dir, "held", "toolu_spawn.json"))
	action, _ := record["action"].(string)
	if !strings.Contains(action, "priority") || !strings.Contains(action, "Research X") {
		t.Errorf("an unreadable spawn was shown as %q; it should be the call itself", action)
	}
}

// A TASK'S ROW NAMES ITS PARENT, so the gateway's own record links a task to the spawn that
// started it; a row for any other call is the shape it always was.
func TestARowNamesTheRunThatStartedIt(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()

	child := policy.ToolCall{TraceID: "t-child", SpanID: "s-1", Ns: "work", Tool: "memory_read",
		ToolInput: map[string]any{"path": "a.md"}, ParentTraceID: "t-parent",
		ParentSpanID: "toolu_spawn", Depth: 1}
	plain := policy.ToolCall{TraceID: "t-parent", SpanID: "s-2", Ns: "work", Tool: "memory_read",
		ToolInput: map[string]any{"path": "a.md"}}
	for _, call := range []policy.ToolCall{child, plain} {
		if err := auditor.Record(call, policy.Decision{Decision: policy.DecisionAllow,
			Rule: policy.RuleAllowed}, 1); err != nil {
			t.Fatalf("Record: %v", err)
		}
	}
	lines := readAuditLines(t, dir)
	var row map[string]any
	if err := json.Unmarshal([]byte(lines[0]), &row); err != nil {
		t.Fatalf("parsing the row: %v", err)
	}
	if row["parent_trace_id"] != "t-parent" || row["parent_span_id"] != "toolu_spawn" ||
		row["depth"] != float64(1) {
		t.Errorf("a task's row does not name its parent: %s", lines[0])
	}
	for _, key := range []string{"parent_trace_id", "parent_span_id", "depth"} {
		if strings.Contains(lines[1], `"`+key+`"`) {
			t.Errorf("a call nobody started carries %q: %s", key, lines[1])
		}
	}
}
