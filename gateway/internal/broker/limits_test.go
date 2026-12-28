package broker

import (
	"bytes"
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

// The limits these tests run under. The package has no defaults, so each test names the numbers
// the edge would have read from configuration; a field a test sets itself is left alone.
const testTimeout = 20 * time.Second

var testLimits = Limits{MaxBody: 200_000, MaxHops: 5, MaxDrain: 2 << 20,
	DialTimeout: 10 * time.Second, HandshakeTimeout: 10 * time.Second}

func fill(l Limits) Limits {
	if l.Shape == (ResultShape{}) {
		l.Shape = testShape
	}
	if l.MaxBody == 0 {
		l.MaxBody = testLimits.MaxBody
	}
	if l.MaxHops == 0 {
		l.MaxHops = testLimits.MaxHops
	}
	if l.MaxDrain == 0 {
		l.MaxDrain = testLimits.MaxDrain
	}
	if l.DialTimeout == 0 {
		l.DialTimeout = testLimits.DialTimeout
	}
	if l.HandshakeTimeout == 0 {
		l.HandshakeTimeout = testLimits.HandshakeTimeout
	}
	return l
}

func testFetch(ctx context.Context, r FetchRequest) (FetchResult, error) {
	if r.Timeout == 0 {
		r.Timeout = testTimeout
	}
	r.Limits = fill(r.Limits)
	return Fetch(ctx, r)
}

func testSearch(ctx context.Context, r SearchRequest) (SearchResult, error) {
	if r.Timeout == 0 {
		r.Timeout = testTimeout
	}
	r.Limits = fill(r.Limits)
	return Search(ctx, r)
}

// A limit nobody configured is a request refused, not served under a number this package made up.
// The control: with every limit set, the same request gets past the limit check and meets the
// next refusal (no rule chain), so the failure above is about the limit and nothing else.
func TestAnUnsetLimitRefusesTheFetchAndNamesIt(t *testing.T) {
	allow := func(string) error { return nil }
	base := func() FetchRequest {
		return FetchRequest{URL: "https://example.com/", Decide: allow, Timeout: testTimeout, Limits: testLimits}
	}
	for name, mutate := range map[string]func(*FetchRequest){
		"Timeout":          func(r *FetchRequest) { r.Timeout = 0 },
		"MaxBody":          func(r *FetchRequest) { r.Limits.MaxBody = 0 },
		"MaxHops":          func(r *FetchRequest) { r.Limits.MaxHops = 0 },
		"MaxDrain":         func(r *FetchRequest) { r.Limits.MaxDrain = 0 },
		"DialTimeout":      func(r *FetchRequest) { r.Limits.DialTimeout = 0 },
		"HandshakeTimeout": func(r *FetchRequest) { r.Limits.HandshakeTimeout = 0 },
	} {
		r := base()
		mutate(&r)
		_, err := Fetch(context.Background(), r)
		if err == nil || !strings.Contains(err.Error(), name) {
			t.Errorf("a fetch with %s unset: err = %v, want a refusal naming it", name, err)
		}
	}
	r := base()
	r.Decide = nil
	if _, err := Fetch(context.Background(), r); err == nil || !strings.Contains(err.Error(), "no rule chain") {
		t.Errorf("control: all limits set should reach the rule-chain check, got %v", err)
	}
}

// THE CONFIGURED LIMITS ARE THE ONES IN FORCE. Each test below fails if its limit goes back to a
// fixed number: the redirect chain (was 5), the drain past the cap (was 2 MiB), the dial timeout
// (was 10 s). Each has a control on the other side of the configured value.

func redirectChain(t *testing.T) *httptest.Server {
	t.Helper()
	var server *httptest.Server
	server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		left, _ := strconv.Atoi(strings.TrimPrefix(r.URL.Path, "/"))
		if left <= 0 {
			w.Write([]byte("end"))
			return
		}
		http.Redirect(w, r, server.URL+"/"+strconv.Itoa(left-1), http.StatusFound)
	}))
	t.Cleanup(server.Close)
	return server
}

func TestTheConfiguredRedirectHopsBoundTheChain(t *testing.T) {
	server := redirectChain(t)
	allow := func(string) error { return nil }
	run := func(hops, chain int) error {
		_, err := testFetch(context.Background(), FetchRequest{URL: server.URL + "/" + strconv.Itoa(chain),
			Decide: allow, Limits: Limits{MaxHops: hops}, forbid: publicOnly})
		return err
	}
	if err := run(2, 3); err == nil || !strings.Contains(err.Error(), "redirected more than 2 times") {
		t.Errorf("MaxHops 2 over a 3-redirect chain: %v, want the configured bound named", err)
	}
	if err := run(8, 7); err != nil {
		t.Errorf("MaxHops 8 over a 7-redirect chain: %v, want it followed (a fixed 5 would refuse)", err)
	}
}

func TestTheConfiguredDrainBoundsTheCountOfDroppedBytes(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write(bytes.Repeat([]byte("x"), 10_000))
	}))
	defer server.Close()
	allow := func(string) error { return nil }
	run := func(drain int) FetchResult {
		got, err := testFetch(context.Background(), FetchRequest{URL: server.URL, Decide: allow,
			Limits: Limits{MaxBody: 100, MaxDrain: drain}, forbid: publicOnly})
		if err != nil {
			t.Fatal(err)
		}
		return got
	}
	if got := run(400); got.Dropped != 400 {
		t.Errorf("MaxDrain 400: dropped %d, want the read to stop at the configured 400 past the cap", got.Dropped)
	}
	if got := run(50_000); got.Dropped != 9_900 {
		t.Errorf("control, MaxDrain over the body: dropped %d, want the exact 9900", got.Dropped)
	}
}

func TestTheConfiguredDialTimeoutIsTheDialersOwn(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {}))
	defer server.Close()
	var seen []time.Duration
	onDial = func(d *net.Dialer) { seen = append(seen, d.Timeout) }
	defer func() { onDial = func(*net.Dialer) {} }()
	allow := func(string) error { return nil }
	for _, want := range []time.Duration{3 * time.Second, 7 * time.Second} {
		seen = nil
		if _, err := testFetch(context.Background(), FetchRequest{URL: server.URL, Decide: allow,
			Limits: Limits{DialTimeout: want}, forbid: publicOnly}); err != nil {
			t.Fatal(err)
		}
		if len(seen) == 0 || seen[0] != want {
			t.Errorf("dialer timeouts %v, want the configured %s", seen, want)
		}
	}
}
