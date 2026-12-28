package audit

import (
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// A ROW NAMES THE PRINCIPAL THAT ACTED, AND A ROW WITHOUT ONE HAS NO KEY AT ALL. RecordFor
// writes `principal`; RecordAs (the wrapper older callers use) and a row written before any
// caller was named write none, which is the shape every row had before the field existed.
func TestARowNamesItsPrincipalAndAnUnnamedRowCarriesNoKey(t *testing.T) {
	dir := t.TempDir()
	a, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	d := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	call := func(span string) policy.ToolCall { return policy.ToolCall{Ns: "work", Tool: "Read", SpanID: span} }

	if err := a.RecordFor(Attribution{CallerKey: "bearer:console", Principal: "svc:console"}, call("named"), d, 1); err != nil {
		t.Fatalf("RecordFor: %v", err)
	}
	if err := a.RecordOutcomeFor(Attribution{CallerKey: "cap:x", Principal: "job:mail"}, call("outcome"),
		Outcome{Rule: policy.RuleAllowed}, 1); err != nil {
		t.Fatalf("RecordOutcomeFor: %v", err)
	}
	if err := a.RecordAs("bearer:console", call("wrapper"), d, 1); err != nil {
		t.Fatalf("RecordAs: %v", err)
	}
	if err := a.RecordFor(Unauthenticated, call("anon"), d, 1); err != nil {
		t.Fatalf("RecordFor(Unauthenticated): %v", err)
	}
	if err := a.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}

	want := map[string]string{"named": `"principal":"svc:console"`, "outcome": `"principal":"job:mail"`}
	seen := 0
	for _, line := range readLines(t, dir) {
		for span, field := range want {
			if strings.Contains(line, `"span_id":"`+span+`"`) {
				seen++
				if !strings.Contains(line, field) {
					t.Errorf("%s row lacks %s: %s", span, field, line)
				}
			}
		}
		for _, span := range []string{"wrapper", "anon"} {
			if strings.Contains(line, `"span_id":"`+span+`"`) {
				seen++
				if strings.Contains(line, `"principal"`) {
					t.Errorf("%s row names a principal it was never given: %s", span, line)
				}
			}
		}
	}
	if seen != 4 {
		t.Fatalf("read back %d of the 4 rows written", seen)
	}
}
