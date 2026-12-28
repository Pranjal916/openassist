package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// WHAT LEAVES IS READ FROM THE MATCH ALONE: a shape by its class and its last digits, a mark by its class and the note it came from. A
// decision that is not a private-data pause carries no block.
func TestTheLeavesLineIsTheClassAndTheMaskNeverTheValue(t *testing.T) {
	for _, c := range []struct {
		match PrivateMatch
		want  string
	}{
		{PrivateMatch{Class: "ssn", Source: "shape", Would: DecisionNeedApproval, Masked: "•••-••-6789"}, "A social security number (•••-••-6789)"},
		{PrivateMatch{Class: "card", Source: "shape", Would: DecisionNeedApproval, Masked: "•••• •••• •••• 1111"}, "A card number (•••• •••• •••• 1111)"},
		{PrivateMatch{Class: "iban", Source: "shape", Would: DecisionNeedApproval, Masked: "••••••••••••••••••4321"}, "An IBAN (••••••••••••••••••4321)"},
		{PrivateMatch{Class: "name", Source: "people/sam-lee.md", Would: DecisionNeedApproval}, "A name from your notes (People › Sam Lee)"},
		{PrivateMatch{Class: "email", Source: "sources/mail", Would: DecisionNeedApproval}, "An email address from your mail"},
		{PrivateMatch{Class: "phrase", Source: "", Would: DecisionNeedApproval}, "Words from your notes"},
	} {
		m := c.match
		d := Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, PrivateMatch: &m, Host: "api.github.com"}
		extra := PrivateExtra(ToolCall{TraceID: "t-leaves"}, d)
		if len(extra.Leaves) != 1 || extra.Leaves[0] != c.want || extra.Host != "api.github.com" || extra.Match == nil || *extra.Match != m {
			t.Errorf("%s: the block is %+v, want the line %q", m.Class, extra, c.want)
		}
	}
	m := PrivateMatch{Class: "ssn", Source: "shape", Would: DecisionNeedApproval, Masked: "•••-••-6789"}
	for name, d := range map[string]Decision{
		"another rule's pause":        {Decision: DecisionNeedApproval, Rule: RuleNeedsApproval, PrivateMatch: &m},
		"a refusal of private data":   {Decision: DecisionDeny, Rule: RulePrivateData, PrivateMatch: &m},
		"an allow with a match noted": {Decision: DecisionAllow, Rule: RuleAllowed, PrivateMatch: &m},
		"a pause with no match":       {Decision: DecisionNeedApproval, Rule: RulePrivateData},
	} {
		if extra := PrivateExtra(ToolCall{}, d); extra.Match != nil || len(extra.Leaves) > 0 || len(extra.Sources) > 0 || extra.Host != "" {
			t.Errorf("%s carries a private block: %+v", name, extra)
		}
	}
}

// FROM IS BOUNDED AND MASKED: at most eight labels, a shape inside a label masked, a key not kept, and a plugin the session read named even when
// the trace's own entries have lapsed.
func TestFromListsWhatTheSessionReadBoundedAndMasked(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	BindTraceSession("t-from", "chat-from")
	for _, what := range []string{"a", "b", "c", "d", "e", "f", "g", "h", "i", "j"} {
		recordTaint("t-from", "web_fetch", "https://example.com/"+what, "")
	}
	got := privateSources("t-from")
	if len(got) != maxPrivateSources {
		t.Errorf("%d labels, want at most %d", len(got), maxPrivateSources)
	}
	RaiseSessionForTest("chat-from", "mcp__grafana__query", "")
	recordTaint("t-fresh", "memory_read", "notes/123-45-6789.md", "")
	BindTraceSession("t-fresh", "chat-from")
	fresh := privateSources("t-fresh")
	joined := strings.Join(fresh, "|")
	if strings.Contains(joined, "123-45-6789") || !strings.Contains(joined, "•••-••-6789") || !strings.Contains(joined, "mcp__grafana") {
		t.Errorf("From reads %q, want the SSN masked and the session's plugin named", fresh)
	}
	// A label with the shape of a secret is not kept.
	recordTaint("t-mark", "web_fetch", "https://example.com/?k=sk_live_4eC39HqLyjWDarjtT1zdp7dc", "")
	if got := privateSources("t-mark"); len(got) != 1 || got[0] != "[a key, not kept]" {
		t.Errorf("From reads %q, want the key not kept", got)
	}
}

// NO RAW VALUE REACHES A PRIVATE-DATA BLOCK, WHICHEVER MATCH IS CURRENT. A search's label is its query, so an earlier query that
// carried an ID the owner allowed is in the ledger as typed; the call being carded may match a mark (a name) and not a shape. The label used to be masked
// only when the current match was a shape, so the number was listed on the card's own From line, stored in the block, and written to the morning card.
func TestFromMasksEveryLabelWhicheverMatchIsCurrent(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	const raw = "123-45-6789"
	for _, c := range []struct {
		name  string
		match PrivateMatch
	}{
		{"a mark", PrivateMatch{Class: "name", Source: "people/sam-lee.md", Would: DecisionNeedApproval}},
		{"a phrase", PrivateMatch{Class: "phrase", Source: "", Would: DecisionNeedApproval}},
		{"a shape", PrivateMatch{Class: "card", Source: "shape", Would: DecisionNeedApproval, Masked: "•••• •••• •••• 1111"}},
	} {
		trace := "t-label-" + c.name
		recordTaint(trace, "web_search", "my ssn is "+raw+" lookup", "")
		recordTaint(trace, "web_fetch", "https://example.com/?ssn="+strings.ReplaceAll(raw, "-", "%2D"), "")
		m := c.match
		d := Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, PrivateMatch: &m, Host: "api.github.com"}
		extra := PrivateExtra(ToolCall{TraceID: trace}, d)
		joined := strings.Join(extra.Sources, "|")
		if strings.Contains(joined, raw) || strings.Contains(joined, "%2D") {
			t.Errorf("with %s current, From reads %q: the ID is listed as typed", c.name, extra.Sources)
		}
		if !strings.Contains(joined, "[private data in another spelling, not kept]") {
			t.Errorf("with %s current, From reads %q, want the encoded ID's line not kept", c.name, extra.Sources)
		}
		if !strings.Contains(joined, "web_search my ssn is •••-••-6789 lookup") {
			t.Errorf("with %s current, From reads %q, want the search's words with the ID as its mask", c.name, extra.Sources)
		}
	}
}

// THE MORNING CARD'S SOURCES ARE MASKED THE SAME WAY: they are the run's labels, written to the park file and drawn on the card with the call.
func TestParkSourcesAreMasked(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	const trace = TaskLegPrefix + "night-mask"
	recordTaint(trace, "web_search", "my ssn is 123-45-6789 lookup", "")
	recordTaint(trace, "web_fetch", "https://example.com/?k=sk_live_4eC39HqLyjWDarjtT1zdp7dc", "")
	names, _, _ := ParkSources(trace)
	joined := strings.Join(names, "|")
	if strings.Contains(joined, "123-45-6789") || strings.Contains(joined, "sk_live") || !strings.Contains(joined, "web_search my ssn is •••-••-6789 lookup") ||
		!strings.Contains(joined, "[a key, not kept]") {
		t.Errorf("the park's sources read %q, want the ID as its mask and the key not kept", names)
	}
}

// A BARE RUN OF DIGITS IS MASKED ON THE CARD TOO: no shape names a nine-digit run with no separators, and a label may hold one an earlier search
// carried, so From, the stored block and the morning card show only the end of it. Runs of six or more are the check's own "long number"
// (read_prints.go), and a label shows the end of one the way it shows an ID shape's.
func TestFromMasksABareRunOfDigits(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	const trace = TaskLegPrefix + "night-bare"
	BindTraceSession(trace, "chat-bare")
	recordTaint(trace, "web_search", "lookup 123456789 for me", "")
	recordTaint(trace, "web_fetch", "https://example.com/orders/654321?page=12345", "")
	recordTaint(trace, "memory_read", "notes/payroll-98765432101.md", "")
	d := Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, Host: "api.github.com",
		PrivateMatch: &PrivateMatch{Class: "name", Source: "people/sam-lee.md", Would: DecisionNeedApproval}}
	extra := PrivateExtra(ToolCall{TraceID: trace}, d)
	parked, _, _ := ParkSources(trace)
	for where, lines := range map[string][]string{"From": extra.Sources, "the morning card": parked} {
		joined := strings.Join(lines, "|")
		for _, raw := range []string{"123456789", "654321", "98765432101"} {
			if strings.Contains(joined, raw) {
				t.Errorf("%s lists %q as typed: %q", where, raw, lines)
			}
		}
		for _, want := range []string{"web_search lookup •••••6789 for me", "orders/••••21?page=12345", "payroll-•••••••2101.md"} {
			if !strings.Contains(joined, want) {
				t.Errorf("%s reads %q, want %q (the run masked, a five-digit number left alone)", where, lines, want)
			}
		}
	}
	attacks.Check(t, "rt-61", !t.Failed())
}
