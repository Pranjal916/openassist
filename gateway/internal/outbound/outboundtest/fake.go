// Package outboundtest is the test-only fake for gateway/internal/outbound. Test-only:
// gateway/cmd/gateway/layering_test.go refuses this import from anywhere but a _test.go file.
package outboundtest

import (
	"context"
	"errors"
	"io"

	"openassist/gateway/internal/outbound"
)

// Fake answers Fetch and Search from canned results a test sets, rather than making a network
// call. It still honors req.Decide before answering — the one piece of the seam's contract a
// caller may depend on regardless of which Outbound it was handed: a request the rule chain
// would have refused is refused here too, not silently approved because nothing is listening
// on the other end of a fake. A nil Decide is refused outright, the same as the edge client
// itself — a fake that answered one would be laxer than what it stands in for, and a caller
// that forgot to set Decide would only find out once it reached production.
type Fake struct {
	FetchResult  outbound.FetchResult
	FetchErr     error
	SearchResult outbound.SearchResult
	SearchErr    error

	// Requests records every call this fake answered, for a test to assert against.
	Requests []any
}

func (f *Fake) Fetch(ctx context.Context, req outbound.FetchRequest) (outbound.FetchResult, error) {
	if req.Decide == nil {
		return outbound.FetchResult{}, errors.New("a fetch with no rule chain to ask is not performed")
	}
	if err := req.Decide(req.URL); err != nil {
		return outbound.FetchResult{}, err
	}
	f.Requests = append(f.Requests, req)
	if req.Sink != nil && f.FetchErr == nil {
		// A source streams: the canned body goes to the sink, as the edge's would.
		got := f.FetchResult
		body := got.Body
		got.Body = ""
		if _, err := io.WriteString(req.Sink(got), body); err != nil {
			return outbound.FetchResult{}, err
		}
		return got, nil
	}
	return f.FetchResult, f.FetchErr
}

func (f *Fake) Search(ctx context.Context, req outbound.SearchRequest) (outbound.SearchResult, error) {
	f.Requests = append(f.Requests, req)
	return f.SearchResult, f.SearchErr
}

var _ outbound.Outbound = (*Fake)(nil)
