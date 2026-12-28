package outboundtest

import (
	"context"
	"io"

	"openassist/gateway/internal/broker"
	"openassist/gateway/internal/outbound"
)

// InProcess calls broker.Fetch and broker.Search in this test process. Test-only, like Fake: the
// edge is the only process that dials, and layering_test.go refuses a production import of this
// package, so the sentinel binary cannot link the broker through it. It runs the real safety
// pipeline (pinned dial, address checks, redirect re-decision) behind the Outbound seam and
// carries no logic of its own; the broker limits it needs are the caller's to pass.
type InProcess struct {
	Limits broker.Limits
}

// InProcessFrom returns an InProcess whose broker limits are c's, the same numbers the edge
// would run under.
func InProcessFrom(c outbound.Config) InProcess {
	return InProcess{Limits: broker.Limits{MaxBody: c["body_bytes_max"],
		MaxHops: c["redirect_hops_max"], MaxDrain: c["drain_bytes_max"],
		DialTimeout: c.Secs("dial_secs_max"), HandshakeTimeout: c.Secs("tls_handshake_secs_max"),
		Shape: broker.ResultShape{Results: c["search_results_max"], Title: c["search_title_chars_max"],
			Snippet: c["search_snippet_chars_max"]}}}
}

func (p InProcess) Fetch(ctx context.Context, req outbound.FetchRequest) (outbound.FetchResult, error) {
	var sink func(broker.FetchResult) io.Writer
	if req.Sink != nil {
		sink = func(head broker.FetchResult) io.Writer { return req.Sink(result(head)) }
	}
	got, err := broker.Fetch(ctx, broker.FetchRequest{URL: req.URL, Method: req.Method,
		Timeout: req.Timeout, Limits: p.Limits, Decide: req.Decide, Sink: sink})
	out := result(got)
	if req.Source {
		out.Cap = p.Limits.MaxBody
	}
	return out, err
}

func result(got broker.FetchResult) outbound.FetchResult {
	return outbound.FetchResult{Status: got.Status, ContentType: got.ContentType, FinalURL: got.FinalURL,
		Body: got.Body, Dropped: got.Dropped, TimedOut: got.TimedOut, Headers: got.Headers, Total: got.Total}
}

func (p InProcess) Search(ctx context.Context, req outbound.SearchRequest) (outbound.SearchResult, error) {
	got, err := broker.Search(ctx, broker.SearchRequest{Base: req.Base, Query: req.Query,
		Timeout: req.Timeout, Limits: p.Limits})
	return outbound.SearchResult{Status: got.Status, URL: got.URL, Lines: got.Lines, Refused: got.Refused,
		Outcome: got.Outcome, TimedOut: got.TimedOut}, err
}

var _ outbound.Outbound = InProcess{}
