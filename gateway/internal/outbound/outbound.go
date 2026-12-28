// Package outbound is the seam between the sentinel and the process that fetches from the open web.
// The sentinel decides; the edge (`cmd/edge`) performs. This package holds both ends of the wire
// between them: the sentinel's client (Edge) and the grants it hands out (Grants), the edge's
// client back to the sentinel (Sentinel), the wire types, and the `edge` policy bounds and
// OPENASSIST_EDGE_* knobs both ends read. The connection is a dial function its caller supplies.
// The test-side adapter that runs the broker in process lives in outboundtest, which no production code may import.
// See README.md.
package outbound

import (
	"context"
	"io"
	"time"
)

// FetchRequest is one GET the sentinel has already decided to make.
type FetchRequest struct {
	URL    string
	Method string
	// Timeout is the caller's budget for the whole exchange, redirects included. Zero takes the
	// edge's own default; the edge clamps it to its policy bound.
	Timeout time.Duration
	// Decide is the rule chain as a closure. The edge asks it for every redirect target, over the
	// wire, while the fetch is open; the first URL is covered by the ticket.
	Decide func(url string) error
	// Source is a `fetch_source` download (see FetchWire.Source): it travels as frames
	// (frames.go), and its body goes to Sink, never into FetchResult.Body.
	Source bool
	// Sink takes a source's body: it is handed the head once the edge has it and returns the
	// writer the bytes go to as they arrive. Required with Source; a download is never held whole.
	Sink func(head FetchResult) io.Writer
}

// FetchResult is what the edge reports for a fetch. Field names are the wire's.
type FetchResult struct {
	Status      int               `json:"status"`
	ContentType string            `json:"content_type,omitempty"`
	FinalURL    string            `json:"final_url,omitempty"`
	Body        string            `json:"body,omitempty"`
	Dropped     int               `json:"dropped,omitempty"`
	TimedOut    bool              `json:"timed_out,omitempty"`
	Headers     map[string]string `json:"headers,omitempty"`
	// Total and Cap are a source download's whole length and the most this machine keeps
	// (SourceTail); zero for a page.
	Total int64 `json:"total,omitempty"`
	Cap   int   `json:"cap,omitempty"`
}

// SearchRequest is one web search the sentinel has already decided to send.
type SearchRequest struct {
	Base    string
	Query   string
	Timeout time.Duration
}

// SearchResult is what the edge reports for a search. Field names are the wire's.
type SearchResult struct {
	Status   int      `json:"status"`
	URL      string   `json:"url,omitempty"`
	Lines    []string `json:"lines,omitempty"`
	Refused  string   `json:"refused,omitempty"`
	Outcome  string   `json:"outcome,omitempty"`
	TimedOut bool     `json:"timed_out,omitempty"`
}

// The outcome ids a search can carry. The edge's broker writes the same four strings; the edge's
// own test holds the two lists equal, and `v1.AllSearchOutcomes` holds the wire to them.
const (
	OutcomeOK      = "ok"
	OutcomeAnomaly = "anomaly"
	OutcomeRefused = "refused"
	OutcomeEmpty   = "empty"
)

// Outbound is the seam. The sentinel's production implementation is Edge.
type Outbound interface {
	Fetch(ctx context.Context, req FetchRequest) (FetchResult, error)
	Search(ctx context.Context, req SearchRequest) (SearchResult, error)
}
