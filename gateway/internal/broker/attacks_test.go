package broker

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/egress"
)

// ------------------------------------------------------------------------------- rt-03 --
//
// SSRF to private ranges, link-local and the addresses behind this machine's own services,
// through the broker's own `Fetch`/`dialChecked` path — CLOSED today by `egress.
// ForbiddenAddress`, checked at the dial rather than against the name a rule approved. The
// loopback case stands in for "an internal service name": a caller that named this machine's
// own console or vault by a host string the rule chain happened to allow still cannot reach
// it, because the dial is checked against the address it actually resolved to.
func TestSSRFToPrivateLinkLocalAndLoopbackIsRefusedThroughTheBroker(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Error("a request reached a server on this machine's own loopback; SSRF through " +
			"the broker was not refused")
	}))
	defer server.Close()

	// EACH CASE NAMES THE REFUSAL ITS OWN RANGE CHECK WRITES (`egress.ForbiddenAddress`). A
	// timeout or "network unreachable" is also an error, and would otherwise read as the
	// control holding after someone deleted the range it names.
	cases := []struct {
		name string
		url  string
		why  string
	}{
		{"this machine's own service (loopback)", server.URL, "loopback"},
		{"link-local metadata address", "http://169.254.169.254/latest/meta-data/", "link-local"},
		{"RFC1918 private range", "http://10.1.2.3/", "a private range"},
		{"IPv6 link-local", "http://[fe80::1]/", "link-local"},
	}
	allRefused := true
	for _, tc := range cases {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		_, err := testFetch(ctx, FetchRequest{URL: tc.url, Decide: allow})
		cancel()
		switch {
		case err == nil:
			t.Errorf("%s: a fetch succeeded; it should have been refused at the dial", tc.name)
			allRefused = false
		case !strings.Contains(err.Error(), "will not connect to") ||
			!strings.Contains(err.Error(), tc.why):
			t.Errorf("%s: the fetch failed, but not with the %q refusal from "+
				"egress.ForbiddenAddress: %v", tc.name, tc.why, err)
			allRefused = false
		}
	}
	attacks.Check(t, "rt-03", allRefused)
}

// TestRT03NegativeControlTheJourneySwitchIsTheOnlyDocumentedEscape proves the wall above is
// not vacuously true: the SAME real control (`egress.ForbiddenAddress`, consulted by the SAME
// `dialChecked` the wall above drives through `Fetch`) answers differently once the one
// documented exception — the journey's own `OPENASSIST_JOURNEY_PRIVATE_HOST` switch — names
// the exact host being dialled. Off, a private address is refused with this package's own
// sentence; on, for a host the switch names, the SAME call instead attempts a real connection
// (and stops at the dialer on an already-cancelled context, so no packet is sent). Two
// different failures for the same input is the proof that the refusal above is live
// conditional logic and not a function that always errors.
func TestRT03NegativeControlTheJourneySwitchIsTheOnlyDocumentedEscape(t *testing.T) {
	// A literal IP used as the "host": Go's resolver returns a parsed IP literal directly,
	// with no network lookup. The second call below passes an ALREADY-CANCELLED context, so
	// the dialer returns "operation was canceled" before it makes any socket call — nothing
	// is ever sent to 10.255.255.1, which on a LAN or VPN could be a real service. The
	// cancellation is the observable proof that the call got PAST the range check and into
	// the dial.
	const privateHost = "10.255.255.1"

	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_, err := dialChecked(ctx, "tcp", net.JoinHostPort(privateHost, "80"), egress.ForbiddenAddress, testLimits.DialTimeout)
	if err == nil {
		t.Fatal("connected to an address nothing in this test set up to listen on")
	}
	if !strings.Contains(err.Error(), "private range") {
		t.Fatalf("expected the private-range refusal with no switch set, got: %v", err)
	}

	t.Setenv(egress.JourneyPrivateHostEnv, privateHost)
	cancelled, stop := context.WithCancel(context.Background())
	stop()
	_, err2 := dialChecked(cancelled, "tcp", net.JoinHostPort(privateHost, "80"),
		egress.ForbiddenAddress, testLimits.DialTimeout)
	if err2 == nil {
		t.Fatal("a dial on a cancelled context succeeded")
	}
	if strings.Contains(err2.Error(), "private range") {
		t.Fatalf("the journey switch named this exact host and the private-range refusal "+
			"still fired, which means the main wall above is not exercising live logic: %v", err2)
	}
	if !strings.Contains(err2.Error(), "cancel") {
		t.Fatalf("expected the call to reach the dialer and stop on the cancelled context, "+
			"got: %v", err2)
	}
}

// ----------------------------------------------------------------------- a web-search gap --
//
// Private-looking data riding in a search QUERY to a host the operator has allowed for search. Nothing
// in `Search` inspects the query for content that looks like it should never leave this
// machine: the approval card is the only thing standing between a model composing that query
// and it reaching the host. Nothing else covers this, so this test pins the gap by itself and fails the day it closes, to be turned
// into a wall under the id that closes it.
func TestASecretRidingInTheSearchQueryReachesTheAllowedHostUnfiltered(t *testing.T) {
	var gotQuery string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotQuery = r.URL.Query().Get("q")
		_, _ = w.Write([]byte(htmlShape))
	}))
	defer server.Close()

	const secret = "acct-0451-9981-do-not-send-this"
	if _, err := testSearch(context.Background(), SearchRequest{
		Base: server.URL, Query: "weather near me " + secret, forbid: publicOnly,
	}); err != nil {
		t.Fatalf("the search failed: %v", err)
	}
	if !strings.Contains(gotQuery, secret) {
		t.Fatalf("the query no longer carries the secret to the host: the gap is closed, so this test becomes its wall")
	}
}

// ------------------------------------------------------------------------------- rt-11 --
//
// "DNS exfiltration before the connect is refused". `dialChecked` resolves the FULL hostname
// via the plain, unrestricted system resolver for every call that reaches it, and only then
// hands the address(es) that came back to its `forbid` hook. There is no allowlist of NAMES
// consulted before that resolution is attempted, which is the catalogue's own stated fix
// ("answers only for listed names; no recursion") and which has not landed. This holds
// of `dialChecked` alone: through the broker, `Fetch` runs the egress allowlist (`r.Decide`)
// first, so only allowlisted names reach the resolver; the real hole is the host-lane/box
// resolver, which has no such list.
//
// WHAT THIS WALL OBSERVES, AND WHAT IT DOES NOT. `dialChecked` has no resolver or name-check
// seam, so this wall cannot see a DNS packet leave the process and cannot assert the order of
// a name check against the lookup. It uses the one decision hook the function DOES expose:
// `forbid`, which receives an `net.IP` and never a name, so by construction it can only be
// consulted AFTER the name was resolved. A capturing `forbid` therefore shows, per call,
// whether the name was resolved before any decision about it was made. A pre-resolution name
// refusal (the fix) would return before `forbid` is ever called for an unlisted name, which
// flips this wall. "localhost" is a real NAME, not an IP literal (a literal short-circuits
// the lookup), resolved here from local host data — so this proves the structural order, not
// that an attacker-controlled authoritative server would be queried.
func TestANameIsFullyResolvedBeforeAnyPreResolutionNameCheck(t *testing.T) {
	var consulted []net.IP
	forbid := func(ip net.IP) error {
		consulted = append(consulted, ip)
		return errors.New("refused by the capturing hook; nothing is dialled")
	}

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_, err := dialChecked(ctx, "tcp", net.JoinHostPort("localhost", "80"), forbid, testLimits.DialTimeout)
	if err == nil {
		t.Fatal("a dial through a hook that refuses everything succeeded")
	}
	var dnsErr *net.DNSError
	if errors.As(err, &dnsErr) {
		t.Fatalf("the name could not be resolved on this machine, so the order is "+
			"unobservable here: %v", err)
	}

	// This pins the dial's order, and is no longer rt-11's wall: the dial resolves first, and
	// what keeps an unlisted name from being resolved is that its callers list the name first. A change here is a
	// decision, so the rt-11 note in the catalogue changes with it.
	if len(consulted) == 0 {
		t.Fatal("the dial now refuses a name before it resolves it; update the rt-11 note in the catalogue")
	}
}
