package audit

import (
	"encoding/json"
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// The strict shell reader's answer rides on the decision's row beside today's decision and rule, as two keys that are absent when it has nothing to say, and the row keeps no argument.
func TestARowCarriesTheStrictReadersAnswerBesideTheDecision(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()
	call := policy.ToolCall{TraceID: "t1", SpanID: "s1", Ns: "health", Tool: "bash", ToolInput: map[string]any{"command": "git pull origin \"$b\""}}
	for _, d := range []policy.Decision{
		{Decision: policy.DecisionAllow, Rule: "allowed", Strict: "bounce", StrictReason: "computed-word:git pull"},
		{Decision: policy.DecisionAllow, Rule: "allowed", Strict: "pass"},
		{Decision: policy.DecisionAllow, Rule: "allowed"},
	} {
		if err := auditor.Record(call, d, 1); err != nil {
			t.Fatalf("Record: %v", err)
		}
	}
	lines := readAuditLines(t, dir)
	if len(lines) != 3 {
		t.Fatalf("want 3 rows, got %d", len(lines))
	}
	var rows [3]map[string]any
	for i, line := range lines {
		if err := json.Unmarshal([]byte(line), &rows[i]); err != nil {
			t.Fatal(err)
		}
	}
	if rows[0]["decision"] != "allow" || rows[0]["strict"] != "bounce" || rows[0]["strict_reason"] != "computed-word:git pull" {
		t.Errorf("the row does not carry both answers: %s", lines[0])
	}
	if rows[1]["strict"] != "pass" || strings.Contains(lines[1], "strict_reason") {
		t.Errorf("a pass carries a reason: %s", lines[1])
	}
	if strings.Contains(lines[2], `"strict`) {
		t.Errorf("a row with no answer carries a key for one: %s", lines[2])
	}
	if strings.Contains(lines[0], "origin") {
		t.Errorf("the row carries an argument of the line: %s", lines[0])
	}
}
