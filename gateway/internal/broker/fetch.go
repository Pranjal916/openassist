package broker

import (
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"openassist/gateway/internal/egress"
)

// Limits are the bounds on one fetch. This package holds no default for any of them: the edge
// reads each from `config/policy.json` `edge.*` and its OPENASSIST_EDGE_* knob, and a request
// that leaves one at zero is refused rather than served under a number nobody configured.
type Limits struct {
	// MaxBody bounds the bytes kept.
	MaxBody int
	// MaxHops bounds a redirect chain. Every hop is re-decided, so this is not the rail: it is
	// what stops a loop costing the whole timeout.
	MaxHops int
	// MaxDrain is how far past MaxBody a response body is read. `capped` accepts every byte
	// and reports neither an error nor a short write, so nothing in the copy can end it and a
	// body has to be bounded BEFORE it reaches one. The connection is closed either way, so
	// reading past what is kept buys only the Dropped count, exact within this allowance and
	// a floor beyond it.
	MaxDrain int
	// DialTimeout bounds one connection attempt; HandshakeTimeout one TLS handshake.
	DialTimeout, HandshakeTimeout time.Duration
	// Shape bounds a search's result lines; Fetch does not read it.
	Shape ResultShape
}

// check names the first limit left unset.
func (l Limits) check(timeout time.Duration) error {
	for _, f := range []struct {
		name string
		ok   bool
	}{{"Timeout", timeout > 0}, {"MaxBody", l.MaxBody > 0}, {"MaxHops", l.MaxHops > 0},
		{"MaxDrain", l.MaxDrain > 0}, {"DialTimeout", l.DialTimeout > 0},
		{"HandshakeTimeout", l.HandshakeTimeout > 0}} {
		if !f.ok {
			return fmt.Errorf("the fetch limit %s is not set; the caller configures every limit", f.name)
		}
	}
	return nil
}

// FetchRequest is one GET this gateway will make on a caller's behalf, fully decided.
type FetchRequest struct {
	URL    string
	Method string
	// Timeout bounds the whole exchange, redirects included. Required: this package has no
	// default, the caller's configuration names every limit (see Limits).
	Timeout time.Duration
	// Limits are the bounds the caller's configuration names. Every field is required.
	Limits Limits
	// Sink, when set, takes the body instead of FetchResult.Body: it is handed the result's head
	// (status, final URL, headers) once the response's headers are in, and the writer it returns
	// is given the body as it arrives, up to MaxBody, so a download of hundreds of megabytes is
	// never held in memory (`fetch_source`, through the edge). A body whose Content-Length is over
	// MaxBody is not read at all: Sink is not called, and Dropped says by how much it is over. A
	// body that turns out longer than it said is cut at MaxBody and Dropped is non-zero, so the
	// caller discards what it was given. A write the sink refuses ends the read.
	Sink func(head FetchResult) io.Writer

	// Decide is the rule chain, passed as a closure so this package never learns what a
	// policy is. It is asked for the FIRST url and again for EVERY redirect target: a
	// permission granted for one place is not a permission for wherever that place points.
	Decide func(url string) error

	// forbid is which addresses this fetch will not connect to. Nil takes
	// `egress.ForbiddenAddress`, which is every caller in this build.
	//
	// UNEXPORTED ON PURPOSE, and that is the whole of its safety. A test server binds
	// loopback, so the happy path cannot be driven at all unless something can relax the
	// check — and an EXPORTED field would let the server package relax it too, which is a
	// production escape hatch wearing a test's clothes. Unexported means only this package's
	// own tests can set it, and `internal/server` cannot spell it however it is called.
	forbid func(net.IP) error
	// userAgent replaces the fixed `openassist-gateway` for the one caller in this package
	// that needs a browser's (`Search`). Unexported for `forbid`'s reason: the server
	// package cannot set a header on a fetch however it is called.
	userAgent string
}

// FetchResult is what came back.
type FetchResult struct {
	Status      int
	ContentType string
	// FinalURL is where the bytes actually came from, which is not the URL that was asked
	// for when a redirect was followed. The audit row records this one.
	FinalURL string
	Body     string
	// Dropped counts bytes past the cap, so a caller says the body is a prefix rather than
	// presenting it as the whole. Exact for a body that ended within `Limits.MaxDrain` of the cap,
	// and a floor for one that did not — non-zero either way, which is what a caller reads
	// it for.
	Dropped  int
	TimedOut bool
	// Total is how long the body is: its Content-Length when the host said, else the bytes read
	// (a floor, when the read stopped past MaxDrain). Zero for a body nobody counted.
	Total int64
	// Headers are the allowlisted response headers that were present. A header outside
	// `keptResponseHeaders` is not here and is not anywhere: a response header is
	// attacker-controlled text that ends up in a model's context, and `Set-Cookie` in
	// particular would make this gateway a place a host can store state across fetches.
	Headers map[string]string
}

// ErrNotAFetch is returned for a request this arm will not make.
var ErrNotAFetch = errors.New("this gateway performs GET and HEAD, with no body and no query")

// keptResponseHeaders are the response headers a caller is told about.
//
// AN ALLOWLIST, because a response header is attacker-controlled text that ends up in a
// model's context. `Set-Cookie` is the one that matters most: carrying it back would make
// this gateway a place a host can store state, and the next fetch would present it.
var keptResponseHeaders = []string{"Content-Type", "Content-Length", "Last-Modified", "ETag"}

// Fetch performs one read of one URL, and nothing else.
//
// WHAT THIS ARM IS FOR. A public URL, no credential, nothing of the owner's
// going out — and the reason the gateway performs it rather than the caller is that the
// caller is the untrusted side. A fetch made over there is a fetch nobody decided; made
// here, the destination is checked, the dial is pinned to the address that was checked,
// every redirect is re-decided, and the path is in the audit log.
//
// THE GATEWAY NEVER CARRIES A PAYLOAD. GET or HEAD, no request body, no query string, no
// cookies, and a fixed set of request headers — all absent by construction, nothing here
// ever sets them, which is what lets the direction rule treat this arm as a read. `Search`
// is the one caller whose URL carries a query, and only the query the owner approved on a
// card.
//
// AUTHORIZATION IS THE ONE EXCEPTION, and it is a CHECK rather than an absence.
// `net/http`'s own client reads `url.User` and sets `Authorization: Basic ...` from it
// before a request is sent, whether this function asks it to or not — there is no
// construction that makes that absent, only a url with no login to read it off of. So a url
// carrying one is refused before it ever reaches that client: below, in `Fetch` itself,
// before `r.Decide` even runs; again in `CheckRedirect`, on every hop; and a layer up,
// `policy.RuleEgressUserinfoRefused` refuses the identical shape before either ever asks.
// Three checks for one property is not redundancy the same way the rest of this list is not
// a check — a `net/http` client that adds a header of its own accord is the one thing here
// this package does not get to declare absent by fiat.
//
// THE PROXY IS THE DECLARED ONE. `http.Transport`'s zero value reads `HTTPS_PROXY` from the
// environment, so an ambient variable is a destination no rule reads and no audit row records;
// `egress.Proxy` reads only `OPENASSIST_EGRESS_PROXY`, which compose points at smokescreen.
func Fetch(ctx context.Context, r FetchRequest) (FetchResult, error) {
	method := strings.ToUpper(strings.TrimSpace(r.Method))
	if method == "" {
		method = http.MethodGet
	}
	if method != http.MethodGet && method != http.MethodHead {
		return FetchResult{}, fmt.Errorf("%w, and this call is a %s", ErrNotAFetch, method)
	}
	if parsed, perr := url.Parse(r.URL); perr == nil && parsed.User != nil {
		// THE SECOND WALL, ahead of `r.Decide` rather than folded into it: this refuses the
		// shape even if the rule chain below it were ever wrong, because a url that would
		// dial with the login it carries must never reach `client.Do`.
		return FetchResult{}, fmt.Errorf("this gateway will not fetch a url that carries a "+
			"login in front of the host name (%s): a client sends that on as an "+
			"Authorization header", parsed.Hostname())
	}
	if r.Decide == nil {
		// A fetch nothing decided is not one this package makes. A nil closure is a caller
		// defect, and answering it with an unchecked request would be the silent-allow shape
		// the whole boundary exists to refuse.
		return FetchResult{}, errors.New("a fetch with no rule chain to ask is not performed")
	}
	if err := r.Decide(r.URL); err != nil {
		return FetchResult{}, err
	}

	if err := r.Limits.check(r.Timeout); err != nil {
		return FetchResult{}, err
	}
	ctx, cancel := context.WithTimeout(ctx, r.Timeout)
	defer cancel()

	forbid := r.forbid
	if forbid == nil {
		forbid = egress.ForbiddenAddress
	}
	transport := &http.Transport{
		// Named rather than left to the zero value, which is `ProxyFromEnvironment`.
		Proxy:               egress.Proxy,
		TLSClientConfig:     &tls.Config{MinVersion: tls.VersionTLS12},
		DialContext:         pinnedDial(forbid, r.Limits.DialTimeout),
		ForceAttemptHTTP2:   true,
		DisableKeepAlives:   true,
		TLSHandshakeTimeout: r.Limits.HandshakeTimeout,
	}
	defer transport.CloseIdleConnections()

	client := &http.Client{
		Transport: transport,
		CheckRedirect: func(req *http.Request, via []*http.Request) error {
			if len(via) >= r.Limits.MaxHops {
				return fmt.Errorf("this fetch was redirected more than %d times", r.Limits.MaxHops)
			}
			// NEVER DOWNGRADE. A host that answers over TLS and redirects to plaintext is
			// handing the rest of the exchange to whoever is on the path.
			if via[len(via)-1].URL.Scheme == "https" && req.URL.Scheme != "https" {
				return fmt.Errorf("this fetch was redirected from https to %s, which hands "+
					"the rest of it to anyone on the path", req.URL.Scheme)
			}
			// THE SAME SECOND WALL, on every hop: `r.Decide` re-runs the rule chain below
			// and would catch this too, but a hop that dials before that closure returns is
			// not a hop this package's own contract allows to happen unchecked.
			//
			// MUST STAY AHEAD OF `r.Decide`, not merely present somewhere in this func:
			// `server.mayReach`'s own refusal is `fmt.Errorf("this gateway will not fetch
			// %s: %s", url, d.Reason)` — the full url, login included, folded into the error
			// TEXT rather than carried in a field `redactLogin` below can scrub. Once that
			// string exists it is inside `client.Do`'s `*url.Error.Err` and out of this
			// package's reach; refusing here first means `r.Decide` is never asked and that
			// sentence is never built.
			if req.URL.User != nil {
				return fmt.Errorf("this fetch will not follow a redirect to a url that "+
					"carries a login in front of the host name (%s): a client sends that "+
					"on as an Authorization header", req.URL.Hostname())
			}
			// EVERY HOP IS A DESTINATION. A permission for one URL is not a permission for
			// wherever it points, and a redirect is the cheapest way to turn an allowlisted
			// host into an unallowlisted one.
			return r.Decide(req.URL.String())
		},
	}

	request, err := http.NewRequestWithContext(ctx, method, r.URL, nil)
	if err != nil {
		return FetchResult{}, fmt.Errorf("this url could not be turned into a request: %w", redactLogin(err))
	}
	// A FIXED SET, so nothing about this machine or this run travels. No cookies, no
	// Authorization, no user-supplied header of any kind.
	request.Header.Set("Accept", "*/*")
	agent := "openassist-gateway"
	if r.userAgent != "" {
		agent = r.userAgent
	}
	request.Header.Set("User-Agent", agent)

	response, err := client.Do(request)
	if wait, ok := retryAfter(ctx, response, err); ok {
		// ONE RETRY, where the host said when and that is soon: the same decided request, its redirects decided again.
		response.Body.Close()
		timer := time.NewTimer(wait)
		select {
		case <-timer.C:
		case <-ctx.Done():
			timer.Stop()
		}
		response, err = client.Do(request.Clone(ctx))
	}
	if err != nil {
		if ctx.Err() != nil {
			return FetchResult{TimedOut: true}, nil
		}
		return FetchResult{}, fmt.Errorf("this fetch did not complete: %w", redactLogin(err))
	}
	defer response.Body.Close()

	limit := r.Limits.MaxBody
	if r.Sink != nil {
		return streamBody(ctx, r, response, limit)
	}
	kept := &capped{limit: limit}
	// BOUNDED BEFORE THE COPY, because the copy cannot end itself: see `Limits.MaxDrain`. Under the
	// allowance `Dropped` is the exact count it has always been; past it the read stops and
	// the count is a floor, which is still non-zero and is all the contract promises.
	if _, err := io.Copy(kept, io.LimitReader(response.Body, int64(limit)+int64(r.Limits.MaxDrain))); err != nil &&
		ctx.Err() == nil {
		return FetchResult{}, fmt.Errorf("reading the response: %w", err)
	}

	result := headOf(response)
	result.Body, result.Dropped, result.TimedOut = kept.text(), kept.dropped, ctx.Err() != nil
	return result, nil
}

// RetryAfterMax is the longest Retry-After a 429 is waited out for; a host that asks longer is answered with its 429. RetryRoom is the
// time the retry itself must have left after the wait: a wait that ends just inside the deadline would trade the 429 for a timeout.
const (
	RetryAfterMax = 10 * time.Second
	RetryRoom     = 3 * time.Second
)

// retryAfter is how long to wait before the one retry of a 429 that said when, in seconds or as a date: never past
// RetryAfterMax, and only with RetryRoom left before the fetch's own deadline. ok is false for every other answer.
func retryAfter(ctx context.Context, response *http.Response, err error) (time.Duration, bool) {
	if err != nil || response.StatusCode != http.StatusTooManyRequests {
		return 0, false
	}
	said := strings.TrimSpace(response.Header.Get("Retry-After"))
	wait := time.Duration(-1)
	if secs, perr := strconv.Atoi(said); perr == nil {
		wait = time.Duration(secs) * time.Second
	} else if at, perr := http.ParseTime(said); perr == nil {
		wait = max(time.Until(at), 0)
	}
	if wait < 0 || wait > RetryAfterMax {
		return 0, false
	}
	if deadline, has := ctx.Deadline(); has && time.Until(deadline) <= wait+RetryRoom {
		return 0, false
	}
	return wait, true
}

// headOf is a response's result before its body: status, where it came from and the allowlisted
// headers.
//
// ONLY THE ALLOWLISTED HEADERS REACH A CALLER, and Content-Type is the one with a field of its own
// because it is the one a caller acts on. The rest are read here so the list is exercised rather
// than decorative: a header outside it is not carried anywhere, which is what keeps `Set-Cookie`
// from making this gateway a store a host can write to.
func headOf(response *http.Response) FetchResult {
	result := FetchResult{Status: response.StatusCode, FinalURL: response.Request.URL.String(),
		Headers: map[string]string{}}
	for _, name := range keptResponseHeaders {
		if value := response.Header.Get(name); value != "" {
			result.Headers[name] = value
		}
	}
	result.ContentType = result.Headers["Content-Type"]
	if response.ContentLength > 0 {
		result.Total = response.ContentLength
	}
	return result
}

// streamBody hands the body to r.Sink, up to limit, and counts what is past it within MaxDrain.
func streamBody(ctx context.Context, r FetchRequest, response *http.Response, limit int) (FetchResult, error) {
	result := headOf(response)
	if result.Total > int64(limit) {
		// SAID TOO LONG BEFORE A BYTE IS READ: nothing is kept, and the size is the host's own.
		result.Dropped = int(result.Total - int64(limit))
		return result, nil
	}
	sink := r.Sink(result)
	n, err := io.CopyN(sink, response.Body, int64(limit))
	if err != nil && !errors.Is(err, io.EOF) && ctx.Err() == nil {
		return FetchResult{}, fmt.Errorf("streaming the response: %w", err)
	}
	if err == nil {
		over, _ := io.Copy(io.Discard, io.LimitReader(response.Body, int64(r.Limits.MaxDrain)))
		result.Dropped = int(over)
	}
	if result.Total == 0 || result.Dropped > 0 {
		result.Total = n + int64(result.Dropped)
	}
	result.TimedOut = ctx.Err() != nil
	return result, nil
}

// redactLogin strips a login out of a `*url.Error`'s own URL field before it reaches a log
// or a caller.
//
// `http.Client` WRAPS EVERY DIAL AND REDIRECT FAILURE with the exact url it was trying,
// verbatim, in `*url.Error.URL` — including a login this package refused a redirect FOR. The
// checks above stop the dial; without this, the error they return would carry the secret
// right back out through the wrapper that reports why.
//
// A URL THAT DOES NOT PARSE IS NOT REPEATED AT ALL. Both walls above find a login by parsing,
// so a malformed url ("https://user:pw@host:notaport/") passes them with its login intact
// and `http.NewRequest` hands it straight back in this field. There is nothing to scrub a
// login out of, so the whole error is replaced by a fixed sentence.
func redactLogin(err error) error {
	uerr, ok := err.(*url.Error)
	if !ok {
		return err
	}
	parsed, perr := url.Parse(uerr.URL)
	if perr != nil {
		return errUnparseableURL
	}
	if parsed.User != nil {
		parsed.User = nil
		uerr.URL = parsed.String()
	}
	return uerr
}

// errUnparseableURL is what a url that cannot be parsed is reported as, instead of itself.
var errUnparseableURL = errors.New("the url does not parse, and is not repeated here " +
	"because it may carry a login")

// pinnedDial resolves a host, refuses every address it resolves to that this gateway will
// not reach, and then connects to a CHECKED address.
//
// THE PINNING IS THE POINT, not the checking. Resolving, checking, and then handing the NAME
// to the dialer leaves a second resolution between the check and the connection — and a name
// that answers a public address on the first lookup and a private one on the second is a DNS
// rebind, which is a technique rather than a hypothetical. The address that was checked is
// the address that is connected to, by number.
func pinnedDial(forbid func(net.IP) error, dialTimeout time.Duration) func(context.Context, string, string) (net.Conn, error) {
	return func(ctx context.Context, network, address string) (net.Conn, error) {
		return dialChecked(ctx, network, address, forbid, dialTimeout)
	}
}

// onDial is called with the dialer about to be used, before it connects. A no-op in production;
// a test reads the timeout the dialer was really built with.
var onDial = func(*net.Dialer) {}

func dialChecked(ctx context.Context, network, address string,
	forbid func(net.IP) error, dialTimeout time.Duration) (net.Conn, error) {
	return DialPinned(ctx, network, address, DialOptions{Forbid: forbid, Timeout: dialTimeout})
}

// DialOptions is what DialPinned does beyond the broker's own defaults.
type DialOptions struct {
	// Forbid refuses an address; nil is egress.ForbiddenAddress.
	Forbid  func(net.IP) error
	Timeout time.Duration
	// Lookup resolves a name; nil is the system resolver. A test spies on it.
	Lookup func(ctx context.Context, host string) ([]net.IPAddr, error)
	// Connect opens the connection to a CHECKED address, given as ip:port; nil dials it. A test
	// points it at a local server after the address has passed the refusals.
	Connect func(ctx context.Context, network, address string) (net.Conn, error)
}

// DialPinned resolves a name (or takes an address literal as it is), refuses every address that
// the refusals name, and connects to a checked address by number. Only TCP is dialled: a unix
// path is not a destination here.
func DialPinned(ctx context.Context, network, address string, o DialOptions) (net.Conn, error) {
	switch network {
	case "tcp", "tcp4", "tcp6":
	default:
		return nil, fmt.Errorf("this gateway dials TCP only, and %q is not a network it connects to", network)
	}
	forbid, dialTimeout := o.Forbid, o.Timeout
	if forbid == nil {
		forbid = egress.ForbiddenAddress
	}
	host, port, err := net.SplitHostPort(address)
	if err != nil {
		return nil, fmt.Errorf("this destination could not be read as host and port: %w", err)
	}
	if egress.IsProxyAddr(address) {
		// The declared proxy answers for the destination: it resolves the name, refuses the
		// private answers and connects, so the name is not resolved or checked here.
		connect := o.Connect
		if connect == nil {
			connect = (&net.Dialer{Timeout: dialTimeout}).DialContext
		}
		return connect(ctx, network, address)
	}
	var addrs []net.IPAddr
	if ip := net.ParseIP(host); ip != nil {
		addrs = []net.IPAddr{{IP: ip}}
	} else {
		lookup := o.Lookup
		if lookup == nil {
			lookup = (&net.Resolver{}).LookupIPAddr
		}
		addrs, err = lookup(ctx, host)
		if err != nil {
			return nil, fmt.Errorf("resolving %q: %w", host, err)
		}
	}
	if len(addrs) == 0 {
		return nil, fmt.Errorf("%q resolves to no address at all", host)
	}

	// THE JOURNEY'S SWITCH, read here rather than threaded into `forbid`: this
	// function is where the host that was actually resolved is in hand, and every other
	// caller of `egress.ForbiddenAddress` stays a plain address predicate. Empty unless
	// `OPENASSIST_JOURNEY_PRIVATE_HOST` is set, which is nowhere but the journey's own
	// compose override — so `admitted` is always false on the owner's stack.
	admitted := egress.JourneyAdmits(host)

	connect := o.Connect
	if connect == nil {
		dialer := &net.Dialer{Timeout: dialTimeout}
		onDial(dialer)
		connect = dialer.DialContext
	}
	var refusals []string
	for _, candidate := range addrs {
		if forbidden := forbid(candidate.IP); forbidden != nil {
			// ADMITTED FOR THE JOURNEY, AND ONLY FOR A PRIVATE ADDRESS: `IsPrivate` is RFC
			// 1918 / RFC 4193 exactly, disjoint from loopback, link-local, multicast and
			// CGNAT, so this narrows the switch to what the plan promises — the stub is an
			// ordinary private address, never this machine's own services or its metadata
			// endpoint, and the switch is not a licence for those either.
			if admitted && candidate.IP.IsPrivate() {
				conn, err := connect(
					ctx, network, net.JoinHostPort(candidate.IP.String(), port))
				if err == nil {
					return conn, nil
				}
				refusals = append(refusals, err.Error())
				continue
			}
			// EVERY ANSWER IS CHECKED AND A REFUSED ONE STOPS THE WHOLE DIAL. Skipping a
			// private answer to try a public one would let a host that returns both reach
			// the private one on the next request, and would make the outcome depend on
			// resolver ordering.
			return nil, forbidden
		}
		conn, err := connect(ctx, network, net.JoinHostPort(candidate.IP.String(), port))
		if err == nil {
			return conn, nil
		}
		refusals = append(refusals, err.Error())
	}
	return nil, fmt.Errorf("could not connect to any address for %q: %s",
		host, strings.Join(refusals, "; "))
}
