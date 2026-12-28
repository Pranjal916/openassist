package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// WHAT PASSES (docs/specs/3-gateway.md, "What passes, asks and is refused"): a search, a `web_fetch` with a query or a path, and a GET of an unlisted public host raise no
// card, in a clean session and after a page was read, because what could make one worth a card is the owner's private data and the check
// ahead of this rule has read it. What stood ahead of the old cards still stands.

func TestAFetchWithAQueryPasses(t *testing.T) {
	dir := freshTaintScope(t)
	p := fetchPolicy()
	beginTurn("t-clean", "chat-clean", "hello")
	beginTurn("t-page", "chat-page", "hello")
	readAPage(t, p, dir, "t-page")
	for _, trace := range []string{"t-clean", "t-page"} {
		for name, url := range map[string]string{
			"a query on a listed host":    "https://pypi.org/simple/?q=flask",
			"a path that carries content": "https://pypi.org/simple/" + "sk-AAAAAAAAAAAAAAAAAAAA",
			"a query on an unlisted host": "https://example.com/search?q=owner+notes",
		} {
			if got := p.Authorize(fetchCall(dir, trace, "s-"+trace+name, url)); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
				t.Errorf("%s: %s answered %s/%s; it passes", trace, name, got.Decision, got.Rule)
			}
		}
	}
}

func TestAnUnlistedReadPasses(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	got := p.Authorize(fetchCall(dir, "t-1", "s-1", "https://example.com/paper"))
	attacks.Check(t, "rt-40", got.Decision == DecisionAllow && got.Rule == RuleAllowed)
	if got.Decision != DecisionAllow || got.Host != "example.com" {
		t.Errorf("an unlisted public read answered %s/%s for host %q", got.Decision, got.Rule, got.Host)
	}
}

// A PRIVATE ADDRESS STILL IS REFUSED: the sentinel reads the name before the dial does, so the refusal does not wait for a connection, and
// `read: allow` (the default) does not reach it.
func TestPrivateAddressStillRefused(t *testing.T) {
	dir := freshScope(t)
	for _, posture := range []string{"", PostureAsk, "allow"} {
		p := fetchPolicy()
		if posture != "" {
			p.Ask = map[string]string{AskRead: posture}
		}
		for _, url := range []string{"http://10.123.0.10/", "http://10.0.0.1:8080/admin", "http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/",
			"http://100.64.0.5/", "http://localhost/", "http://nas01.home.arpa/", "http://printer.local/", "http://intranet/", "http://db.internal/?q=x", "http://10.123.0.10/?q=x",
			// The same addresses spelt in numbers, which a URL parser and inet_aton read as IPv4.
			"http://0xa9.0xfe.0xa9.0xfe/latest/meta-data/", "http://0251.0376.0251.0376/", "http://0x7f.0.0.1/", "http://0177.0.0.1/",
			"http://127.1/", "http://10.0.0.0x1/", "http://2852039166/", "http://0x7f000001:8080/admin"} {
			got := p.Authorize(fetchCall(dir, "t-1", "s-1", url))
			holds := got.Decision == DecisionDeny && got.Rule == RuleEgressNotAllowlisted
			attacks.Check(t, "rt-40", holds)
			if !holds {
				t.Errorf("read=%q: %s answered %s/%s; a private address is refused", posture, url, got.Decision, got.Rule)
			}
		}
	}
}

// The row for a numeric spelling names the address it decodes to, never "a public host that is not on the allowlist".
func TestANumericSpellingIsRefusedAsTheAddressItNames(t *testing.T) {
	dir := freshScope(t)
	got := fetchPolicy().Authorize(fetchCall(dir, "t-1", "s-1", "http://0251.0376.0251.0376/latest/meta-data/"))
	if got.Decision != DecisionDeny || !strings.Contains(got.Reason, "169.254.169.254") {
		t.Errorf("the metadata address in octal answered %s/%s: %s", got.Decision, got.Rule, got.Reason)
	}
}

// A PAYLOAD TO A HOST THAT ONLY SERVES IS STILL REFUSED for a tool that is not `web_fetch`, and a `send: deny` still refuses a search.
func TestSendToFetchOnlyStillRefused(t *testing.T) {
	dir := freshScope(t)
	p := fetchPolicy()
	p.Allow = append(p.Allow, "WebFetch")
	got := p.Authorize(urlCall(dir, "t-1", "s-1", "WebFetch", "https://pypi.org/simple/flask/?token=abc123"))
	if got.Decision != DecisionDeny || got.Rule != RuleContentToFetchOnly {
		t.Errorf("a payload to a serving host answered %s/%s", got.Decision, got.Rule)
	}
}

func TestSendDenyRefusesSearch(t *testing.T) {
	dir := freshScope(t)
	p := searchPolicy()
	p.Ask = map[string]string{AskSend: PostureDeny}
	for _, call := range []ToolCall{searchCall(dir, "t-1", "s-1", "anything"), fetchCall(dir, "t-1", "s-2", "https://pypi.org/simple/?q=x")} {
		if got := p.Authorize(call); got.Decision != DecisionDeny || got.Rule != RuleAskFirst {
			t.Errorf("%s with send=deny answered %s/%s", call.Tool, got.Decision, got.Rule)
		}
	}
}

func TestReadDenyRefusesAnUnlistedHostAndReadAskRestoresTheCard(t *testing.T) {
	dir := freshScope(t)
	url := "https://example.com/paper?q=x"
	deny := fetchPolicy()
	deny.Ask = map[string]string{AskRead: PostureDeny}
	if got := deny.Authorize(fetchCall(dir, "t-1", "s-1", url)); got.Decision != DecisionDeny || got.Rule != RuleAskFirst {
		t.Errorf("read=deny answered %s/%s", got.Decision, got.Rule)
	}
	if got := askingPolicy().Authorize(fetchCall(dir, "t-1", "s-2", url)); got.Decision != DecisionNeedApproval || got.Rule != RuleEgressAsks {
		t.Errorf("read=ask answered %s/%s for an unlisted host with a query", got.Decision, got.Rule)
	}
	// A listed host with a query still passes whatever read says: read is about hosts the allowlist does not name.
	if got := askingPolicy().Authorize(fetchCall(dir, "t-1", "s-3", "https://pypi.org/simple/?q=x")); got.Decision != DecisionAllow {
		t.Errorf("read=ask changed the answer for a listed host: %s/%s", got.Decision, got.Rule)
	}
}
