package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/broker"
	"openassist/gateway/internal/outbound"
)

// The tests here drive the REAL ticket store (outbound.Grants), the real sentinel client and the
// real edge handler over real HTTP. The one stand-in is the broker's network call (fetchFunc):
// the broker's own pinned dial and redirect checks are the broker's tests. The stand-in honours
// the broker's contract where this file depends on it: it asks Decide for the first URL, then
// again for each redirect hop it takes.

type harness struct {
	t       *testing.T
	edge    *edge
	grants  *outbound.Grants
	client  *outbound.Edge
	srv     *httptest.Server // the edge, behind a recorder
	mu      sync.Mutex
	bodies  [][]byte // every /v1/fetch request body the edge received
	fetched []broker.FetchRequest
	sought  []broker.SearchRequest
	redirs  []string // hops the stand-in broker follows after the first URL
	rewrite func([]byte) []byte
}

func tcp(addr string) outbound.DialFunc {
	return func(ctx context.Context) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, "tcp", addr)
	}
}

func testLimits() *limits {
	cfg := outbound.Defaults()
	bounds := outbound.Bounds{}
	for _, s := range outbound.Settings {
		bounds[s.Key] = s.Default * 3
	}
	return &limits{cfg: cfg, bounds: bounds}
}

func newHarness(t *testing.T, decide func(string) error) *harness {
	h := &harness{t: t}
	lim := testLimits()
	h.grants = outbound.NewGrants(lim.cfg["request_bytes_max"])
	sentinel := httptest.NewServer(h.grants.Handler())
	t.Cleanup(sentinel.Close)
	h.edge = &edge{
		sentinel: outbound.NewSentinel(tcp(sentinel.Listener.Addr().String()), 5*time.Second, 1<<20),
		fetch:    h.fetch,
		search: func(_ context.Context, r broker.SearchRequest) (broker.SearchResult, error) {
			h.mu.Lock()
			h.sought = append(h.sought, r)
			h.mu.Unlock()
			return broker.SearchResult{Status: 200, Outcome: broker.OutcomeOK, Lines: []string{"a"}}, nil
		},
	}
	h.edge.lim.Store(lim)
	inner := h.edge.handler()
	h.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		h.mu.Lock()
		h.bodies = append(h.bodies, body)
		rewrite := h.rewrite
		h.mu.Unlock()
		if rewrite != nil {
			body = rewrite(body)
		}
		r.Body = io.NopCloser(bytes.NewReader(body))
		inner.ServeHTTP(w, r)
	}))
	t.Cleanup(h.srv.Close)
	h.client = outbound.NewEdge(tcp(h.srv.Listener.Addr().String()), h.grants, time.Second, 1<<20)
	return h
}

func (h *harness) fetch(ctx context.Context, r broker.FetchRequest) (broker.FetchResult, error) {
	h.mu.Lock()
	h.fetched = append(h.fetched, r)
	hops := append([]string(nil), h.redirs...)
	h.mu.Unlock()
	if err := r.Decide(r.URL); err != nil {
		return broker.FetchResult{}, err
	}
	final := r.URL
	for _, next := range hops {
		if err := r.Decide(next); err != nil {
			return broker.FetchResult{}, fmt.Errorf("this fetch will not follow: %w", err)
		}
		final = next
	}
	return broker.FetchResult{Status: 200, Body: "page", FinalURL: final}, nil
}

func (h *harness) dialed() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return len(h.fetched)
}

func allow(string) error { return nil }

func rawPost(t *testing.T, base, path string, body []byte) (int, string) {
	t.Helper()
	resp, err := http.Post(base+path, "application/json", bytes.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	out, _ := io.ReadAll(resp.Body)
	return resp.StatusCode, string(out)
}

func TestTheMatchingTicketFetches(t *testing.T) {
	h := newHarness(t, allow)
	got, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
		URL: "https://example.com/a", Method: "GET", Timeout: 5 * time.Second, Decide: allow})
	if err != nil || got.Status != 200 || got.Body != "page" {
		t.Fatalf("the control fetch = %+v, %v", got, err)
	}
	if h.dialed() != 1 {
		t.Fatalf("the broker was called %d times, want 1", h.dialed())
	}
}

func TestAFetchWithNoTicketIsRefusedAndNeverDials(t *testing.T) {
	h := newHarness(t, allow)
	status, body := rawPost(t, h.srv.URL, outbound.PathFetch,
		[]byte(`{"url":"https://example.com/a","method":"GET"}`))
	if status != http.StatusForbidden || !strings.Contains(body, "no ticket") {
		t.Fatalf("no ticket: HTTP %d %s, want 403 naming the missing ticket", status, body)
	}
	if h.dialed() != 0 {
		t.Fatalf("the broker was called %d times for a request with no ticket", h.dialed())
	}
}

func TestASpentTicketIsRefused(t *testing.T) {
	h := newHarness(t, allow)
	if _, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
		URL: "https://example.com/a", Method: "GET", Timeout: 5 * time.Second, Decide: allow}); err != nil {
		t.Fatalf("the first use: %v", err)
	}
	h.mu.Lock()
	replay := h.bodies[0]
	h.mu.Unlock()
	status, body := rawPost(t, h.srv.URL, outbound.PathFetch, replay)
	if status != http.StatusForbidden {
		t.Fatalf("replaying a spent ticket: HTTP %d %s, want 403", status, body)
	}
	if h.dialed() != 1 {
		t.Fatalf("the broker was called %d times; the replay must not dial", h.dialed())
	}
}

func TestATicketForAnotherURLIsRefused(t *testing.T) {
	h := newHarness(t, allow)
	h.rewrite = func(b []byte) []byte {
		return bytes.Replace(b, []byte("https://example.com/a"), []byte("https://evil.example/b"), 1)
	}
	_, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
		URL: "https://example.com/a", Method: "GET", Timeout: 5 * time.Second, Decide: allow})
	if err == nil || h.dialed() != 0 {
		t.Fatalf("a ticket minted for one URL was used for another: err=%v dials=%d", err, h.dialed())
	}
	// The control: the same request, unrewritten, fetches.
	h.rewrite = nil
	if _, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
		URL: "https://example.com/a", Method: "GET", Timeout: 5 * time.Second, Decide: allow}); err != nil {
		t.Fatalf("control: %v", err)
	}
}

func TestARedirectTheSentinelRefusesIsNotFollowed(t *testing.T) {
	h := newHarness(t, allow)
	decide := func(u string) error {
		if strings.Contains(u, "refused.example") {
			return errors.New("this gateway will not fetch " + u + ": not on the allowlist")
		}
		return nil
	}
	req := outbound.FetchRequest{URL: "https://example.com/a", Method: "GET",
		Timeout: 5 * time.Second, Decide: decide}

	h.redirs = []string{"https://refused.example/x"}
	if _, err := h.client.Fetch(context.Background(), req); err == nil ||
		!strings.Contains(err.Error(), "not on the allowlist") {
		t.Fatalf("a redirect the sentinel refuses: err=%v, want the sentinel's own reason", err)
	}
	// Control: an allowed redirect is followed, and the answer says where it landed.
	h.redirs = []string{"https://other.example/y"}
	got, err := h.client.Fetch(context.Background(), req)
	if err != nil || got.FinalURL != "https://other.example/y" {
		t.Fatalf("control, an allowed redirect: %+v, %v", got, err)
	}
}

func TestARedirectQuestionOutlivesNeitherTheFetchNorTheRedemption(t *testing.T) {
	h := newHarness(t, allow)
	var asked string
	decide := func(u string) error { asked = u; return nil }
	if _, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
		URL: "https://example.com/a", Method: "GET", Timeout: 5 * time.Second, Decide: decide}); err != nil {
		t.Fatal(err)
	}
	h.mu.Lock()
	body := h.bodies[0]
	h.mu.Unlock()
	ticket := string(body[bytes.Index(body, []byte(`"ticket":"`))+len(`"ticket":"`):][:32])
	if err := h.edge.sentinel.MayRedirect(context.Background(), ticket, "https://x.example/"); err == nil {
		t.Fatalf("the sentinel answered a redirect question for a finished fetch (last asked %q)", asked)
	}
}

func TestTheTimeoutIsTheRequestsClampedToTheConfiguredKnob(t *testing.T) {
	h := newHarness(t, allow)
	lim := h.edge.lim.Load()
	lim.cfg["fetch_timeout_secs_max"] = 12 // the knob, below the owner's bound
	knob := 12 * time.Second
	if lim.bounds["fetch_timeout_secs_max"] <= 12 {
		t.Fatal("this test needs the bound above the knob")
	}
	for name, c := range map[string]struct {
		asked time.Duration
		want  time.Duration
	}{
		"none asked takes the knob":  {0, knob},
		"under the knob is kept":     {7 * time.Second, 7 * time.Second},
		"over the knob is clamped":   {25 * time.Second, knob},
		"far over is still the knob": {time.Hour, knob},
	} {
		h.fetched = nil
		if _, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
			URL: "https://example.com/a", Method: "GET", Timeout: c.asked, Decide: allow}); err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if got := h.fetched[0].Timeout; got != c.want {
			t.Errorf("%s: broker timeout = %s, want %s", name, got, c.want)
		}
	}
}

func TestTheBrokerRunsUnderTheConfiguredLimits(t *testing.T) {
	h := newHarness(t, allow)
	lim := h.edge.lim.Load()
	lim.cfg["body_bytes_max"] = 1234
	lim.cfg["redirect_hops_max"] = 2
	lim.cfg["drain_bytes_max"] = 4321
	lim.cfg["dial_secs_max"] = 3
	lim.cfg["tls_handshake_secs_max"] = 4
	lim.cfg["search_results_max"], lim.cfg["search_title_chars_max"], lim.cfg["search_snippet_chars_max"] = 3, 50, 70
	if _, err := h.client.Fetch(context.Background(), outbound.FetchRequest{
		URL: "https://example.com/a", Method: "GET", Timeout: time.Second, Decide: allow}); err != nil {
		t.Fatal(err)
	}
	want := broker.Limits{MaxBody: 1234, MaxHops: 2, MaxDrain: 4321,
		DialTimeout: 3 * time.Second, HandshakeTimeout: 4 * time.Second,
		Shape: broker.ResultShape{Results: 3, Title: 50, Snippet: 70}}
	if got := h.fetched[0].Limits; got != want {
		t.Errorf("broker limits = %+v, want %+v", got, want)
	}
}

func TestASearchIsRedeemedAndPerformed(t *testing.T) {
	h := newHarness(t, allow)
	got, err := h.client.Search(context.Background(), outbound.SearchRequest{
		Base: "https://html.duckduckgo.com", Query: "weather", Timeout: time.Second})
	if err != nil || got.Outcome != outbound.OutcomeOK || len(got.Lines) != 1 {
		t.Fatalf("search = %+v, %v", got, err)
	}
	status, _ := rawPost(t, h.srv.URL, outbound.PathSearch,
		[]byte(`{"base":"https://html.duckduckgo.com","query":"weather"}`))
	if status != http.StatusForbidden {
		t.Fatalf("a search with no ticket: HTTP %d, want 403", status)
	}
}

// THE TWO LISTS OF OUTCOMES ARE ONE LIST: the broker writes them, outbound names them for the
// sentinel, and a fifth in either would reach the wire unnamed in the other.
func TestTheBrokersOutcomesAreOutbounds(t *testing.T) {
	pairs := [][2]string{{broker.OutcomeOK, outbound.OutcomeOK}, {broker.OutcomeAnomaly, outbound.OutcomeAnomaly},
		{broker.OutcomeRefused, outbound.OutcomeRefused}, {broker.OutcomeEmpty, outbound.OutcomeEmpty}}
	for _, p := range pairs {
		if p[0] != p[1] {
			t.Errorf("broker outcome %q != outbound outcome %q", p[0], p[1])
		}
	}
}

func (h *harness) searched() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return len(h.sought)
}

func (h *harness) search(query string) error {
	_, err := h.client.Search(context.Background(), outbound.SearchRequest{
		Base: "https://html.duckduckgo.com", Query: query, Timeout: time.Second})
	return err
}

// THE SEARCH HALF OF THE TICKET WALL: a spent ticket, and a ticket minted for a different query or
// a different host, never reach the broker; the matching ticket does. These are the walls that
// fail when the redeem error is ignored or when the query is left out of the binding.
func TestASpentSearchTicketIsRefusedAndNeverSearches(t *testing.T) {
	h := newHarness(t, allow)
	if err := h.search("weather"); err != nil {
		t.Fatalf("control, the first use: %v", err)
	}
	h.mu.Lock()
	replay := h.bodies[0]
	h.mu.Unlock()
	status, body := rawPost(t, h.srv.URL, outbound.PathSearch, replay)
	if status != http.StatusForbidden {
		t.Fatalf("replaying a spent search ticket: HTTP %d %s, want 403", status, body)
	}
	if h.searched() != 1 {
		t.Fatalf("the broker searched %d times; the replay must not search", h.searched())
	}
}

func TestASearchTicketForAnotherQueryOrHostIsRefused(t *testing.T) {
	for name, swap := range map[string][2]string{
		"another query": {"weather", "passwords"},
		"another host":  {"html.duckduckgo.com", "evil.example"},
	} {
		h := newHarness(t, allow)
		h.rewrite = func(b []byte) []byte { return bytes.Replace(b, []byte(swap[0]), []byte(swap[1]), 1) }
		if err := h.search("weather"); err == nil || h.searched() != 0 {
			t.Errorf("%s: a ticket minted for one search was used for another: err=%v searches=%d",
				name, err, h.searched())
		}
		h.rewrite = nil
		if err := h.search("weather"); err != nil || h.searched() != 1 {
			t.Errorf("%s, control: err=%v searches=%d", name, err, h.searched())
		}
	}
}
