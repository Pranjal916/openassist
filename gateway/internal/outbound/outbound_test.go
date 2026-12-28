package outbound_test

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/outbound/outboundtest"
)

// journeyPrivateHostEnv mirrors egress.JourneyPrivateHostEnv's name; kept as a local string so
// this test does not need internal/outbound to import internal/egress just to read one env var.
const journeyPrivateHostEnv = "OPENASSIST_JOURNEY_PRIVATE_HOST"

// TestInProcessFetchGoesThroughTheRealSafetyBoundary is this seam's contract test for Fetch,
// run against both implementations. The journey's private-host allowance is off in this
// process (OPENASSIST_JOURNEY_PRIVATE_HOST unset), so an httptest.Server's loopback address
// is refused by egress.ForbiddenAddress regardless — proving InProcess really is
// broker.Fetch's own pipeline rather than a copy of its rules that might drift from it.
func TestInProcessFetchGoesThroughTheRealSafetyBoundary(t *testing.T) {
	if h := strings.TrimSpace(os.Getenv(journeyPrivateHostEnv)); h != "" {
		t.Fatalf("this test needs the journey private-host allowance off, got %q", h)
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte("hello"))
	}))
	defer server.Close()

	req := outbound.FetchRequest{
		URL: server.URL, Method: "GET", Timeout: 5 * time.Second,
		Decide: func(string) error { return nil },
	}

	var real outbound.Outbound = outboundtest.InProcessFrom(outbound.Defaults())
	if _, err := real.Fetch(context.Background(), req); err == nil ||
		!strings.Contains(err.Error(), "loopback") {
		t.Fatalf("InProcess.Fetch against a loopback test server should be refused at the "+
			"real dial boundary, got err=%v", err)
	}

	fake := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200, Body: "hello"}}
	var fakeOutbound outbound.Outbound = fake
	got, err := fakeOutbound.Fetch(context.Background(), req)
	if err != nil || got.Status != 200 || got.Body != "hello" {
		t.Fatalf("Fake.Fetch = %+v, %v, want the canned result", got, err)
	}
}

// TestFakeStillRefusesWhatDecideRefuses proves the fake is not a bypass of the one property a
// caller may rely on from any Outbound: a Decide that refuses is still refused.
func TestFakeStillRefusesWhatDecideRefuses(t *testing.T) {
	fake := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200}}
	req := outbound.FetchRequest{
		URL: "https://example.com", Method: "GET",
		Decide: func(string) error { return os.ErrPermission },
	}
	if _, err := fake.Fetch(context.Background(), req); err == nil {
		t.Fatal("Fake.Fetch must honor a refusing Decide rather than always answering canned data")
	}
	if len(fake.Requests) != 0 {
		t.Fatalf("a refused request must not be recorded as answered: Requests = %v", fake.Requests)
	}
}

// TestFakeRefusesANilDecideLikeBrokerFetchDoes proves the fake is not laxer than what it
// stands in for: broker.Fetch refuses a request with no rule chain to ask outright, and a
// caller that forgets to set Decide must see the same refusal against the fake, not a silent
// canned success that only breaks once the same code runs for real.
func TestFakeRefusesANilDecideLikeBrokerFetchDoes(t *testing.T) {
	fake := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200}}
	req := outbound.FetchRequest{URL: "https://example.com", Method: "GET"} // Decide left nil
	if _, err := fake.Fetch(context.Background(), req); err == nil {
		t.Fatal("Fake.Fetch must refuse a nil Decide, the same as broker.Fetch")
	}
	if len(fake.Requests) != 0 {
		t.Fatalf("a refused request must not be recorded as answered: Requests = %v", fake.Requests)
	}
}

// TestInProcessSearchDelegatesAndFakeSearchIsCanned is Search's half of the contract test: a
// query InProcess validates (an empty one, same as broker.Search itself) is refused, and the
// fake returns exactly what it was configured with instead of making a request at all.
func TestInProcessSearchDelegatesAndFakeSearchIsCanned(t *testing.T) {
	var real outbound.Outbound = outboundtest.InProcessFrom(outbound.Defaults())
	if _, err := real.Search(context.Background(), outbound.SearchRequest{Base: "https://html.duckduckgo.com", Query: ""}); err == nil {
		t.Fatal("InProcess.Search must delegate to broker.Search's own validation, which refuses an empty query")
	}

	fake := &outboundtest.Fake{SearchResult: outbound.SearchResult{Status: 200, Lines: []string{"a · b"}}}
	var fakeOutbound outbound.Outbound = fake
	got, err := fakeOutbound.Search(context.Background(), outbound.SearchRequest{Base: "https://html.duckduckgo.com", Query: "weather"})
	if err != nil || len(got.Lines) != 1 {
		t.Fatalf("Fake.Search = %+v, %v, want the canned result", got, err)
	}
}

// An edge refusal with no reason still says something: the status stands in for it.
func TestAnEdgeRefusalWithNoReasonNamesTheStatus(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadGateway) // no body at all
	}))
	defer srv.Close()
	e := outbound.NewEdge(func(ctx context.Context) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, "tcp", srv.Listener.Addr().String())
	}, outbound.NewGrants(4096), time.Second, 1<<16)
	_, err := e.Search(context.Background(), outbound.SearchRequest{Base: "https://s.example", Query: "q", Timeout: time.Second})
	if err == nil || !strings.Contains(err.Error(), "502") {
		t.Fatalf("an empty reply: %v, want a refusal naming HTTP 502", err)
	}
}
