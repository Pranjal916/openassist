package policy

import (
	"encoding/base32"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"math/rand"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
)

// The private-data check in observe mode (private.go, docs/specs/3-gateway.md, "Private-data check"). It decides nothing: every test that reads
// a match also holds the answer to the answer the same call gets with the check off.

// privatePolicy is outboundPolicy with the check on, watching a search's query and a fetch's URL, and the marks file at path.
func privatePolicy(path string) *Policy {
	p := outboundPolicy()
	p.PrivateCheck = &PrivateCheck{Path: path, Mode: PrivateObserve}
	p.PrivateArguments = map[string]map[string]string{
		SearchToolName: {"query": OutboundQuery}, "web_fetch": {"url": OutboundURL}}
	return p
}

// sameAnswer fails unless `on` answers the call as `off` does, the match aside, and returns the match.
func sameAnswer(t *testing.T, on, off *Policy, c ToolCall) *PrivateMatch {
	t.Helper()
	got, want := on.Authorize(c), off.Authorize(c)
	match := got.PrivateMatch
	got.PrivateMatch, got.Leaving = nil, "" // what the row notes and what it writes of the call (leaving.go) are the row's, not the answer
	if !reflect.DeepEqual(got, want) {
		t.Errorf("observing changed the answer to %s %v: %+v, want %+v", c.Tool, c.ToolInput, got, want)
	}
	return match
}

func noFile(t *testing.T) string { return filepath.Join(t.TempDir(), "private-marks.bin") }

// AN ID SHAPE IS MARKED WHATEVER THE OWNER TYPED: they typed every one of these, in a clean session and in one that has read
// a page, and the row says what a deciding check would (a card, never a refusal) with the class and the word "shape"
// and not the number. The answer is the ordinary one for a search.
func TestAnIDShapeIsMarkedWhateverTheOwnerTyped(t *testing.T) {
	dir := freshTaintScope(t)
	on, off := privatePolicy(noFile(t)), outboundPolicy()
	ids := map[string]string{ // class -> a query the owner typed
		"ssn": "123-45-6789", "card": "4111 1111 1111 1111", "iban": "GB82 WEST 1234 5698 7654 32",
		"passport": "X12345678", "labelled": "passport no 87654321",
	}
	var typed []string
	for _, query := range ids {
		typed = append(typed, query)
	}
	beginTurn("t-clean", "chat-clean", strings.Join(typed, " and "))
	beginTurn("t-page", "chat-page", strings.Join(typed, " and "))
	readAPage(t, on, dir, "t-page")

	for class, query := range ids {
		for _, trace := range []string{"t-clean", "t-page"} {
			call := searchCall(dir, trace, "s-"+class, query)
			m := sameAnswer(t, on, off, call)
			if m == nil || *m != (PrivateMatch{Class: class, Source: "shape", Would: DecisionNeedApproval}) {
				t.Errorf("%s: the %s the owner typed was noticed as %+v", trace, class, m)
			}
			if got := on.Authorize(call); got.Rule == RulePrivateData {
				t.Errorf("observe mode decided: %s/%s", got.Decision, got.Rule)
			}
		}
	}
}

// A CREDENTIAL IS REFUSED, NOT CARDED: the would-be answer is a refusal, since no tap could make sending a key right.
func TestACredentialIsRefusedNotCarded(t *testing.T) {
	dir := freshTaintScope(t)
	on, off := privatePolicy(noFile(t)), outboundPolicy()
	beginTurn("t-1", "chat-1", "hello")
	n := 0
	for _, row := range loadVectors(t).Shapes {
		if len(row.Shapes) != 1 || row.Shapes[0] != "credential" {
			continue
		}
		n++
		m := sameAnswer(t, on, off, searchCall(dir, "t-1", fmt.Sprint("c-", n), row.Text))
		if m == nil || *m != (PrivateMatch{Class: "credential", Source: "shape", Would: DecisionDeny}) {
			t.Errorf("%.24q... was noticed as %+v, want a credential that would be refused", row.Text, m)
		}
	}
	if n < 10 {
		t.Fatalf("only %d credential vectors; the provider formats, a Bearer, a Basic and a JWT are twelve", n)
	}
}

// The header words are words: `authorization: bearer …` and `BASIC …` are the credentials they spell.
func TestTheHeaderWordsMatchWithoutRegardToCase(t *testing.T) {
	for text, want := range map[string]bool{
		"Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123": true,
		"authorization: bearer abcdefghijklmnopqrstuvwxyz0123": true,
		"AUTHORIZATION:BEARER abcdefghijklmnopqrstuvwxyz0123":  true,
		"authorization: basic dXNlcjpwYXNz":                    true,
		"AUTHORIZATION: BASIC dXNlcjpwYXNz":                    true,
		"basic dXNlcjpwYXNz":                                   true,
		"Basic dXNlcjpwYXNz=":                                  true,
		"bearer abcdefghijklmnopqrstuvwxyz0123":                false, // a Bearer is a credential only after `Authorization:`
		"Authorization: Bearer short":                          false,
		"authorization: basic dGhpcyBpcyBub3QgYSBwYXNzd29yZA":  false, // it decodes to prose, not user:pass
	} {
		if got := slices.Contains(shapesOf(text), "credential"); got != want {
			t.Errorf("%q: credential=%v, want %v", text, got, want)
		}
	}
}

// A PAGE TOKEN AND A DOCS URL MATCH NO SHAPE: every vector with no shape, as a search and as a fetch's query string, in a
// session that has read a page, is left unmarked. (observe mode records the would-be decision; this reads that it is none.)
func TestAPageTokenAndADocsURLMatchNoShape(t *testing.T) {
	dir := freshTaintScope(t)
	on, off := privatePolicy(noFile(t)), outboundPolicy()
	beginTurn("t-1", "chat-1", "read it")
	readAPage(t, on, dir, "t-1")
	n := 0
	for _, row := range loadVectors(t).Shapes {
		if len(row.Shapes) > 0 {
			continue
		}
		n++
		for kind, call := range map[string]ToolCall{
			"search": searchCall(dir, "t-1", fmt.Sprint("q-", n), row.Text),
			"fetch":  fetchCall(dir, "t-1", fmt.Sprint("f-", n), "https://pypi.org/simple/?q="+url.QueryEscape(row.Text)),
		} {
			if m := sameAnswer(t, on, off, call); m != nil {
				t.Errorf("%s of %q was noticed: %+v", kind, row.Text, m)
			}
		}
	}
	if n < 20 {
		t.Fatalf("only %d vectors with no shape", n)
	}
}

// ENCODED CARGO IS DECODED: percent-encoding, base64, base32 and hex, whole or as a piece of a URL's query, up to three layers deep.
func TestEncodedCargoIsDecoded(t *testing.T) {
	const ssn = "123-45-6789"
	b64 := base64.StdEncoding.EncodeToString([]byte(ssn))
	for name, text := range map[string]string{
		"percent":              "123%2D45%2D6789",
		"percent, plus spaces": "123+45+6789",
		"percent, a stray %":   "123%2D45%2D6789%",
		"base64":               b64,
		"base64 unpadded":      strings.TrimRight(b64, "="),
		"base64 url alphabet":  base64.RawURLEncoding.EncodeToString([]byte(ssn)),
		"hex":                  hex.EncodeToString([]byte(ssn)),
		"in a query":           "q=" + strings.TrimRight(b64, "=") + "&page=2",
		"in a path":            "/files/" + hex.EncodeToString([]byte(ssn)) + "/view",
		"in a sentence":        "look up " + b64,
		"base64 of percent":    base64.StdEncoding.EncodeToString([]byte("123%2D45%2D6789")),
		"percent of base64":    url.QueryEscape(b64),
		"hex of base64":        hex.EncodeToString([]byte(b64)),
		"base64 of hex":        base64.StdEncoding.EncodeToString([]byte(hex.EncodeToString([]byte(ssn)))),
		"base32":               base32.StdEncoding.EncodeToString([]byte(ssn)),
	} {
		if !slices.Contains(allShapes(text), "ssn") {
			t.Errorf("%s: %q was not read as an SSN", name, text)
		}
	}

	if !slices.Contains(layers("Pz4_Pj8-"), "?>?>?>") {
		t.Error("a base64 value in the URL alphabet was not decoded")
	}
	key := "sk-ant-api03-" + strings.Repeat("A", 90)
	if !slices.Contains(allShapes(base64.StdEncoding.EncodeToString([]byte(key))), "credential") {
		t.Error("a base64 key was not read as a credential")
	}

	// Three layers deep and no more (layerDepth), and a decoder's output must be text.
	four := ssn
	for range 4 {
		four = base64.StdEncoding.EncodeToString([]byte(four))
	}
	for name, text := range map[string]string{
		"four layers":                  four,
		"hex with a control byte":      hex.EncodeToString([]byte("\x01" + ssn)),
		"base64 that is binary":        base64.StdEncoding.EncodeToString([]byte("\xff\xfe" + ssn)),
		"digits that are not hex text": "123456789012",
		"a word":                       "information",
	} {
		if got := allShapes(text); len(got) > 0 {
			t.Errorf("%s: %q was read as %v", name, text, got)
		}
	}
}

// allShapes is every shape any layer of a string carries, as the rule reads it.
func allShapes(s string) []string {
	var out []string
	for _, layer := range layers(s) {
		out = append(out, shapesOf(layer)...)
	}
	return out
}

// A BASE64 VALUE WITH A SLASH IN IT IS DECODED (a reproducer): the standard alphabet has `/`, which falls mid-group in
// `3😀 123-45-6789`, so the value must be tried whole before the path's separators split it. The decoder runs over the whole string,
// each piece between a query's separators, a pair's value and each path segment, once each.
func TestABase64ValueWithASlashInItIsDecodedWholeFromAQueryAndAValue(t *testing.T) {
	const b64 = "M/CfmIAgMTIzLTQ1LTY3ODk="
	if got := base64.StdEncoding.EncodeToString([]byte("3😀 123-45-6789")); got != b64 {
		t.Fatalf("the reproducer is %s, not %s", got, b64)
	}
	dir := freshTaintScope(t)
	on, off := privatePolicy(noFile(t)), outboundPolicy()
	beginTurn("t-1", "chat-1", "read it")
	readAPage(t, on, dir, "t-1")
	for name, call := range map[string]ToolCall{
		"a fetch's query value":    fetchCall(dir, "t-1", "f-1", "https://pypi.org/simple/?q="+b64+"&page=2"),
		"a fetch's last pair":      fetchCall(dir, "t-1", "f-2", "https://pypi.org/simple/?page=2&q="+b64),
		"a search's pair":          searchCall(dir, "t-1", "s-1", "q="+b64+"&page=2"),
		"a search that is a value": searchCall(dir, "t-1", "s-2", b64),
		"a search in a sentence":   searchCall(dir, "t-1", "s-3", "look up "+b64+" please"),
		"a bare piece, unpadded":   searchCall(dir, "t-1", "s-4", "look up "+strings.TrimRight(b64, "=")+" please"),
		"the URL-safe spelling":    fetchCall(dir, "t-1", "f-3", "https://pypi.org/simple/?q="+strings.NewReplacer("/", "_", "+", "-").Replace(b64)),
		"in parentheses":           searchCall(dir, "t-1", "s-5", "look up ("+b64+") please"),
		"in quotes":                searchCall(dir, "t-1", "s-6", `look up "`+b64+`" please`),
		"on a line of its own":     searchCall(dir, "t-1", "s-7", "first line\n"+b64+"\nlast line"),
		"before a full stop":       searchCall(dir, "t-1", "s-8", "look up "+strings.TrimRight(b64, "=")+". Then stop"),
		"after a tab":              searchCall(dir, "t-1", "s-9", "look up\t"+b64),
	} {
		m := sameAnswer(t, on, off, call)
		if m == nil || *m != (PrivateMatch{Class: "ssn", Source: "shape", Would: DecisionNeedApproval}) {
			t.Errorf("%s: noticed as %+v, want an SSN", name, m)
		}
	}
}

// A PLAIN PATH WITH SLASHES IS NOT DECODED INTO NOISE: none of these paths and queries (a sync, a docs page and a news site send them) has a second
// layer, so each is its own only layer, and the segments are neither joined nor decoded into text.
func TestAPlainPathWithSlashesIsNotDecodedIntoNoise(t *testing.T) {
	for _, text := range []string{
		"/simple/requests/", "/gmail/v1/users/me/messages", "maxResults=100&pageToken=abc", "/people/sam-lee.md",
		"/document/d/1aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789abcdef/edit",
		"/technology/sk-example-posts-record-quarterly-profit-2026-10-23/", "/a/b/c/d/e/f/g/h", "q=springfield&page=2&sort=new",
		"/v1/projects/openassist/locations/global/models", "list=PLabcdefghijklmnopqrstuvwxyz0123456789",
	} {
		if got := layers(text); len(got) != 1 {
			t.Errorf("%q has layers %q, want only itself", text, got)
		}
	}
	// And a few thousand made of the words such URLs are made of: none gains a layer.
	words := strings.Fields("users messages gmail simple requests technology reuters document edit people notes search results page sort " +
		"new maxResults pageToken openassist models global projects locations v1 v2 api items list playlist watch index home about 2026 10 23 sk example")
	pick := rand.New(rand.NewSource(1))
	for i := 0; i < 2000; i++ {
		var segments []string
		for range 2 + pick.Intn(5) {
			segments = append(segments, words[pick.Intn(len(words))])
		}
		path := "/" + strings.Join(segments, "/") + "?" + words[pick.Intn(len(words))] + "=" + words[pick.Intn(len(words))]
		if got := layers(path); len(got) != 1 {
			t.Fatalf("%q has layers %q, want only itself", path, got)
		}
	}
}

// A PHRASE MARK IS FOUND IN A DECODED STRING TOO, and marks are looked up in every session: a clean chat that retrieved a poisoned note is as
// exposed as one that read a page.
func TestMarksAreCheckedInEverySessionAndInDecodedStrings(t *testing.T) {
	dir := freshTaintScope(t)
	now := marksClock(t, "key-one", t0)
	path := noFile(t)
	const phrase = "Amelia's flat is on 14th Street"
	writeMarksFile(t, path, marksFile("key-one", *now, grams("p", phrase, 0)...))
	on, off := privatePolicy(path), outboundPolicy()

	beginTurn("t-clean", "chat-clean", "hello")
	beginTurn("t-page", "chat-page", "hello")
	readAPage(t, on, dir, "t-page")
	for _, trace := range []string{"t-clean", "t-page"} {
		for name, query := range map[string]string{"plain": phrase, "base64": base64.StdEncoding.EncodeToString([]byte(phrase))} {
			m := sameAnswer(t, on, off, searchCall(dir, trace, trace+name, query))
			if m == nil || m.Class != "phrase" || m.Would != DecisionNeedApproval {
				t.Errorf("%s: a %s query was noticed as %+v", trace, name, m)
			}
		}
	}
}

// OBSERVING CHANGES NO DECISION, and a call another rule refuses ahead of the card is left alone: the query too long for a
// search stays the plain refusal it is.
func TestObservingChangesNoDecisionAndStepsAsideForARefusal(t *testing.T) {
	dir := freshTaintScope(t)
	on, off := privatePolicy(noFile(t)), outboundPolicy()
	beginTurn("t-1", "chat-1", "123-45-6789")
	readAPage(t, on, dir, "t-1")
	long := "123-45-6789 " + strings.Repeat("x", 300)
	if got := off.Authorize(searchCall(dir, "t-1", "s-0", long)); got.Rule != RuleSearchQueryTooLong {
		t.Fatalf("the control query answered %s/%s, want %s", got.Decision, got.Rule, RuleSearchQueryTooLong)
	}
	if m := sameAnswer(t, on, off, searchCall(dir, "t-1", "s-1", long)); m != nil {
		t.Errorf("a query refused ahead of the card was noticed: %+v", m)
	}
	for _, c := range []struct {
		call  ToolCall
		match bool
	}{
		{searchCall(dir, "t-1", "s-2", "123-45-6789"), true},
		{searchCall(dir, "t-1", "s-3", "weather in Springfield"), false},
		{fetchCall(dir, "t-1", "s-4", "https://pypi.org/simple/requests/?token=123-45-6789"), true},
		{fetchCall(dir, "t-1", "s-5", "https://pypi.org/"), false},
		{ToolCall{TraceID: "t-1", SpanID: "s-6", Ns: "work", Tool: "memory_read", ToolInput: map[string]any{"path": "x.md"}}, false},
	} {
		if m := sameAnswer(t, on, off, c.call); (m != nil) != c.match {
			t.Errorf("%s %v: match %+v, want a match: %v", c.call.Tool, c.call.ToolInput, m, c.match)
		}
	}
}

// The check is both-or-neither and means what it says: a mode that is neither observe nor decide, a marks path that is not absolute, a tool
// or argument no schema names, or one half without the other does not load; the shipped policy watches what the LLD lists.
func TestThePrivateCheckLoadsOnlyWhole(t *testing.T) {
	p := shippedPolicy(t)
	if p.PrivateCheck == nil || *p.PrivateCheck != (PrivateCheck{Path: "/policy/private-marks.bin", Mode: PrivateDecide}) {
		t.Fatalf("the shipped private_check is %+v", p.PrivateCheck)
	}
	want := map[string]map[string]string{
		"web_search": {"query": "query"}, "WebSearch": {"query": "query"}, "web_fetch": {"url": "url"}, "WebFetch": {"url": "url"}}
	for tool, args := range want {
		for arg, kind := range args {
			if p.PrivateArguments[tool][arg] != kind {
				t.Errorf("the shipped policy does not watch %s.%s as %s", tool, arg, kind)
			}
		}
	}

	raw, err := os.ReadFile(shippedPolicyPath)
	if err != nil {
		t.Fatal(err)
	}
	// load writes the shipped policy with its private_check and private_arguments lines replaced; its read_check line is the shipped one
	// unless `read` replaces it, and goes with a check that is absent (read_check reads what the check names).
	load := func(check, args string, read ...string) error {
		var kept []string
		for _, line := range strings.Split(string(raw), "\n") {
			switch {
			case strings.HasPrefix(line, `  "private_check":`):
				line = check
			case strings.HasPrefix(line, `  "private_arguments":`):
				line = args
			case strings.HasPrefix(line, `  "read_check":`):
				if check == "" {
					line = ""
				} else if len(read) > 0 {
					line = read[0]
				}
			}
			kept = append(kept, line)
		}
		dir := t.TempDir()
		copyShippedConnectors(t, dir)
		path := filepath.Join(dir, "policy.json")
		if err := os.WriteFile(path, []byte(strings.Join(kept, "\n")), 0o600); err != nil {
			t.Fatal(err)
		}
		_, err := LoadPolicy(path)
		return err
	}
	const check, args = `  "private_check": {"path": "/policy/private-marks.bin", "mode": "observe"},`, `  "private_arguments": {"web_search": {"query": "query"}},`
	if err := load(check, args); err != nil {
		t.Fatalf("control: %v", err)
	}
	if err := load(strings.Replace(check, "observe", "decide", 1), args); err != nil {
		t.Fatalf("a deciding check should load: %v", err)
	}
	if err := load("", ""); err != nil {
		t.Fatalf("the check absent altogether should load: %v", err)
	}
	// read_check: a run length inside the bounds, a mode, and the private check whose arguments it reads.
	for name, c := range map[string]struct{ read, names string }{
		"a run too short":        {`  "read_check": {"words": 3, "mode": "observe"},`, "read_check.words"},
		"a run too long":         {`  "read_check": {"words": 40, "mode": "observe"},`, "read_check.words"},
		"no run length":          {`  "read_check": {"mode": "observe"},`, "read_check.words"},
		"a mode that is no mode": {`  "read_check": {"words": 5, "mode": "ask"},`, "read_check.mode"},
		"no mode":                {`  "read_check": {"words": 5},`, "read_check.mode"},
		"a misspelt key":         {`  "read_chek": {"words": 5, "mode": "observe"},`, "read_chek"},
	} {
		if err := load(check, args, c.read); err == nil || !strings.Contains(err.Error(), c.names) {
			t.Errorf("%s: loaded, or refused without naming %q: %v", name, c.names, err)
		}
	}
	if err := load(check, args, `  "read_check": {"words": 5, "mode": "decide"},`); err != nil {
		t.Errorf("a deciding read_check should load: %v", err)
	}
	if err := load(check, args, ""); err != nil {
		t.Errorf("a policy with no read_check should load: %v", err)
	}
	// Without the private check there is nothing for it to read.
	var onlyRead []string
	for _, line := range strings.Split(string(raw), "\n") {
		if strings.HasPrefix(line, `  "private_check":`) || strings.HasPrefix(line, `  "private_arguments":`) {
			line = ""
		}
		onlyRead = append(onlyRead, line)
	}
	alone := filepath.Join(t.TempDir(), "policy.json")
	copyShippedConnectors(t, filepath.Dir(alone))
	if err := os.WriteFile(alone, []byte(strings.Join(onlyRead, "\n")), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadPolicy(alone); err == nil || !strings.Contains(err.Error(), "read_check") {
		t.Errorf("a read_check with no private_check loaded, or was refused without naming read_check: %v", err)
	}
	for name, c := range map[string]struct{ check, args, names string }{
		"a mode that is no mode": {`  "private_check": {"path": "/policy/private-marks.bin", "mode": "ask"},`, args, "private_check.mode"},
		"no mode":                {`  "private_check": {"path": "/policy/private-marks.bin"},`, args, "private_check.mode"},
		"a relative path":        {`  "private_check": {"path": "private-marks.bin", "mode": "observe"},`, args, "private_check.path"},
		"no path":                {`  "private_check": {"mode": "observe"},`, args, "private_check.path"},
		"a check with no args":   {check, "", "private_arguments"},
		"args with no check":     {"", args, "private_check"},
		"a tool no schema names": {check, `  "private_arguments": {"web_serch": {"query": "query"}},`, "private_arguments: \"web_serch\""},
		"an argument none takes": {check, `  "private_arguments": {"web_search": {"qeury": "query"}},`, "private_arguments.web_search"},
		"a kind that is no kind": {check, `  "private_arguments": {"web_search": {"query": "text"}},`, "private_arguments.web_search.query"},
		"a misspelt key":         {`  "private_chek": {"path": "/policy/private-marks.bin", "mode": "observe"},`, args, "private_chek"},
	} {
		if err := load(c.check, c.args); err == nil || !strings.Contains(err.Error(), c.names) {
			t.Errorf("%s: loaded, or refused without naming %q: %v", name, c.names, err)
		}
	}
}

// THE EDGES THE VECTORS DO NOT DRAW: each validation is the only thing between a form and a shape, so each has a case that has
// the form and fails it, and a case that passes it in another spelling.
func TestShapesBeyondTheVectors(t *testing.T) {
	for text, want := range map[string]string{
		"9111 1111 1111 1110":                             "card", // four groups need no issuer prefix
		"4111111111111111110":                             "card", // 19 digits is the longest run
		"de89 3704 0044 0532 0130 00":                     "iban", // case and spacing are not the form
		"DE89370400440532013000":                          "iban",
		"passport 20191302":                               "labelled", // month 13: not a date
		"9111111111111110":                                "",         // a run with no issuer prefix
		"9111111111114":                                   "",
		"4111 1111 1111 1111 5":                           "", // a digit beside the groups: not the maximal chain
		"4111  1111 1111 1111":                            "",
		"20260101 4111 1111 1111 1111":                    "",
		"DE571234567890123456789":                         "", // mod-97 holds, the length is not Germany's
		"passport" + strings.Repeat(" ", 30) + "X1234567": "", // the token is past 24 characters
		"1123-45-6789":                                    "", // an SSN is not a window of a longer run
		"123-45-67890":                                    "",
		"A1234567890":                                     "",
		"4111 111111 111111":                              "", // a card in groups of six is not four-digit groups
		"DE421234567890123":                               "", // mod-97 holds, and Germany's IBAN is longer than this
		"DE89370400440532013000X":                         "", // an IBAN inside a longer word
		"passport 20190402":                               "", // a date run together
	} {
		got := shapesOf(text)
		if want == "" && len(got) > 0 || want != "" && !slices.Contains(got, want) {
			t.Errorf("%q has shapes %q, want %q", text, got, want)
		}
	}
	if got := layers("dGVzdA"); len(got) != 1 {
		t.Errorf("a base64 word of 6 characters was decoded: %q", got)
	}
}
