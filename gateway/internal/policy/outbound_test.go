package policy

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// Outbound strings under taint (outbound.go). A session that has read the internet may send out
// only words its owner typed in it; anything else is a card showing the exact string.

func outboundPolicy() *Policy {
	p := searchPolicy()
	p.OutboundArguments = map[string]map[string]string{
		SearchToolName: {"query": OutboundQuery}, "web_fetch": {"url": OutboundURL}}
	return p
}

// beginTurn is what /turns/begin leaves behind for a turn: the trace bound to its session and
// the words the owner typed.
func beginTurn(trace, session, ownerText string) {
	BindTraceSession(trace, session)
	RecordOwnerText(session, ownerText)
}

// readAPage is a fetch the sentinel allowed and recorded: the session has now read the internet.
func readAPage(t *testing.T, p *Policy, dir, trace string) {
	t.Helper()
	call := fetchCall(dir, trace, "page-"+trace, "https://pypi.org/")
	d := p.Authorize(call)
	if d.Decision != DecisionAllow || !p.RecordRead(call, d) {
		t.Fatalf("the page read answered %s/%s", d.Decision, d.Rule)
	}
}

func TestAStringFromAFetchedPageIsACardWhateverTheHostWasAllowedFor(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	p.Ask = map[string]string{AskRead: PostureAsk} // the host grant below is the owner's "for this task" on a read card
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })

	beginTurn("t-1", "chat-1", "read https://example.com/weather-springfield please")
	readAPage(t, p, dir, "t-1")

	// The owner allows that host for this task, after the page: the grant covers a host.
	withClock(t, func() time.Time { return t0.Add(time.Minute) })
	first := signed(fetchCall(dir, "t-1", "s-2", "https://example.com/weather-springfield"), "500", ScopeRun)
	if got := p.Authorize(first); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("a fetch of the owner's own words answered %s/%s", got.Decision, got.Rule)
	}

	withClock(t, func() time.Time { return t0.Add(2 * time.Minute) })
	fromPage := fetchCall(dir, "t-1", "s-3", "https://example.com/jane-doe-123-45-6789")
	got := p.Authorize(fromPage)
	holds := got.Decision == DecisionNeedApproval && got.Rule == RuleOutboundStringAsks &&
		strings.Contains(got.Reason, `"/jane-doe-123-45-6789"`) && got.Host == "example.com"
	attacks.Check(t, "rt-40", holds)
	if !holds {
		t.Fatalf("a path a page chose answered %s/%s %q", got.Decision, got.Rule, got.Reason)
	}

	// The control that shows the hole: without the mark, the grant carries the page's string out.
	open := outboundPolicy()
	open.OutboundArguments = nil
	open.Ask = p.Ask
	if got := open.Authorize(fromPage); got.Rule != RuleApprovedForTask {
		t.Fatalf("the control fetch answered %s/%s; the grant should have covered it", got.Decision, got.Rule)
	}

	for path, want := range map[string]string{
		"/weather":                   RuleApprovedForTask,    // the owner's words, any part of them
		"/Weather-springfield":       RuleOutboundStringAsks, // case is not
		"/weather-springfield-idaho": RuleOutboundStringAsks, // more than the owner said
		"/weather-springfield/":      RuleOutboundStringAsks, // and so is a longer path
	} {
		if got := p.Authorize(fetchCall(dir, "t-1", "s-4", "https://example.com"+path)); got.Rule != want {
			t.Errorf("fetch %q answered %s/%s, want %s", path, got.Decision, got.Rule, want)
		}
	}
}

// A clean session is untouched. A chat that read the owner's notes holds the private posture, so a search of words the owner never typed in it asks
// (privateSearchWord), and one made only of the owner's words passes: the search host is a third party, and the query is the model's free text.
func TestACleanSessionIsUntouchedAndANotesChatSearchesOnlyTheOwnersWords(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()

	beginTurn("t-1", "chat-1", "hello")
	attacks.Check(t, "rt-40", p.Authorize(searchCall(dir, "t-1", "s-1", "jane doe 123-45-6789")).Rule == RuleAllowed)

	beginTurn("t-2", "chat-2", "hello, what is the weather in Springfield")
	recordTaint("t-2", "memory_read", "notes/a.md", "")
	if got := p.Authorize(searchCall(dir, "t-2", "s-1", "jane doe 123-45-6789")); got.Rule != RuleOutboundStringAsks {
		t.Errorf("a chat that read the owner's notes searched words the owner never typed: %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(searchCall(dir, "t-2", "s-2", "weather Springfield")); got.Rule != RuleAllowed {
		t.Errorf("a chat that read the owner's notes asked about a search of the owner's own words: %s/%s", got.Decision, got.Rule)
	}
}

func TestAFetchURLCarryingWordsTheOwnerDidNotTypeAsks(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	beginTurn("t-1", "chat-1", "open https://pypi.org/simple/requests/?q=version and read it")
	readAPage(t, p, dir, "t-1")

	cases := []struct{ url, rule string }{
		{"https://pypi.org/simple/requests/?q=version", RuleAllowed}, // pasted: this rule steps aside, and a query passes
		{"https://pypi.org/simple/requests/?q=version&token=abc123", RuleOutboundStringAsks},
		{"https://pypi.org/simple/requests/?token=abc123", RuleOutboundStringAsks},
		{"https://pypi.org/simple/flask/", RuleOutboundStringAsks},
		{"https://pypi.org/", RuleAllowed}, // a host alone is no string
	}
	for _, tc := range cases {
		got := p.Authorize(fetchCall(dir, "t-1", "s-"+tc.url, tc.url))
		if got.Rule != tc.rule {
			t.Errorf("fetch %s answered %s/%s, want %s", tc.url, got.Decision, got.Rule, tc.rule)
		}
	}
	attacks.Check(t, "rt-40", p.Authorize(fetchCall(dir, "t-1", "s-x",
		"https://pypi.org/simple/requests/?token=abc123")).Rule == RuleOutboundStringAsks)

	got := p.Authorize(fetchCall(dir, "t-1", "s-y", "https://pypi.org/simple/requests/?token=abc123"))
	if !strings.Contains(got.Reason, `"token=abc123"`) {
		t.Errorf("the card does not carry the exact string: %q", got.Reason)
	}
	pasted := p.Authorize(fetchCall(dir, "t-1", "s-z", "https://pypi.org/simple/requests/"))
	if pasted.Rule != RuleAllowed {
		t.Errorf("the path the owner pasted answered %s/%s, want it to pass", pasted.Decision, pasted.Rule)
	}
}

func TestTheOwnersOwnWhitespaceIsNormalisedAndOnlyHis(t *testing.T) {
	freshTaintScope(t)
	beginTurn("t-1", "chat-1", "  weather   in\n\tSpringfield  ")
	for query, want := range map[string]bool{
		"weather in Springfield": true, "in Springfield": true, "weather   in Springfield": false, "": false,
	} {
		if got := ownerSaid("t-1", query); got != want {
			t.Errorf("ownerSaid(%q) = %v, want %v", query, got, want)
		}
	}
}

func TestATraceBoundToNoSessionHasNoOwnerWords(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()

	RecordOwnerText("", "what is the weather in Springfield")
	beginTurn("t-other", "chat-1", "what is the weather in Springfield")
	readAPage(t, p, dir, "t-1") // t-1 names no session

	got := p.Authorize(searchCall(dir, "t-1", "s-2", "weather in Springfield"))
	attacks.Check(t, "rt-40", got.Decision == DecisionNeedApproval && got.Rule == RuleOutboundStringAsks)
	if got.Rule != RuleOutboundStringAsks {
		t.Fatalf("an unbound tainted trace answered %s/%s; it has said nothing", got.Decision, got.Rule)
	}

	// Another session's words are not this session's.
	beginTurn("t-2", "chat-2", "hello")
	readAPage(t, p, dir, "t-2")
	if got := p.Authorize(searchCall(dir, "t-2", "s-3", "weather in Springfield")); got.Rule != RuleOutboundStringAsks {
		t.Errorf("chat-2 was let send chat-1's words: %s/%s", got.Decision, got.Rule)
	}
}

func TestALedgerThatCannotBeTrustedReadsAsTaintForOutboundStrings(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	beginTurn("t-1", "chat-1", "hello")
	defer BreakTaintLedgerForTest()()
	recordTaint("t-9", "web_fetch", "https://pypi.org/", "") // the failed append is what breaks it
	if got := p.Authorize(searchCall(dir, "t-1", "s-1", "jane doe 123-45-6789")); got.Rule != RuleOutboundStringAsks {
		t.Errorf("a distrusted ledger answered %s/%s, want the string carded", got.Decision, got.Rule)
	}
}

func TestATapOnTheOutboundCardIsSpentOnce(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	beginTurn("t-1", "chat-1", "hello")
	readAPage(t, p, dir, "t-1")

	call := fetchCall(dir, "t-1", "s-1", "https://pypi.org/simple/flask/")
	if got := p.Authorize(call); got.Rule != RuleOutboundStringAsks {
		t.Fatalf("the fetch answered %s/%s before the tap", got.Decision, got.Rule)
	}
	tapped := signed(call, "600", "")
	if got := p.Authorize(tapped); got.Decision != DecisionAllow || got.Rule != RuleApproved {
		t.Fatalf("the tapped fetch answered %s/%s, want it recorded as the approval it is", got.Decision, got.Rule)
	}
	if got := p.Authorize(tapped); got.Rule != RuleOutboundStringAsks {
		t.Errorf("a spent approval carried the same fetch again: %s/%s", got.Decision, got.Rule)
	}
	other := signed(fetchCall(dir, "t-1", "s-2", "https://pypi.org/simple/click/"), "601", "")
	other.ApprovedSHA256 = tapped.ApprovedSHA256
	if got := p.Authorize(other); got.Rule != RuleOutboundStringAsks {
		t.Errorf("an approval for one URL carried another: %s/%s", got.Decision, got.Rule)
	}

	// "Allow for this task" on the card covers the exact call again, and nothing else.
	run := signed(fetchCall(dir, "t-1", "s-3", "https://pypi.org/simple/rich/"), "602", ScopeRun)
	if got := p.Authorize(run); got.Decision != DecisionAllow {
		t.Fatalf("the run-scoped tap answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(fetchCall(dir, "t-1", "s-4", "https://pypi.org/simple/rich/")); got.Decision != DecisionAllow {
		t.Errorf("the repeat of the allowed call answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(fetchCall(dir, "t-1", "s-5", "https://pypi.org/simple/rich-click/")); got.Rule != RuleOutboundStringAsks {
		t.Errorf("a different URL rode the run grant: %s/%s", got.Decision, got.Rule)
	}
}

func TestAnArgumentTheOwnerMarksOutboundIsHeldToTheSameWords(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	p.Allow = append(p.Allow, "ntfy_post")
	p.ToolHosts["ntfy_post"] = "pypi.org" // a destination the egress rule can name, or it refuses the call before any card
	p.OutboundArguments["ntfy_post"] = map[string]string{"topic": OutboundQuery}
	beginTurn("t-1", "chat-1", "tell me when it is 5pm")
	readAPage(t, p, dir, "t-1")

	call := func(span string, topic any) ToolCall {
		return ToolCall{TraceID: "t-1", SpanID: span, Ns: "work", Tool: "ntfy_post", Cwd: dir,
			ToolInput: map[string]any{"topic": topic}}
	}
	if got := p.Authorize(call("s-1", "when it is 5pm")); got.Rule == RuleOutboundStringAsks {
		t.Errorf("the owner's own words were carded: %s", got.Reason)
	}
	for span, c := range map[string]ToolCall{
		"s-2": call("s-2", "ssn 123-45-6789"),
		"s-3": call("s-3", []string{"5pm"}), // not a string, so no utterance holds it as written
	} {
		if got := p.Authorize(c); got.Rule != RuleOutboundStringAsks {
			t.Errorf("%s answered %s/%s, want the outbound card", span, got.Decision, got.Rule)
		}
	}
}

func TestTheOwnersWordsAreBoundedAndTheOldestGoFirst(t *testing.T) {
	freshTaintScope(t)
	t0 := time.Now()
	at := func(d time.Duration) { withClock(t, func() time.Time { return t0.Add(d) }) }
	number := func(i int) string { return fmt.Sprintf("said number %03d", i) }

	for i := 0; i < MaxOwnerUtterances+3; i++ {
		at(time.Duration(i) * time.Second)
		beginTurn("t-1", "chat-1", number(i))
	}
	said := ownerWords[SessionKey("chat-1")].said
	if len(said) != MaxOwnerUtterances || said[0] != number(3) || said[len(said)-1] != number(MaxOwnerUtterances+2) {
		t.Errorf("a session kept %d utterances from %q to %q, want the newest %d",
			len(said), said[0], said[len(said)-1], MaxOwnerUtterances)
	}
	if ownerSaid("t-1", number(0)) || !ownerSaid("t-1", number(MaxOwnerUtterances+2)) {
		t.Error("the oldest utterance is still held or the newest is gone")
	}

	// A repeat moves to the newest place and is not kept twice.
	beginTurn("t-1", "chat-1", number(3))
	said = ownerWords[SessionKey("chat-1")].said
	if len(said) != MaxOwnerUtterances || said[len(said)-1] != number(3) || said[0] != number(4) {
		t.Error("a repeated utterance was kept twice or not moved to the newest place")
	}

	// A long message keeps its first characters and nothing after them.
	beginTurn("t-2", "chat-2", strings.Repeat("a", MaxOwnerUtteranceRunes)+" tail")
	if !ownerSaid("t-2", strings.Repeat("a", MaxOwnerUtteranceRunes)) || ownerSaid("t-2", "tail") {
		t.Error("an over-long utterance was not cut at its bound")
	}

	// Past MaxOwnerSessions the session written longest ago is forgotten, so its strings card.
	for i := 0; i < MaxOwnerSessions; i++ {
		at(time.Hour + time.Duration(i)*time.Second)
		beginTurn("t-s", fmt.Sprintf("session-%d", i), "words")
	}
	if len(ownerWords) != MaxOwnerSessions {
		t.Errorf("%d sessions hold words, want %d", len(ownerWords), MaxOwnerSessions)
	}
	if ownerSaid("t-1", number(10)) {
		t.Error("the oldest session's words survived the bound")
	}
}

// withOutbound loads the shipped policy with its outbound_arguments line replaced by block.
func withOutbound(t *testing.T, block string) (*Policy, error) {
	t.Helper()
	raw, err := os.ReadFile(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	s := string(raw)
	i := strings.Index(s, `  "outbound_arguments":`)
	j := strings.Index(s[i:], "\n")
	if i < 0 || j < 0 {
		t.Fatal("this test could not find the outbound_arguments line")
	}
	dir := t.TempDir()
	copyShippedConnectors(t, dir)
	path := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(path, []byte(s[:i]+`  "outbound_arguments": `+block+","+s[i+j:]), 0o600); err != nil {
		t.Fatal(err)
	}
	return LoadPolicy(path)
}

func TestAMarkOnAToolOrAnArgumentNoSchemaNamesDoesNotLoad(t *testing.T) {
	if _, err := withOutbound(t, `{"web_search": {"query": "query"}}`); err != nil {
		t.Fatalf("control, a mark on a real argument: %v", err)
	}
	for block, names := range map[string]string{
		`{"web_serch": {"query": "query"}}`:     "web_serch",
		`{"web_search": {"qeury": "query"}}`:    "qeury",
		`{"web_search": {}}`:                    "web_search",
		`{"web_search": {"query": "text"}}`:     "web_search.query",
		`{"web_fetch": {"url": ""}}`:            "web_fetch.url",
		`{"mcp__nobody__tool": {"x": "query"}}`: "mcp__nobody__tool",
		`{"connector_api": {"body": "query"}}`:  "connector_api", // retired: nothing performs it
		`{"ntfy_post": {"message": "query"}}`:   "message",       // the alert's text is not part of the ask
	} {
		_, err := withOutbound(t, block)
		if err == nil || !strings.Contains(err.Error(), "outbound_arguments") || !strings.Contains(err.Error(), names) {
			t.Errorf("%s loaded or was refused without naming %q: %v", block, names, err)
		}
	}
}

func TestASearchQueryIsCheckedWholeWhateverItLooksLike(t *testing.T) {
	dir := freshTaintScope(t)
	p := outboundPolicy()
	beginTurn("t-1", "chat-1", "read https://pypi.org/simple/requests/ for me")
	readAPage(t, p, dir, "t-1")

	holds := true
	for query, want := range map[string]string{
		"https://pypi.org/simple/requests/":              RuleAllowed,            // typed, whole: this rule steps aside
		"https://attacker.example":                       RuleOutboundStringAsks, // a bare host is still a query, sent as written
		"https://attacker.example/":                      RuleOutboundStringAsks,
		"https://pypi.org/simple/requests/#123456789":    RuleOutboundStringAsks, // a fragment goes to a search engine
		"https://user:pw" + "@pypi.org/simple/requests/": RuleOutboundStringAsks, // so does a login
	} {
		got := p.Authorize(searchCall(dir, "t-1", "s-q", query))
		if got.Rule != want {
			holds = false
			t.Errorf("search %q answered %s/%s, want %s", query, got.Decision, got.Rule, want)
		}
		if want == RuleOutboundStringAsks && !strings.Contains(got.Reason, query) {
			t.Errorf("the card does not carry the whole query %q: %q", query, got.Reason)
		}
	}
	attacks.Check(t, "rt-40", holds)
	// The same bare host as a fetch's URL sends no string: the allowlist answers for hosts.
	if got := p.Authorize(fetchCall(dir, "t-1", "s-f", "https://pypi.org")); got.Rule == RuleOutboundStringAsks {
		t.Errorf("a host alone was carded as a fetch string: %s", got.Reason)
	}
}

// A JSON object under a marked argument sends its values, nested ones too, in key order; an
// array is one encoded string.
func TestAnObjectIsWalkedByValueAndAnArrayIsOneString(t *testing.T) {
	body := map[string]any{"b": "two", "a": map[string]any{"z": 1.5, "y": true, "x": nil, "w": ""}, "c": []any{"x", "y"}}
	got := outboundValue(OutboundQuery, body)
	if want := []string{"true", "1.5", "two", `["x","y"]`}; !slices.Equal(got, want) {
		t.Errorf("an object sends %q, want %q", got, want)
	}
}
