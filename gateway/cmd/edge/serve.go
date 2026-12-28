package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync/atomic"
	"time"

	"openassist/gateway/internal/broker"
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/outbound"
)

// limits is one consistent set of working values and the bounds they were checked against. A
// reload swaps the whole pair or none of it.
type limits struct {
	cfg    outbound.Config
	bounds outbound.Bounds
}

// fetchFunc and searchFunc are the broker's two calls, held as values so a test can stand in for
// the network while the ticket and redirect wiring around them stays the real code.
type (
	fetchFunc  func(context.Context, broker.FetchRequest) (broker.FetchResult, error)
	searchFunc func(context.Context, broker.SearchRequest) (broker.SearchResult, error)
)

// edge performs every web fetch and search for the sentinel, and nothing it was not told to.
//
// THE ORDER IS THE POINT. A request carries a ticket; the edge spends it at the sentinel for
// exactly the call it is about to make BEFORE it resolves a name or opens a connection, and asks
// the sentinel again for every redirect target. A request with no ticket, a spent or expired
// one, or one minted for a different URL never reaches the broker.
type edge struct {
	lim      atomic.Pointer[limits]
	sentinel outbound.Redeemer
	fetch    fetchFunc
	search   searchFunc
}

func (e *edge) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc(outbound.PathFetch, e.handleFetch)
	mux.HandleFunc(outbound.PathSearch, e.handleSearch)
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	return mux
}

func reply(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func refuse(w http.ResponseWriter, status int, why string) {
	reply(w, status, outbound.Failure{Error: why})
}

// timeout is the budget a request asked for, clamped to the configured fetch timeout
// (OPENASSIST_EDGE_FETCH_TIMEOUT_SECS, or OPENASSIST_EDGE_SOURCE_SECS for a source download, each
// held under the owner's bound); none asked takes the configured value.
func (l *limits) timeout(askedMS int64, source bool) time.Duration {
	ceiling := l.cfg.Secs("fetch_timeout_secs_max")
	if source {
		ceiling = l.cfg.Secs("source_secs_max")
	}
	if askedMS > 0 {
		if asked := time.Duration(askedMS) * time.Millisecond; asked < ceiling {
			return asked
		}
	}
	return ceiling
}

func (l *limits) broker() broker.Limits {
	return broker.Limits{
		MaxBody:          l.cfg["body_bytes_max"],
		MaxHops:          l.cfg["redirect_hops_max"],
		MaxDrain:         l.cfg["drain_bytes_max"],
		DialTimeout:      l.cfg.Secs("dial_secs_max"),
		HandshakeTimeout: l.cfg.Secs("tls_handshake_secs_max"),
		Shape: broker.ResultShape{Results: l.cfg["search_results_max"], Title: l.cfg["search_title_chars_max"],
			Snippet: l.cfg["search_snippet_chars_max"]},
	}
}

// decode reads a POST body within the configured request size.
func (e *edge) decode(w http.ResponseWriter, r *http.Request, into any) (*limits, bool) {
	if r.Method != http.MethodPost {
		refuse(w, http.StatusMethodNotAllowed, "POST required")
		return nil, false
	}
	l := e.lim.Load()
	r.Body = http.MaxBytesReader(w, r.Body, int64(l.cfg["request_bytes_max"]))
	if err := json.NewDecoder(r.Body).Decode(into); err != nil {
		refuse(w, http.StatusBadRequest, fmt.Sprintf("unreadable request: %v", err))
		return nil, false
	}
	return l, true
}

func (e *edge) handleFetch(w http.ResponseWriter, r *http.Request) {
	var in outbound.FetchWire
	l, ok := e.decode(w, r, &in)
	if !ok {
		return
	}
	if strings.TrimSpace(in.Ticket) == "" {
		refuse(w, http.StatusForbidden, "this fetch carries no ticket, and the edge performs nothing the sentinel has not decided")
		return
	}
	op, limits := outbound.OpFetch, l.broker()
	if in.Source {
		// A SOURCE DOWNLOAD IS HELD TO ITS HOSTS HERE TOO, before the ticket is spent and on every redirect below: the sentinel
		// checked the first URL, and this process does not take that on trust for the one fetch that keeps megabytes.
		if err := outbound.SourceURLAllowed(in.URL); err != nil {
			refuse(w, http.StatusForbidden, err.Error())
			return
		}
		op, limits.MaxBody = outbound.OpSource, l.cfg["source_bytes_max"]
	}
	if err := e.sentinel.Redeem(r.Context(), outbound.RedeemWire{
		Ticket: in.Ticket, Op: op, Method: in.Method, URL: in.URL}); err != nil {
		refuse(w, http.StatusForbidden, err.Error())
		return
	}
	// A SOURCE STREAMS: the head goes out once the host has answered, the body as data frames as it
	// arrives, and the tail says how it ended (outbound/frames.go). Nothing is held whole here.
	var sink func(broker.FetchResult) io.Writer
	streamed := false
	if in.Source {
		_ = http.NewResponseController(w).SetWriteDeadline(time.Now().Add(l.timeout(in.TimeoutMS, true) + l.cfg.Secs("request_secs_max")))
		sink = func(head broker.FetchResult) io.Writer {
			streamed = true
			w.Header().Set("Content-Type", outbound.SourceContentType)
			w.WriteHeader(http.StatusOK)
			_ = outbound.WriteJSONFrame(w, outbound.FrameHead, outbound.FetchResult{Status: head.Status,
				ContentType: head.ContentType, FinalURL: head.FinalURL, Headers: head.Headers})
			return outbound.NewDataFrames(w)
		}
	}
	got, err := e.fetch(r.Context(), broker.FetchRequest{
		URL: in.URL, Method: in.Method, Timeout: l.timeout(in.TimeoutMS, in.Source), Limits: limits, Sink: sink,
		Decide: func(next string) error {
			// The first URL is what the ticket was just spent for; every other is a redirect.
			if next == in.URL {
				return nil
			}
			if in.Source {
				if err := outbound.SourceURLAllowed(next); err != nil {
					return err
				}
			}
			return e.sentinel.MayRedirect(r.Context(), in.Ticket, next)
		},
	})
	if in.Source && (streamed || err == nil) {
		if !streamed {
			// Answered without a body to pass on (said too long, or timed out first): the head and tail alone.
			sink(got)
		}
		tail := outbound.SourceTail{Dropped: got.Dropped, TimedOut: got.TimedOut, Total: got.Total, Cap: limits.MaxBody}
		if err != nil {
			tail = outbound.SourceTail{Error: err.Error(), Cap: limits.MaxBody}
		}
		_ = outbound.WriteJSONFrame(w, outbound.FrameTail, tail)
		return
	}
	if err != nil {
		refuse(w, http.StatusBadGateway, err.Error())
		return
	}
	reply(w, http.StatusOK, outbound.FetchResult{Status: got.Status, ContentType: got.ContentType,
		FinalURL: got.FinalURL, Body: got.Body, Dropped: got.Dropped, TimedOut: got.TimedOut,
		Headers: got.Headers})
}

func (e *edge) handleSearch(w http.ResponseWriter, r *http.Request) {
	var in outbound.SearchWire
	l, ok := e.decode(w, r, &in)
	if !ok {
		return
	}
	if strings.TrimSpace(in.Ticket) == "" {
		refuse(w, http.StatusForbidden, "this search carries no ticket, and the edge performs nothing the sentinel has not decided")
		return
	}
	if err := e.sentinel.Redeem(r.Context(), outbound.RedeemWire{
		Ticket: in.Ticket, Op: outbound.OpSearch, Base: in.Base, Query: in.Query}); err != nil {
		refuse(w, http.StatusForbidden, err.Error())
		return
	}
	got, err := e.search(r.Context(), broker.SearchRequest{
		Base: in.Base, Query: in.Query, Timeout: l.timeout(in.TimeoutMS, false), Limits: l.broker()})
	if err != nil {
		refuse(w, http.StatusBadGateway, err.Error())
		return
	}
	reply(w, http.StatusOK, outbound.SearchResult{Status: got.Status, URL: got.URL, Lines: got.Lines,
		Refused: got.Refused, Outcome: got.Outcome, TimedOut: got.TimedOut})
}

// callerGate keeps the web routes to the sentinel, whoever else the hop table admits to this socket. The edge
// itself may ask /healthz.
func callerGate(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		caller := hops.CallerFrom(r.Context())
		switch r.URL.Path {
		case outbound.PathFetch, outbound.PathSearch:
			if caller != "sentinel" {
				refuse(w, http.StatusForbidden, "the fetch and search routes answer the sentinel alone")
				return
			}
		case "/healthz":
			if caller != "sentinel" && caller != hopCallee {
				refuse(w, http.StatusForbidden, "this route answers the sentinel and the edge alone")
				return
			}
		}
		next.ServeHTTP(w, r)
	})
}
