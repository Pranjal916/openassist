package outbound

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"strings"
	"time"
)

// DialFunc opens the connection to the other end of the wire. The caller supplies it already
// bound to a verified peer (hops.DialVerified), so this package never names a path or a uid.
type DialFunc func(ctx context.Context) (net.Conn, error)

func newClient(dial DialFunc) *http.Client {
	return &http.Client{Transport: &http.Transport{
		Proxy:             nil,
		DisableKeepAlives: true,
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			return dial(ctx)
		},
	}}
}

// post sends in as JSON to path and decodes the reply into out, returning the status. A reply
// that is not JSON is an error carrying the status, never a silent zero value.
func post(ctx context.Context, c *http.Client, host, path string, limit int64, in, out any) (int, error) {
	body, err := json.Marshal(in)
	if err != nil {
		return 0, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://"+host+path, bytes.NewReader(body))
	if err != nil {
		return 0, err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.Do(req)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, limit))
	if err != nil {
		return resp.StatusCode, err
	}
	if err := json.Unmarshal(raw, out); err != nil {
		return resp.StatusCode, fmt.Errorf("the reply (HTTP %d) was not readable: %v", resp.StatusCode, err)
	}
	return resp.StatusCode, nil
}

// Edge is the sentinel's Outbound: it asks the edge to perform each call, under a ticket.
type Edge struct {
	client *http.Client
	grants *Grants
	grace  time.Duration
	limit  int64
	// sourceMax bounds the bytes a source download may bring; zero is unbounded here (the edge's own bound still holds).
	sourceMax int64
	// within bounds a call's wait on the edge; nil is context.WithTimeout. Set by WithinFunc.
	within func(context.Context, time.Duration) (context.Context, context.CancelFunc)
}

// NewEdge returns the client. grace is how long past a call's own timeout the sentinel waits for
// the edge's reply (edge.reply_grace_secs_max's knob); replyBytes bounds a reply read.
func NewEdge(dial DialFunc, grants *Grants, grace time.Duration, replyBytes int64) *Edge {
	return &Edge{client: newClient(dial), grants: grants, grace: grace, limit: replyBytes}
}

// WithSourceMax holds a source download to n bytes on this side too, and returns the client.
func (e *Edge) WithSourceMax(n int64) *Edge {
	e.sourceMax = n
	return e
}

// Grace is the reply grace, for a caller extending its own write deadline to match.
func (e *Edge) Grace() time.Duration { return e.grace }

// WithinFunc makes the edge wait end by f instead of by the wall clock, and returns the client.
// For a caller that must decide the wait itself (a test with a fake clock); production never sets it.
func (e *Edge) WithinFunc(f func(context.Context, time.Duration) (context.Context, context.CancelFunc)) *Edge {
	e.within = f
	return e
}

func (e *Edge) bound(ctx context.Context, timeout time.Duration) (context.Context, context.CancelFunc) {
	if timeout <= 0 {
		return ctx, func() {}
	}
	if e.within != nil {
		return e.within(ctx, timeout+e.grace)
	}
	return context.WithTimeout(ctx, timeout+e.grace)
}

// Fetch asks the edge for one GET. The first URL is decided before a ticket is minted; every
// redirect target is decided by req.Decide while the edge holds the fetch open.
func (e *Edge) Fetch(ctx context.Context, req FetchRequest) (FetchResult, error) {
	if req.Decide == nil {
		return FetchResult{}, errors.New("a fetch with no rule chain to ask is not performed")
	}
	if err := req.Decide(req.URL); err != nil {
		return FetchResult{}, err
	}
	method := req.Method
	if method == "" {
		method = http.MethodGet
	}
	binding := FetchBinding(method, req.URL)
	if req.Source {
		if err := SourceURLAllowed(req.URL); err != nil {
			return FetchResult{}, err
		}
		binding = SourceBinding(method, req.URL)
	}
	id, done, err := e.grants.open(binding, req.Decide)
	if err != nil {
		return FetchResult{}, err
	}
	defer done()
	ctx, cancel := e.bound(ctx, req.Timeout)
	defer cancel()
	var out struct {
		FetchResult
		Failure
	}
	wire := FetchWire{Ticket: id, URL: req.URL, Method: method, TimeoutMS: req.Timeout.Milliseconds(), Source: req.Source}
	if req.Source {
		return e.fetchSource(ctx, wire, req.Sink)
	}
	status, err := post(ctx, e.client, "edge", PathFetch, e.limit, wire, &out)
	if err != nil {
		return FetchResult{}, fmt.Errorf("the edge could not be reached: %w", err)
	}
	if status != http.StatusOK {
		return FetchResult{}, edgeRefusal(status, out.Error)
	}
	return out.FetchResult, nil
}

// fetchSource asks the edge for a source download and reads its framed reply: the head, the
// data handed to sink as it arrives, the tail. A refusal before the download began is the JSON
// reply every fetch has. The data is held to `edge.source_bytes_max` here too, from the owner's
// bound, so an edge that sent more is not believed.
func (e *Edge) fetchSource(ctx context.Context, wire FetchWire, sink func(FetchResult) io.Writer) (FetchResult, error) {
	if sink == nil {
		return FetchResult{}, errors.New("a source download with nowhere to write it is not performed")
	}
	raw, err := json.Marshal(wire)
	if err != nil {
		return FetchResult{}, err
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://edge"+PathFetch, bytes.NewReader(raw))
	if err != nil {
		return FetchResult{}, err
	}
	request.Header.Set("Content-Type", "application/json")
	resp, err := e.client.Do(request)
	if err != nil {
		return FetchResult{}, fmt.Errorf("the edge could not be reached: %w", err)
	}
	defer resp.Body.Close()
	if resp.Header.Get("Content-Type") != SourceContentType {
		var out struct {
			FetchResult
			Failure
		}
		body, err := io.ReadAll(io.LimitReader(resp.Body, e.limit))
		if err == nil {
			err = json.Unmarshal(body, &out)
		}
		if err != nil {
			return FetchResult{}, fmt.Errorf("the reply (HTTP %d) was not readable: %v", resp.StatusCode, err)
		}
		if resp.StatusCode != http.StatusOK {
			return FetchResult{}, edgeRefusal(resp.StatusCode, out.Error)
		}
		return out.FetchResult, nil
	}
	return readSource(resp.Body, sink, e.sourceMax)
}

// readSource reads a framed reply: head, data, tail, in that order and nothing after.
func readSource(body io.Reader, sink func(FetchResult) io.Writer, most int64) (FetchResult, error) {
	var head FetchResult
	kind, payload, err := ReadFrame(body, nil)
	if err != nil {
		return FetchResult{}, fmt.Errorf("the edge's reply ended before its head: %w", err)
	}
	if kind != FrameHead {
		return FetchResult{}, errNoHead
	}
	if err := json.Unmarshal(payload, &head); err != nil {
		return FetchResult{}, fmt.Errorf("the edge's head was not readable: %v", err)
	}
	to, got, buf := sink(head), int64(0), make([]byte, 0, FrameDataMax)
	for {
		kind, buf, err = ReadFrame(body, buf)
		if err != nil {
			return FetchResult{}, fmt.Errorf("the download ended before the edge said it was over: %w", err)
		}
		if kind == FrameTail {
			var tail SourceTail
			if err := json.Unmarshal(buf, &tail); err != nil {
				return FetchResult{}, fmt.Errorf("the edge's tail was not readable: %v", err)
			}
			if tail.Error != "" {
				return FetchResult{}, fmt.Errorf("the download did not complete: %s", tail.Error)
			}
			head.Dropped, head.TimedOut, head.Total, head.Cap = tail.Dropped, tail.TimedOut, tail.Total, tail.Cap
			return head, nil
		}
		if kind != FrameData {
			return FetchResult{}, fmt.Errorf("a framed reply carried a second %c frame", kind)
		}
		if got += int64(len(buf)); most > 0 && got > most {
			return FetchResult{}, fmt.Errorf("the edge sent more than edge.source_bytes_max (%d bytes)", most)
		}
		if _, err := to.Write(buf); err != nil {
			return FetchResult{}, fmt.Errorf("the download could not be passed on: %w", err)
		}
	}
}

// Search asks the edge to send one query to the search host.
func (e *Edge) Search(ctx context.Context, req SearchRequest) (SearchResult, error) {
	id, done, err := e.grants.open(SearchBinding(req.Base, req.Query), nil)
	if err != nil {
		return SearchResult{}, err
	}
	defer done()
	ctx, cancel := e.bound(ctx, req.Timeout)
	defer cancel()
	var out struct {
		SearchResult
		Failure
	}
	status, err := post(ctx, e.client, "edge", PathSearch, e.limit, SearchWire{
		Ticket: id, Base: req.Base, Query: req.Query, TimeoutMS: req.Timeout.Milliseconds()}, &out)
	if err != nil {
		return SearchResult{}, fmt.Errorf("the edge could not be reached: %w", err)
	}
	if status != http.StatusOK {
		return SearchResult{}, edgeRefusal(status, out.Error)
	}
	return out.SearchResult, nil
}

// edgeRefusal is the edge's own reason, or a status-based one when it sent none: an empty reason
// would reach the audit row and the agent as nothing at all.
func edgeRefusal(status int, reason string) error {
	if strings.TrimSpace(reason) == "" {
		return fmt.Errorf("the edge refused (HTTP %d)", status)
	}
	return errors.New(reason)
}

var _ Outbound = (*Edge)(nil)

// Sentinel is the edge's client back to the sentinel.
type Sentinel struct {
	client  *http.Client
	timeout time.Duration
	limit   int64
}

// NewSentinel returns the client; timeout bounds each question (edge.request_secs_max's knob).
func NewSentinel(dial DialFunc, timeout time.Duration, replyBytes int64) *Sentinel {
	return &Sentinel{client: newClient(dial), timeout: timeout, limit: replyBytes}
}

func (s *Sentinel) ask(ctx context.Context, path string, in any) error {
	ctx, cancel := context.WithTimeout(ctx, s.timeout)
	defer cancel()
	var v Verdict
	status, err := post(ctx, s.client, "sentinel", path, s.limit, in, &v)
	if err != nil {
		return fmt.Errorf("the sentinel could not be asked: %w", err)
	}
	if status != http.StatusOK || !v.OK {
		reason := v.Reason
		if reason == "" {
			reason = fmt.Sprintf("the sentinel refused (HTTP %d)", status)
		}
		return errors.New(reason)
	}
	return nil
}

// Redeem spends the ticket for the exact call about to be made. An error means: do not dial.
func (s *Sentinel) Redeem(ctx context.Context, w RedeemWire) error {
	return s.ask(ctx, PathRedeem, w)
}

// MayRedirect asks whether the fetch holding ticket may follow a redirect to url.
func (s *Sentinel) MayRedirect(ctx context.Context, ticket, url string) error {
	return s.ask(ctx, PathRedirect, RedirectWire{Ticket: ticket, URL: url})
}

// Redeemer is what the edge needs of the sentinel; Sentinel is the production one.
type Redeemer interface {
	Redeem(ctx context.Context, w RedeemWire) error
	MayRedirect(ctx context.Context, ticket, url string) error
}

var _ Redeemer = (*Sentinel)(nil)
