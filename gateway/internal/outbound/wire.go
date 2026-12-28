package outbound

import (
	"fmt"
	"net/url"

	"openassist/gateway/internal/ticket"
)

// Routes. The first two are served by the edge, on its hop socket, to the sentinel alone. The
// last two are served by the sentinel, on its hop socket, to the edge alone.
const (
	PathFetch    = "/v1/fetch"
	PathSearch   = "/v1/search"
	PathRedeem   = "/v1/edge/redeem"
	PathRedirect = "/v1/edge/redirect"
	// EdgePrefix is every sentinel route the edge's uid may reach.
	EdgePrefix = "/v1/edge/"
	// EdgeCaller is the edge's name in the hop table.
	EdgeCaller = "edge"
)

// Environment names for the other end's address. Each is a URL whose host is the callee's name
// in the hop table (`http://edge`, `http://sentinel`); no connection is made to the host, the
// name selects the socket. Compose states them so the hop table is checked against it.
const (
	EdgeURLEnv     = "OPENASSIST_EDGE_URL"
	SentinelURLEnv = "OPENASSIST_SENTINEL_URL"
)

// CalleeFrom reads the hop-table name out of a URL knob, or fails naming the knob.
func CalleeFrom(env, raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Hostname() == "" {
		return "", fmt.Errorf("%s=%q must be a URL whose host names the service, such as http://%s", env, raw, "edge")
	}
	return u.Hostname(), nil
}

// FetchWire is the sentinel's request to the edge for one fetch.
type FetchWire struct {
	Ticket    string `json:"ticket"`
	URL       string `json:"url"`
	Method    string `json:"method"`
	TimeoutMS int64  `json:"timeout_ms,omitempty"`
	// Source marks a `fetch_source` download: the edge holds it to SourceHosts, keeps up to `edge.source_bytes_max`
	// and answers as frames (frames.go), the body streamed as it arrives rather than held.
	Source bool `json:"source,omitempty"`
}

// SearchWire is the sentinel's request to the edge for one search.
type SearchWire struct {
	Ticket    string `json:"ticket"`
	Base      string `json:"base"`
	Query     string `json:"query"`
	TimeoutMS int64  `json:"timeout_ms,omitempty"`
}

// RedeemWire is the edge asking the sentinel to spend a ticket for the call it is about to make.
// Exactly the call: a fetch names method and URL, a search names base and query.
type RedeemWire struct {
	Ticket string `json:"ticket"`
	Op     string `json:"op"` // OpFetch or OpSearch
	Method string `json:"method,omitempty"`
	URL    string `json:"url,omitempty"`
	Base   string `json:"base,omitempty"`
	Query  string `json:"query,omitempty"`
}

// RedirectWire is the edge asking whether a fetch it already holds a spent ticket for may follow
// a redirect to URL.
type RedirectWire struct {
	Ticket string `json:"ticket"`
	URL    string `json:"url"`
}

// Verdict is the sentinel's answer to a redeem or a redirect question.
type Verdict struct {
	OK     bool   `json:"ok"`
	Reason string `json:"reason,omitempty"`
}

// Failure is an edge answer that carries no result.
type Failure struct {
	Error string `json:"error"`
}

// The two operations a ticket can be for.
const (
	OpFetch  = "fetch"
	OpSearch = "search"
	// OpSource is a `fetch_source` download: a fetch with its own binding, so a ticket minted for a page is not one for a source.
	OpSource = "source"
)

// FetchBinding is what a fetch ticket is for: the method and the exact URL.
func FetchBinding(method, url string) string { return ticket.Binding("edge-fetch", method, url, "") }

// SourceBinding is what a source download's ticket is for: the method and the exact URL, apart from a page fetch's.
func SourceBinding(method, url string) string { return ticket.Binding("edge-source", method, url, "") }

// SearchBinding is what a search ticket is for: the search host and the query.
func SearchBinding(base, query string) string { return ticket.Binding("edge-search", base, query, "") }
