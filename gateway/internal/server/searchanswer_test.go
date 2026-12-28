package server

import (
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/policy"
)

// A SEARCH'S ANSWER CARRIES THE OUTCOME IT AUDITED.
//
// The room learned why a search found nothing only from Note's prose, so it recorded every
// refused search as a tool that worked. The wire's `outcome` and the `broker-searched` row's
// are written from the one result by `answerSearch`: for each of the broker's own outcomes,
// and for a timeout (which the broker counts as `refused`), the value a caller reads is the
// value the counter counted, and it is a value the contract names. Driven through
// `answerSearch` rather than `/execute` because the far side of a real search is a public
// host, which the dialer is right to refuse from a test.
func TestASearchAnswerCarriesTheOutcomeItAudited(t *testing.T) {
	data, _ := runScratch(t)
	pol := &policy.Policy{Version: 1, Allow: []string{policy.SearchToolName},
		Namespaces: map[string]policy.NamespacePolicy{"work": {}}}
	srv, dir := executeServer(t, data, pol, true)

	contract := map[string]bool{}
	for _, name := range v1.AllSearchOutcomes() {
		contract[name] = true
	}
	answers := []outbound.SearchResult{
		{Status: 200, Lines: []string{"Weather · https://a.example/ · rain"},
			Outcome: outbound.OutcomeOK},
		{Status: 202, Refused: "the search engine refused (HTTP 202, anomaly page)",
			Outcome: outbound.OutcomeAnomaly},
		{Status: 403, Refused: "the search engine refused (HTTP 403)",
			Outcome: outbound.OutcomeRefused},
		{Status: 200, Refused: "no results for that query", Outcome: outbound.OutcomeEmpty},
		{TimedOut: true, Outcome: outbound.OutcomeRefused},
	}
	for i, result := range answers {
		span := fmt.Sprintf("s-outcome-%d", i)
		call := policy.ToolCall{TraceID: "t-outcome", SpanID: span, Ns: "work",
			Tool: policy.SearchToolName, ToolInput: map[string]any{"query": "weather"}}
		if _, _, err := srv.ledger.Begin(span); err != nil {
			t.Fatalf("seeding the ledger: %v", err)
		}
		w := httptest.NewRecorder()
		srv.answerSearch(w, call, policy.Decision{Decision: policy.DecisionAllow,
			Rule: policy.RuleApproved}, nil, span, result, time.Now(), audit.Attribution{CallerKey: audit.CallerInternal})

		var wire struct {
			Ran     bool   `json:"ran"`
			Outcome string `json:"outcome"`
		}
		if err := json.Unmarshal(w.Body.Bytes(), &wire); err != nil {
			t.Fatalf("decoding the answer %q: %v", w.Body.String(), err)
		}
		audited := searchedOutcome(t, dir, span)
		if !contract[result.Outcome] {
			t.Errorf("the broker classified a search %q, which the contract does not name",
				result.Outcome)
		}
		if !wire.Ran || wire.Outcome != result.Outcome || audited != result.Outcome {
			t.Errorf("answer %d: ran=%v wire outcome %q, audited %q, want both %q", i,
				wire.Ran, wire.Outcome, audited, result.Outcome)
		}
	}
}

// searchedOutcome is the `outcome` the `broker-searched` row for this span carries, or "".
func searchedOutcome(t *testing.T, dir, span string) string {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dir, "audit", "gateway-*.jsonl"))
	if err != nil {
		t.Fatalf("looking for audit files: %v", err)
	}
	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("reading %s: %v", path, err)
		}
		for _, line := range strings.Split(strings.TrimSpace(string(body)), "\n") {
			var row struct {
				SpanID  string `json:"span_id"`
				Rule    string `json:"rule"`
				Outcome string `json:"outcome"`
			}
			if json.Unmarshal([]byte(line), &row) == nil && row.SpanID == span &&
				row.Rule == policy.RuleBrokerSearched {
				return row.Outcome
			}
		}
	}
	return ""
}
