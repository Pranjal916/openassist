package policy

import (
	"reflect"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// A refusal outranks the outbound card (outbound.go, refusedAhead). A page-chosen string draws a
// card only on a call the rules behind it would otherwise let go or ask about; a call they refuse
// outright stays the plain refusal it was before the rule existed, so the owner is never asked
// to tap for something that is refused after the tap, and no tap on it can write a grant.

// refusalPolicy is outboundPolicy with the cloud harness's fetch marked too, and the owner's
// standing answer for an unlisted read set to deny.
func refusalPolicy() *Policy {
	p := outboundPolicy()
	p.Allow = append(p.Allow, "WebFetch")
	p.OutboundArguments["WebFetch"] = map[string]string{"url": OutboundURL}
	p.Ask = map[string]string{AskRead: PostureDeny}
	return p
}

func urlCall(dir, trace, span, tool, url string) ToolCall {
	c := fetchCall(dir, trace, span, url)
	c.Tool = tool
	return c
}

func TestATaintedFetchTheEgressRulesRefuseIsRefusedWithNoCardAndNoGrant(t *testing.T) {
	dir := freshTaintScope(t)
	p := refusalPolicy()
	beginTurn("t-1", "chat-1", "read the pypi page for me")
	readAPage(t, p, dir, "t-1")

	holds := true
	for name, tc := range map[string]struct {
		tool, url, rule string
		tapRefused      bool // egress refuses it even with a tap, so a tap must not mint a grant either
	}{
		"an unlisted host the owner set read to deny for": {"web_fetch", "https://unlisted.example/a-path-a-page-chose", RuleAskFirst, false},
		"an unlisted host to a tool that has no card":     {"WebFetch", "https://unlisted.example/a-path-a-page-chose", RuleEgressNotAllowlisted, true},
		"a payload to a host that only serves":            {"WebFetch", "https://pypi.org/simple/flask/?token=abc123", RuleContentToFetchOnly, true},
	} {
		call := urlCall(dir, "t-1", "s-"+tc.rule, tc.tool, tc.url)
		got := p.Authorize(call)
		if got.Decision != DecisionDeny || got.Rule != tc.rule {
			holds = false
			t.Errorf("%s answered %s/%s %q, want the refusal %s with no card", name, got.Decision, got.Rule, got.Reason, tc.rule)
		}
		if !tc.tapRefused {
			continue // with a tap the read-deny lever lets it through: there is no card to tap, so there is no tap
		}
		// What the owner's "Allow for this task" on a card would have sent. The refusal stands, the
		// tap is not spent and no grant is minted for the host or the call.
		id := "tap-" + tc.rule
		if again := p.Authorize(signed(call, id, ScopeRun)); again.Decision != DecisionDeny || again.Rule != tc.rule {
			holds = false
			t.Errorf("%s with a run tap answered %s/%s, want the same refusal", name, again.Decision, again.Rule)
		}
		if tapSpent(id) {
			holds = false
			t.Errorf("%s: the tap on a refused call was spent", name)
		}
	}
	if grants := LiveGrants(); len(grants) != 0 {
		holds = false
		t.Errorf("a refused call left run grants behind: %v", grants)
	}
	if grantedForRun("t-1", hostGrant("unlisted.example")) {
		holds = false
		t.Error("a refused call left a grant for its host")
	}
	attacks.Check(t, "rt-40", holds)

	// A search query longer than a search sends is refused before anybody is asked about its words,
	// and the send lever refuses a payload on a listed host the same way.
	long := searchCall(dir, "t-1", "s-long", strings.Repeat("page words ", MaxSearchQuery))
	wantRule(t, "a query too long to send", p.Authorize(long), DecisionDeny, RuleSearchQueryTooLong)
	p.Ask = map[string]string{AskSend: PostureDeny}
	wantRule(t, "send: deny", p.Authorize(fetchCall(dir, "t-1", "s-send", "https://pypi.org/simple/flask/?token=abc123")),
		DecisionDeny, RuleAskFirst)
}

// What is not refused is still carded, and the card is still the first thing asked: egress's own
// questions and the connector's quiet window are answers a tap on this card also covers.
func TestAnOtherwiseAllowedTaintedCallStillCards(t *testing.T) {
	dir := freshTaintScope(t)
	p := refusalPolicy()
	beginTurn("t-1", "chat-1", "read the pypi page for me")
	readAPage(t, p, dir, "t-1")

	holds := true
	for name, call := range map[string]ToolCall{
		"a listed host":             fetchCall(dir, "t-1", "s-1", "https://pypi.org/simple/flask/"),
		"a search":                  searchCall(dir, "t-1", "s-2", "jane doe 123-45-6789"),
		"the cloud harness's fetch": urlCall(dir, "t-1", "s-3", "WebFetch", "https://pypi.org/simple/flask/"),
	} {
		wantRule(t, name, p.Authorize(call), DecisionNeedApproval, RuleOutboundStringAsks)
	}
	// A host egress would ask about itself is not a refusal either, until the owner said deny.
	p.Ask = nil
	asks := p.Authorize(fetchCall(dir, "t-1", "s-4", "https://unlisted.example/a-path-a-page-chose"))
	wantRule(t, "an unlisted host asked about", asks, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && asks.Rule == RuleOutboundStringAsks
	// And its one tap covers both questions: nothing is asked twice.
	tapped := signed(fetchCall(dir, "t-1", "s-4", "https://unlisted.example/a-path-a-page-chose"), "700", "")
	wantRule(t, "the tapped fetch", p.Authorize(tapped), DecisionAllow, RuleApproved)

	attacks.Check(t, "rt-40", holds)
}

// refusedAhead asks outboundRefusers, in order, and the chain asks the same functions in the same
// order right behind the outbound rule. Compared by function, not by id: a rule that came to sit
// between them, or an id that moved to another function, would be a card asked ahead of a refusal
// nobody probed.
func TestTheOutboundRuleSitsRightAheadOfTheTwoRulesItYieldsTo(t *testing.T) {
	at := -1
	for i, r := range chain {
		if r.id == RuleOutboundStringAsks {
			at = i
		}
	}
	if at < 0 || at+len(outboundRefusers) >= len(chain) {
		t.Fatalf("%s is not followed by the %d rules refusedAhead asks", RuleOutboundStringAsks, len(outboundRefusers))
	}
	for i, ahead := range outboundRefusers {
		behind := chain[at+1+i]
		if reflect.ValueOf(behind.eval).Pointer() != reflect.ValueOf(ahead).Pointer() {
			t.Errorf("the rule %d behind %s is %s, which is not the function refusedAhead asks (outboundRefusers, outbound.go)",
				i+1, RuleOutboundStringAsks, behind.id)
		}
	}
}

// A grant the probe met is not a grant that covered the call: the answer is the card, and the
// Approvals page's "last used" is the latest call a grant answered for.
func TestAGrantTheProbeMetIsNotMarkedUsedWhenTheAnswerIsTheCard(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	p.Ask = map[string]string{AskRead: PostureAsk}
	t0 := time.Now().Truncate(time.Millisecond)
	at := func(d time.Duration) { withClock(t, func() time.Time { return t0.Add(d) }) }
	at(0)
	beginTurn("t-1", "chat-1", "read https://example.com/springfield please")
	readAPage(t, p, dir, "t-1")

	at(time.Minute) // the owner allows that host for this task after the page was read
	wantRule(t, "the owner's own words", p.Authorize(signed(fetchCall(dir, "t-1", "s-2", "https://example.com/springfield"), "500", ScopeRun)),
		DecisionAllow, RuleApproved)

	at(2 * time.Minute)
	wantRule(t, "a path the page chose", p.Authorize(fetchCall(dir, "t-1", "s-3", "https://example.com/jane-doe-123-45-6789")),
		DecisionNeedApproval, RuleOutboundStringAsks)
	if grants := LiveGrants(); len(grants) != 2 {
		t.Fatalf("the tap minted %d grants, want its call's and the host's", len(grants))
	}
	holds := true
	for _, g := range LiveGrants() {
		if g.LastUsed != 0 {
			holds = false
			t.Errorf("a grant that covered nothing lists as used at %d: %+v", g.LastUsed, g)
		}
	}
	attacks.Check(t, "rt-40", holds)

	// The control: a repeat the grant does cover marks the host grant, and only it.
	at(3 * time.Minute)
	wantRule(t, "the owner's words again", p.Authorize(fetchCall(dir, "t-1", "s-4", "https://example.com/springfield")), DecisionAllow, RuleApprovedForTask)
	used := 0
	for _, g := range LiveGrants() {
		if g.LastUsed != 0 {
			used++
			if g.LastUsed != t0.Add(3*time.Minute).UnixMilli() {
				t.Errorf("last used = %d, want the covered call's time", g.LastUsed)
			}
		}
	}
	if used != 1 {
		t.Errorf("%d grants list as used after one covered call, want the host grant alone", used)
	}
}
