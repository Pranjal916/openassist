package policy

import (
	"fmt"
	"strings"
	"testing"
	"unicode/utf8"

	v1 "openassist/gateway/api/v1"
)

// The ledger line keeps WHAT was reached, not the cargo: a path longer than maxAuditPathLen
// is cut with a "…" marker, and the query string never reaches the record at all.
func TestSubjectCapsTheAuditedPath(t *testing.T) {
	long := "/simple/" + strings.Repeat("é", 100)
	host, path := subject([]v1.Effect{{URL: "https://example.com" + long + "?token=secret"}})
	if host != "example.com" {
		t.Errorf("host = %q, want %q", host, "example.com")
	}
	if !strings.HasSuffix(path, "…") {
		t.Errorf("path = %q, want it cut with a … marker", path)
	}
	if !utf8.ValidString(path) {
		t.Errorf("path = %q, the cut left invalid UTF-8 in the permanent log", path)
	}
	if strings.Contains(path, "token=secret") {
		t.Errorf("path = %q, the query reached the audit record", path)
	}
	if n := len([]rune(path)); n > maxAuditPathLen+1 {
		t.Errorf("path is %d runes, want at most %d plus the marker", n, maxAuditPathLen)
	}

	short := "/simple/requests/"
	if _, kept := subject([]v1.Effect{{URL: "https://example.com" + short}}); kept != short {
		t.Errorf("path = %q, want the short path kept whole", kept)
	}
}

// THE REASON ON THE SAME ROW IS CAPPED THE SAME WAY. The ledger writes `Decision.Reason`
// verbatim beside the capped path, so a reason that interpolated the whole URL would put
// back, one field over, everything the path cap took out. Each fetch reason that names a
// URL, a path or a query is driven here with 2 KB of it.
//
// The control is the head of the same cargo: every reason still names the host and the
// start of what was reached, so a reason that dropped the URL entirely would not pass.
func TestAFetchReasonCarriesAtMostTheCappedPathOfATwoKilobyteUrl(t *testing.T) {
	const tail = "END-OF-THE-LONG-URL"
	as := strings.Repeat("a/", 1024)
	cases := []struct {
		name, url, scope, rule, host, cargo string
	}{
		{"a tapped unlisted read is allowed once", "https://example.com/" + as + tail, "once",
			RuleApproved, "example.com", as},
		{"an unlisted read asks", "https://example.com/" + as + tail, "",
			RuleEgressAsks, "example.com", ""},
	}
	// Two capped fields at most (a path and a query) plus the sentence around them.
	const bound = 2*maxAuditPathLen + 256
	for i, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			dir := freshScope(t)
			call := fetchCall(dir, "t-1", fmt.Sprintf("s-%d", i), tc.url)
			if tc.scope != "" {
				call = signed(call, "7", tc.scope)
			}
			p := fetchPolicy()
			p.Ask = map[string]string{AskRead: PostureAsk} // the card these reasons are for is the owner's choice now
			got := p.Authorize(call)
			if got.Rule != tc.rule {
				t.Fatalf("the fixture decided %s/%s, not %s: %q", got.Decision, got.Rule,
					tc.rule, got.Reason)
			}
			if strings.Contains(got.Reason, tail) || len(got.Reason) > bound {
				t.Errorf("the reason is %d bytes for a %d-byte URL (at most %d allowed) and "+
					"carries its tail: %v", len(got.Reason), len(tc.url), bound,
					strings.Contains(got.Reason, tail))
			}
			if !strings.Contains(got.Reason, tc.host) || (tc.cargo != "" && !strings.Contains(got.Reason, tc.cargo[:16])) {
				t.Errorf("the reason no longer names %s and the start of what was reached: %q",
					tc.host, got.Reason)
			}
		})
	}
}
