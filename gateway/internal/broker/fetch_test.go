package broker

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/egress"
)

// allow is a rule chain that permits everything, for the cases that are about the DIAL
// rather than about the rules.
func allow(string) error { return nil }

// publicOnly is the address check with loopback taken out of it, and it is the only way the
// HAPPY path can be driven at all: a test server binds loopback, which the real check
// refuses, so a fetch of one would be measuring the refusal rather than the fetch.
//
// It reaches an UNEXPORTED field, which is the point — `internal/server` cannot name it, so
// nothing in production can relax the check however it is spelled. Every refusal above uses
// the real function.
func publicOnly(ip net.IP) error {
	if ip.IsLoopback() {
		return nil
	}
	return egress.ForbiddenAddress(ip)
}

// A HOST ON THE ALLOWLIST THAT RESOLVES TO LOOPBACK IS REFUSED AT THE SOCKET.
//
// This is the case the allowlist structurally cannot catch: it admits a NAME, and a name is
// whatever DNS says it is at the moment of the call. An allowlisted host answering 127.0.0.1
// reaches this machine's own services — the gateway itself, hostd with the owner's Google
// token, whatever else is bound to loopback — and every rule upstream has already said yes,
// because the string it was shown was the allowlisted one.
func TestALoopbackAddressIsRefusedEvenWhenTheHostIsAllowed(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Error("the fetch reached a loopback service; the dial was not checked")
		w.WriteHeader(http.StatusOK)
	}))
	defer server.Close()

	// `allow` says every rule passed. The refusal below therefore comes from the dialer and
	// from nothing else, which is the property this test is about.
	_, err := testFetch(context.Background(), FetchRequest{URL: server.URL, Decide: allow})
	if err == nil {
		t.Fatal("a fetch of a loopback address succeeded with every rule permitting it")
	}
	if !strings.Contains(err.Error(), "loopback") {
		t.Errorf("the refusal does not say it was about the address: %v", err)
	}
}

// Every private range, by the address the name resolves to.
func TestAnAddressThisGatewayWillNotReachIsNamed(t *testing.T) {
	for _, tc := range []struct{ ip, why string }{
		{"127.0.0.1", "loopback"},
		{"::1", "loopback"},
		{"::ffff:127.0.0.1", "loopback"},
		{"10.1.2.3", "private"},
		{"172.16.0.5", "private"},
		{"10.123.0.1", "private"},
		{"::ffff:10.123.0.1", "private"},
		{"fd00::1", "private"},
		{"169.254.169.254", "link-local"},
		{"fe80::1", "link-local"},
		{"239.1.2.3", "multicast"},
		{"100.64.0.1", "carrier-grade"},
		{"0.0.0.0", "unspecified"},
		{"224.0.0.1", "multicast"},
	} {
		t.Run(tc.ip, func(t *testing.T) {
			err := egress.ForbiddenAddress(net.ParseIP(tc.ip))
			if err == nil {
				t.Fatalf("%s is permitted; the allowlist admits a NAME, and a name "+
					"resolving here is not the host it admitted", tc.ip)
			}
			if !strings.Contains(err.Error(), tc.why) {
				t.Errorf("the refusal for %s does not say why: %v", tc.ip, err)
			}
		})
	}
	// The cost side. A public address is not refused, or this is a fetcher that fetches
	// nothing and the test above would pass for the wrong reason.
	for _, ok := range []string{"93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"} {
		if err := egress.ForbiddenAddress(net.ParseIP(ok)); err != nil {
			t.Errorf("%s is refused, and it is an ordinary public address: %v", ok, err)
		}
	}
}

// A REDIRECT IS A DESTINATION, AND IT IS DECIDED LIKE THE FIRST ONE.
//
// A permission for one URL is not a permission for wherever it points, and a redirect is the
// cheapest way to turn an allowlisted host into an unallowlisted one: the first hop passes
// every rule, and the bytes come from somewhere nothing was asked about.
func TestARedirectToSomewhereTheRulesRefuseIsNotFollowed(t *testing.T) {
	var elsewhere *httptest.Server
	elsewhere = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Error("the fetch followed a redirect to a destination the rules refused")
		fmt.Fprint(w, "secret")
	}))
	defer elsewhere.Close()

	first := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, elsewhere.URL+"/elsewhere", http.StatusFound)
	}))
	defer first.Close()

	asked := 0
	_, err := testFetch(context.Background(), FetchRequest{
		URL: first.URL, forbid: publicOnly,
		Decide: func(url string) error {
			asked++
			if strings.Contains(url, "/elsewhere") {
				return errors.New("this host is not on the allowlist")
			}
			return nil
		},
	})
	if err == nil {
		t.Fatal("a redirect to a refused destination was followed")
	}
	if asked < 2 {
		t.Errorf("the rule chain was asked %d time(s); every hop is a destination and has "+
			"to be decided, not just the one the caller named", asked)
	}
}

// THE SECOND WALL: a url carrying a login before the host name is refused by this
// package itself, ahead of `r.Decide` — `Decide: allow` here permits everything, so any
// refusal below is this function's own check and not the rule chain's. `net/http` reads
// `url.User` and would send it on as an `Authorization` header; the point of this wall is
// that nothing here ever builds that request in the first place.
func TestAUrlCarryingALoginIsRefusedBeforeAnyDial(t *testing.T) {
	requests := 0
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests++
		fmt.Fprint(w, "should never be read")
	}))
	defer server.Close()

	withLogin := strings.Replace(server.URL, "://", "://secret:token@", 1)
	_, err := testFetch(context.Background(), FetchRequest{
		URL: withLogin, Decide: allow, forbid: publicOnly,
	})
	if err == nil {
		t.Fatal("a url carrying a login before the host name was fetched")
	}
	if strings.Contains(err.Error(), "secret") || strings.Contains(err.Error(), "token") {
		t.Errorf("the refusal repeats the login it refused: %v", err)
	}
	if requests != 0 {
		t.Errorf("the server saw %d request(s); a url carrying a login must be refused "+
			"before any network access, not merely have its response discarded", requests)
	}
}

// A URL THAT DOES NOT PARSE IS NEVER REPEATED. Both walls above read the login out of a
// parsed url, so a malformed one carrying a login ("notaport" is not a port) skips them,
// `Decide: allow` lets it through, and `http.NewRequest` fails with a `*url.Error` holding
// the raw string. `redactLogin` cannot scrub what it cannot parse, so it must not repeat it.
//
// The control is the same error with a url that DOES parse: the login goes and the host
// stays, so a redactor that blanked every error would not pass this test.
func TestAnUnparseableUrlCarryingALoginIsNeverEchoedInTheError(t *testing.T) {
	malformed := "https://user:pw@127.0.0.1:notaport/x"
	_, err := testFetch(context.Background(), FetchRequest{URL: malformed, Decide: allow})
	if err == nil {
		t.Fatal("a url with an unparseable port was fetched")
	}
	if !strings.Contains(err.Error(), "could not be turned into a request") {
		t.Fatalf("the refusal came from somewhere other than building the request: %v", err)
	}
	if strings.Contains(err.Error(), "user:pw") || strings.Contains(err.Error(), ":pw@") {
		t.Errorf("the error repeats the login in a url that did not parse: %v", err)
	}

	parses := redactLogin(&url.Error{Op: "Get", URL: "https://user:pw@example.com/x",
		Err: errors.New("dial refused")})
	if strings.Contains(parses.Error(), "user:pw") || !strings.Contains(parses.Error(), "example.com") {
		t.Errorf("a url that parses should keep its host and lose its login, got: %v", parses)
	}
}

// THE SAME WALL ON A REDIRECT HOP. `CheckRedirect` already re-runs `r.Decide` for every
// hop, which would catch this too — this checks the second, independent guard inside this
// package that does not depend on the rule chain having agreed to refuse it.
func TestARedirectToALoginCarryingUrlIsRefused(t *testing.T) {
	requestsB := 0
	serverB := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requestsB++
		fmt.Fprint(w, "should never be read")
	}))
	defer serverB.Close()

	redirectTarget := strings.Replace(serverB.URL, "://", "://secret@", 1) + "/x"
	serverA := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, redirectTarget, http.StatusFound)
	}))
	defer serverA.Close()

	_, err := testFetch(context.Background(), FetchRequest{
		URL: serverA.URL, Decide: allow, forbid: publicOnly,
	})
	if err == nil {
		t.Fatal("a redirect to a url carrying a login before the host name was followed")
	}
	if strings.Contains(err.Error(), "secret") {
		t.Errorf("the refusal repeats the login it refused: %v", err)
	}
	if requestsB != 0 {
		t.Errorf("server B saw %d request(s); a redirect to a login-carrying url must be "+
			"refused before it is followed", requestsB)
	}
}

// A fetch that reaches an ordinary page comes back with it, or the refusals above prove
// nothing — a fetcher that fetches nothing passes every one of them.
func TestAnOrdinaryPageComesBack(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.Header().Set("Set-Cookie", "session=should-not-travel")
		fmt.Fprint(w, "the page")
	}))
	defer server.Close()

	result, err := testFetch(context.Background(), FetchRequest{
		URL: server.URL, Decide: allow, forbid: publicOnly,
	})
	if err != nil {
		t.Fatalf("an ordinary page was not fetched: %v", err)
	}
	if result.Status != http.StatusOK || result.Body != "the page" {
		t.Errorf("status=%d body=%q, want 200 and the page's own text",
			result.Status, result.Body)
	}
	if result.ContentType == "" {
		t.Error("the content type did not come back, and it is what a caller acts on")
	}
	// ONLY THE ALLOWLISTED HEADERS TRAVEL. A response header is attacker-controlled text
	// that ends up in a model's context, and carrying `Set-Cookie` would make this gateway a
	// place a host can store state that the next fetch presents.
	for name := range result.Headers {
		if strings.EqualFold(name, "Set-Cookie") {
			t.Errorf("a Set-Cookie header came back: %v", result.Headers)
		}
	}
}

// THE BODY IS CAPPED, AND THE CALLER IS TOLD IT IS A PREFIX.
func TestALongResponseIsCappedAndSaysSo(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, strings.Repeat("x", 50_000))
	}))
	defer server.Close()

	result, err := testFetch(context.Background(), FetchRequest{
		URL: server.URL, Decide: allow, Limits: Limits{MaxBody: 100}, forbid: publicOnly,
	})
	if err != nil {
		t.Fatalf("fetching: %v", err)
	}
	if len(result.Body) != 100 {
		t.Errorf("kept %d bytes, want 100", len(result.Body))
	}
	if result.Dropped != 49_900 {
		t.Errorf("dropped = %d, want 49900. A body presented as the whole when it is a "+
			"prefix is a body a reader draws a conclusion from.", result.Dropped)
	}
}

// THIS ARM CARRIES NOTHING OUT, and it refuses to be asked to.
func TestThisArmPerformsReadsAndNothingElse(t *testing.T) {
	for _, method := range []string{http.MethodPost, http.MethodPut, http.MethodDelete,
		http.MethodPatch} {
		if _, err := testFetch(context.Background(), FetchRequest{
			URL: "https://example.com/x", Method: method, Decide: allow,
		}); !errors.Is(err, ErrNotAFetch) {
			t.Errorf("a %s was accepted by the read arm: %v", method, err)
		}
	}
	// And a fetch nobody decided is not one this package makes.
	if _, err := testFetch(context.Background(), FetchRequest{URL: "https://example.com/x"}); err == nil {
		t.Error("a fetch with no rule chain to ask was performed")
	}
}

// THE REQUEST CARRIES NOTHING OF THIS MACHINE'S.
func TestTheRequestCarriesNoCookieNoAuthorizationAndNoQuery(t *testing.T) {
	var seen *http.Request
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen = r.Clone(context.Background())
		fmt.Fprint(w, "ok")
	}))
	defer server.Close()

	if _, err := testFetch(context.Background(), FetchRequest{
		URL: server.URL + "/page", Decide: allow, forbid: publicOnly,
	}); err != nil {
		t.Fatalf("fetching: %v", err)
	}
	if seen == nil {
		t.Fatal("the server saw no request")
	}
	if got := seen.Header.Get("Cookie"); got != "" {
		t.Errorf("a cookie travelled: %q", got)
	}
	if got := seen.Header.Get("Authorization"); got != "" {
		t.Errorf("an Authorization header travelled: %q", got)
	}
	if seen.URL.RawQuery != "" {
		t.Errorf("a query string travelled: %q", seen.URL.RawQuery)
	}
	if seen.ContentLength > 0 {
		t.Errorf("a request body travelled: %d bytes", seen.ContentLength)
	}
}

// THE PROXY ENVIRONMENT IS NOT READ.
//
// `http.Transport`'s zero value is `ProxyFromEnvironment`, so without naming `Proxy: nil` an
// environment variable is a destination no rule reads and no audit row records — and it is
// set on developer machines and in CI as a matter of course.
func TestAProxyNamedByTheEnvironmentIsIgnored(t *testing.T) {
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("the fetch went through the proxy named by the environment: %s", r.URL)
		w.WriteHeader(http.StatusOK)
	}))
	defer proxy.Close()
	t.Setenv("HTTP_PROXY", proxy.URL)
	t.Setenv("HTTPS_PROXY", proxy.URL)
	t.Setenv("ALL_PROXY", proxy.URL)

	target := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "direct")
	}))
	defer target.Close()

	result, err := testFetch(context.Background(), FetchRequest{
		URL: target.URL, Decide: allow, forbid: publicOnly,
	})
	if err != nil {
		t.Fatalf("fetching: %v", err)
	}
	if result.Body != "direct" {
		t.Errorf("body = %q; the answer did not come from the host that was decided", result.Body)
	}
}

// THE DECLARED PROXY IS THE ONE THAT IS USED, and it is dialled as an address of ours: the
// pinned dial refuses a private answer, and the proxy's own address is one.
func TestAFetchGoesThroughTheProxyTheDeploymentDeclared(t *testing.T) {
	var asked string
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		asked = r.URL.String()
		fmt.Fprint(w, "via the proxy")
	}))
	defer proxy.Close()
	t.Setenv(egress.ProxyEnv, proxy.URL)

	result, err := testFetch(context.Background(), FetchRequest{
		URL: "http://allowed.example/page", Decide: allow, forbid: egress.ForbiddenAddress,
	})
	if err != nil {
		t.Fatalf("fetching: %v", err)
	}
	if result.Body != "via the proxy" || asked != "http://allowed.example/page" {
		t.Errorf("body %q, the proxy was asked for %q", result.Body, asked)
	}
}

// TestAnEndlessBodyStopsAtTheCapRatherThanTheClock drives the case the finite-body test
// cannot: a host that never stops writing.
//
// `capped` accepts every byte and reports neither an error nor a short write, so nothing in
// the copy itself can end it — the body has to be bounded before it reaches one. Without that
// bound the only thing that ends this fetch is the 20-second deadline, and the gateway spends
// all of it reading bytes it has already decided to throw away.
func TestAnEndlessBodyStopsAtTheCapRatherThanTheClock(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		chunk := []byte(strings.Repeat("x", 64_000))
		for {
			select {
			case <-r.Context().Done():
				return
			default:
			}
			if _, err := w.Write(chunk); err != nil {
				return
			}
			if flusher, ok := w.(http.Flusher); ok {
				flusher.Flush()
			}
		}
	}))
	defer server.Close()

	started := time.Now()
	result, err := testFetch(context.Background(), FetchRequest{
		URL: server.URL, Decide: allow, Limits: Limits{MaxBody: 100}, forbid: publicOnly,
	})
	elapsed := time.Since(started)
	if err != nil {
		t.Fatalf("fetching: %v", err)
	}

	if elapsed > 5*time.Second {
		t.Errorf("the fetch took %s. A body with no end should cost a bounded read, not the "+
			"whole %s deadline spent on bytes that were never going to be kept.",
			elapsed.Round(time.Millisecond), testTimeout)
	}
	if result.TimedOut {
		t.Error("this came back as a timeout. Nothing about this exchange was slow — the " +
			"host answered at once and kept answering, and reporting it as a timeout tells " +
			"a caller to retry something that will do the same again.")
	}
	if len(result.Body) != 100 {
		t.Errorf("kept %d bytes, want 100", len(result.Body))
	}
	if result.Dropped == 0 {
		t.Error("dropped = 0. The body above is a prefix, and a caller that is not told so " +
			"draws a conclusion from a fragment.")
	}
}

// THE SEARCH PERFORMER: both DuckDuckGo page shapes, the redirect wrapper unwrapped, a
// snippet paired with its own result, and a refusal that is a sentence rather than nothing.

const htmlShape = `<div class="result"><h2 class="result__title">
<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fweather&amp;rut=abc">Weather <b>in</b> Town</a></h2>
<a class="result__snippet" href="//duckduckgo.com/l/?uddg=x">Rain &amp; wind, <b>today</b>.</a></div>
<div class="result"><h2 class="result__title">
<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.net%2F">No snippet here</a></h2></div>
<div class="result"><a rel="nofollow" class="result__a" href="https://duckduckgo.com/y.js?ad=1">An ad</a></div>`

const liteShape = `<tr><td><a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&amp;rut=1" class='result-link'>Lite result</a></td></tr>
<tr><td>&nbsp;</td><td class='result-snippet'>
  The lite <b>snippet</b>.
</td></tr>`

func TestASearchPageBecomesTitleURLSnippetLines(t *testing.T) {
	lines, refused, outcome := ReadResultPage(200, htmlShape, testShape)
	if refused != "" {
		t.Fatalf("a page with results was read as a refusal: %q", refused)
	}
	if outcome != OutcomeOK {
		t.Errorf("a page with results was classified %q, want %q", outcome, OutcomeOK)
	}
	want := []string{
		"Weather in Town · https://example.org/weather · Rain & wind, today.",
		"No snippet here · https://example.net/",
	}
	if strings.Join(lines, "\n") != strings.Join(want, "\n") {
		t.Errorf("the html shape read as\n%s\nwant\n%s", strings.Join(lines, "\n"),
			strings.Join(want, "\n"))
	}
	lite, _, liteOutcome := ReadResultPage(200, liteShape, testShape)
	if len(lite) != 1 || lite[0] != "Lite result · https://example.com/a · The lite snippet." {
		t.Errorf("the lite shape read as %q", lite)
	}
	if liteOutcome != OutcomeOK {
		t.Errorf("the lite shape was classified %q, want %q", liteOutcome, OutcomeOK)
	}
}

func TestARefusedOrEmptySearchSaysSoInItsOwnWords(t *testing.T) {
	_, refused, anomalyOutcome := ReadResultPage(202, `<div class="anomaly-modal__title">`, testShape)
	if refused != "the search engine refused (HTTP 202, anomaly page); nothing was found, "+
		"so say so rather than guess" {
		t.Errorf("an anomaly page read as %q", refused)
	}
	if anomalyOutcome != OutcomeAnomaly {
		t.Errorf("an anomaly page was classified %q, want %q", anomalyOutcome, OutcomeAnomaly)
	}
	if _, empty, emptyOutcome := ReadResultPage(200, "<html>nothing</html>", testShape); empty != "no results for that query" {
		t.Errorf("an empty page read as %q", empty)
	} else if emptyOutcome != OutcomeEmpty {
		t.Errorf("an empty page was classified %q, want %q", emptyOutcome, OutcomeEmpty)
	}
	// "anomaly" in a snippet is a result, not the anomaly page.
	lines, refused, outcome := ReadResultPage(200, strings.ReplaceAll(htmlShape, "Rain", "anomaly"), testShape)
	if refused != "" || len(lines) != 2 {
		t.Errorf("a result mentioning anomalies read as a refusal: %q %q", lines, refused)
	}
	if outcome != OutcomeOK {
		t.Errorf("a result mentioning anomalies was classified %q, want %q", outcome, OutcomeOK)
	}
}

// TestASearchThatRefusesWithoutMarkersIsNotCountedAsAnAnomaly is the fifth cell the table
// above does not cover: an ordinary HTTP failure — a 500, a dead upstream — carries none of
// DuckDuckGo's own markers, and folding it into OutcomeAnomaly would make the tripwire (the
// rate a genuine bot-detection wave is measured by) rise on a network blip it has nothing to
// do with.
func TestASearchThatRefusesWithoutMarkersIsNotCountedAsAnAnomaly(t *testing.T) {
	_, refused, outcome := ReadResultPage(500, "<html>internal server error</html>", testShape)
	if outcome != OutcomeRefused {
		t.Errorf("a plain HTTP failure was classified %q, want %q", outcome, OutcomeRefused)
	}
	if strings.Contains(refused, "anomaly") {
		t.Errorf("a plain HTTP failure's sentence mentioned an anomaly: %q", refused)
	}
}

// TestAPageCarryingDDGsMarkersIsAnomalyEvenAlongsideRealResults is the sixth cell: DuckDuckGo
// pushing back is the fact the tripwire measures, and it can share a page with parsed
// results — a 200 that carries `anomaly-modal` (or the bot sentence) AND three real result
// anchors. The text a model reads is unchanged (the results are still returned, `refused`
// stays empty), but the row's own outcome — and only that — has to say `anomaly`, at any
// result count, or the tripwire never sees DuckDuckGo pushing back on a query that still
// happens to have parsed a result.
func TestAPageCarryingDDGsMarkersIsAnomalyEvenAlongsideRealResults(t *testing.T) {
	body := `<div class="anomaly-modal__title">Unfortunately, bots use DuckDuckGo too.</div>` +
		htmlShape +
		`<div class="result"><h2 class="result__title">` +
		`<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=` +
		`https%3A%2F%2Fexample.com%2Fthird">Third result</a></h2></div>`
	lines, refused, outcome := ReadResultPage(200, body, testShape)
	if len(lines) != 3 {
		t.Fatalf("expected 3 parsed results, got %d: %q", len(lines), lines)
	}
	if refused != "" {
		t.Errorf("the model-facing text changed on a marked page that still has results: %q",
			refused)
	}
	if outcome != OutcomeAnomaly {
		t.Errorf("a page carrying DDG's own markers alongside %d real results was classified "+
			"%q, want %q — the tripwire is about DuckDuckGo pushing back, results or not",
			len(lines), outcome, OutcomeAnomaly)
	}
}

func TestASearchSendsItsQueryWithABrowserAgentAndStaysOnItsHost(t *testing.T) {
	var gotPath, gotQuery, gotAgent string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/elsewhere" {
			t.Error("the search followed a redirect off its host")
		}
		gotPath, gotQuery, gotAgent = r.URL.Path, r.URL.Query().Get("q"), r.UserAgent()
		_, _ = w.Write([]byte(htmlShape))
	}))
	defer server.Close()

	got, err := testSearch(context.Background(), SearchRequest{Base: server.URL,
		Query: "weather & wind", forbid: publicOnly})
	if err != nil {
		t.Fatalf("the search failed: %v", err)
	}
	if gotPath != "/html/" || gotQuery != "weather & wind" {
		t.Errorf("the request was %s?q=%q", gotPath, gotQuery)
	}
	if !strings.HasPrefix(gotAgent, "Mozilla/5.0") {
		t.Errorf("the user agent was %q; DuckDuckGo refuses a bare client", gotAgent)
	}
	if len(got.Lines) != 2 || got.Refused != "" {
		t.Errorf("the result was %+v", got)
	}

	bounce := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "http://localhost.invalid/elsewhere", http.StatusFound)
	}))
	defer bounce.Close()
	if _, err := testSearch(context.Background(), SearchRequest{Base: bounce.URL, Query: "q",
		forbid: publicOnly}); err == nil || !strings.Contains(err.Error(), "not the search host") {
		t.Errorf("a redirect off the search host was not refused: %v", err)
	}
}

// A SEARCH THAT NEVER FINISHES IS COUNTED AS REFUSED EVEN WHEN IT ALREADY SENT REAL RESULTS.
// The host here answers 200 and flushes a full result page, then stalls with the connection
// open — a `Content-Length`-less body never closes on its own, so `Fetch`'s deadline, not the
// host, ends the read. That leaves `fetched.Status` at 200 and `fetched.Body` already holding
// parseable results by the time `Search` sees `TimedOut`: without the `if fetched.TimedOut`
// short-circuit in search.go, `ReadResultPage` would read that 200 and that body and call it
// `OutcomeOK`, not refused. This is the case that branch exists for.
func TestASearchThatOutrunsItsTimeoutIsRefusedEvenWithAPartialPage(t *testing.T) {
	unblock := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(htmlShape))
		if flusher, ok := w.(http.Flusher); ok {
			flusher.Flush()
		}
		<-unblock // held open past the search's own timeout; no Content-Length ends it early
	}))
	defer server.Close()
	defer close(unblock)

	got, err := testSearch(context.Background(), SearchRequest{Base: server.URL, Query: "q",
		Timeout: 20 * time.Millisecond, forbid: publicOnly})
	if err != nil {
		t.Fatalf("a timed-out search returned an error rather than a counted refusal: %v", err)
	}
	if !got.TimedOut {
		t.Error("TimedOut = false for a host that never closed its response inside the timeout")
	}
	if got.Outcome != OutcomeRefused {
		t.Errorf("outcome = %q, want %q — a timeout must count as a refusal even when real "+
			"results already rode the wire", got.Outcome, OutcomeRefused)
	}
	if len(got.Lines) != 0 {
		t.Errorf("a timed-out search still returned %d parsed lines", len(got.Lines))
	}
}

// A 429 THAT SAYS WHEN IS WAITED OUT ONCE, and only when it is soon: the host's answer after that is the result, said as it is.
func TestATooManyRequestsIsRetriedOnceAfterItsRetryAfter(t *testing.T) {
	for _, tc := range []struct {
		name, after   string
		answers       []int
		status, calls int
		timeout       time.Duration
	}{
		{"soon, then the page", "0", []int{429, 200}, 200, 2, 0},
		{"soon, twice", "0", []int{429, 429, 200}, 429, 2, 0},
		{"past the cap", "30", []int{429, 200}, 429, 1, 0},
		{"no Retry-After", "", []int{429, 200}, 429, 1, 0},
		{"no room left for the retry itself", "1", []int{429, 200}, 429, 1, 2 * time.Second},
	} {
		t.Run(tc.name, func(t *testing.T) {
			calls := 0
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				status := tc.answers[calls]
				calls++
				if status == http.StatusTooManyRequests && tc.after != "" {
					w.Header().Set("Retry-After", tc.after)
				}
				w.WriteHeader(status)
				fmt.Fprint(w, "said")
			}))
			defer server.Close()
			result, err := testFetch(context.Background(), FetchRequest{URL: server.URL, Decide: allow, forbid: publicOnly, Timeout: tc.timeout})
			if err != nil {
				t.Fatalf("the fetch failed: %v", err)
			}
			if result.Status != tc.status || calls != tc.calls {
				t.Errorf("status=%d after %d calls, want %d after %d", result.Status, calls, tc.status, tc.calls)
			}
		})
	}
}
