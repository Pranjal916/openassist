package audit

import (
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// THE LEDGER'S LINE IS MASKED BEFORE IT IS CUT: the digest's bound used to cut first, and an ID the cut split no
// longer matched its shape, so its first digits were kept. An honest long search does it, with no attacker.
func TestAnIDTheDigestBoundWouldSplitIsMaskedBeforeTheCut(t *testing.T) {
	for _, tc := range []struct{ class, id, prefix string }{
		{"ssn", "123-45-6789", "123-4"}, {"card", "4111 1111 1111 1111", "4111 1111 1"},
		{"ssn", "987 65 4321", "987 6"}, {"card", "5500005555555559", "55000055"},
	} {
		for pad := 150; pad < 260; pad++ {
			call := policy.ToolCall{Tool: "web_search", ToolInput: map[string]any{"query": strings.Repeat("a ", pad/2) + tc.id}}
			got := shownOf(call, policy.Decision{Decision: policy.DecisionNeedApproval, PrivateMatch: &policy.PrivateMatch{Class: tc.class, Source: "shape"}})
			if strings.Contains(got, tc.prefix) || strings.Contains(got, strings.ReplaceAll(tc.id, " ", "")[:6]) {
				t.Fatalf("%s with %d padding: the row keeps the start of the number: %q", tc.class, pad, got)
			}
			if len(got) > 245 {
				t.Fatalf("%s with %d padding: the line is %d bytes, past the bound", tc.class, pad, len(got))
			}
		}
	}
}

// A READ CARD'S LINE HOLDS NO WORD OF THE RUN (docs/specs/read-leak.md, "The card"): the ledger keeps a count and the plugin's name for a call whose words came from a
// file, whatever the plugin is called. A plugin called `shape` is the case a source-only check gets wrong: it would keep the line with digits masked.
func TestARowForAReadCardKeepsNoWordOfTheRun(t *testing.T) {
	line := "The fan warranty ends on 14 March 2028"
	call := policy.ToolCall{Tool: "web_search", ToolInput: map[string]any{"query": line}}
	for _, match := range []policy.PrivateMatch{
		{Class: "read", Source: "filesystem", Would: policy.DecisionNeedApproval, Masked: "8 words in a row"},
		{Class: "read", Source: "shape", Would: policy.DecisionNeedApproval, Masked: "8 words in a row"},
		{Class: "read", Source: "memory", Would: policy.DecisionNeedApproval, Masked: "a long number"},
		{Class: "unchecked", Source: "session", Would: policy.DecisionNeedApproval},
	} {
		got := shownOf(call, policy.Decision{Decision: policy.DecisionNeedApproval, PrivateMatch: &match})
		for _, word := range []string{"warranty", "2028", "March", "fan"} {
			if strings.Contains(got, word) {
				t.Errorf("%s from %s: the row keeps %q: %q", match.Class, match.Source, word, got)
			}
		}
		if !strings.Contains(got, "not kept") {
			t.Errorf("%s from %s: the row says %q, want the words that say it was not kept", match.Class, match.Source, got)
		}
	}
}
