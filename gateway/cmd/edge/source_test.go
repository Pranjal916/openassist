package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/broker"
	"openassist/gateway/internal/outbound"
)

// A SOURCE DOWNLOAD CROSSES THE EDGE AS FRAMES, piece by piece (outbound/frames.go). The stand-in
// broker writes its first piece and then waits until the sentinel's side has it: a hop that held
// the body whole (the base64 JSON reply this replaced) never lets that piece through, and the
// stand-in gives up.

const tarballURL = "https://codeload.github.com/NousResearch/hermes-agent/tar.gz/HEAD"

type gate struct {
	once    sync.Once
	arrived chan struct{}
}

func (g *gate) Write(p []byte) (int, error) {
	g.once.Do(func() { close(g.arrived) })
	return len(p), nil
}

func streamingBroker(piece []byte, count int, waitFor chan struct{}) fetchFunc {
	return func(ctx context.Context, r broker.FetchRequest) (broker.FetchResult, error) {
		if err := r.Decide(r.URL); err != nil {
			return broker.FetchResult{}, err
		}
		head := broker.FetchResult{Status: 200, FinalURL: r.URL, Total: int64(len(piece) * count)}
		w := r.Sink(head)
		for i := range count {
			if _, err := w.Write(piece); err != nil {
				return broker.FetchResult{}, err
			}
			if i == 0 {
				select {
				case <-waitFor:
				case <-time.After(5 * time.Second):
					return broker.FetchResult{}, errors.New("the first piece never reached the sentinel: something held the body")
				}
			}
		}
		return head, nil
	}
}

func TestASourceDownloadReachesTheSentinelAsItArrives(t *testing.T) {
	h := newHarness(t, allow)
	g := &gate{arrived: make(chan struct{})}
	piece := bytes.Repeat([]byte("x"), 3<<20)
	h.edge.fetch = streamingBroker(piece, 4, g.arrived)
	var total int64
	got, err := h.client.Fetch(context.Background(), outbound.FetchRequest{URL: tarballURL, Method: "GET",
		Timeout: 10 * time.Second, Decide: allow, Source: true,
		Sink: func(head outbound.FetchResult) io.Writer {
			if head.Status != 200 {
				t.Errorf("the head said %d", head.Status)
			}
			return io.MultiWriter(g, writerFunc(func(p []byte) { total += int64(len(p)) }))
		}})
	if err != nil {
		t.Fatal(err)
	}
	if total != int64(len(piece)*4) || got.Body != "" || got.Total != total || got.Cap != testLimits().cfg["source_bytes_max"] {
		t.Fatalf("the download = %d bytes, result %+v; want %d bytes streamed, no body, the total and the cap", total, got, len(piece)*4)
	}
}

func TestASourceSaidOverTheBoundComesBackAsItsSizeAndTheBound(t *testing.T) {
	h := newHarness(t, allow)
	cap := testLimits().cfg["source_bytes_max"]
	h.edge.fetch = func(ctx context.Context, r broker.FetchRequest) (broker.FetchResult, error) {
		_ = r.Decide(r.URL)
		return broker.FetchResult{Status: 200, FinalURL: r.URL, Total: int64(cap) + 5, Dropped: 5}, nil
	}
	opened := false
	got, err := h.client.Fetch(context.Background(), outbound.FetchRequest{URL: tarballURL, Method: "GET",
		Timeout: 10 * time.Second, Decide: allow, Source: true,
		Sink: func(outbound.FetchResult) io.Writer { opened = true; return io.Discard }})
	if err != nil || !opened || got.Dropped != 5 || got.Total != int64(cap)+5 || got.Cap != cap {
		t.Fatalf("over the bound = %+v, %v (opened %v); want the size, the bound and what was dropped", got, err, opened)
	}
}

type writerFunc func([]byte)

func (f writerFunc) Write(p []byte) (int, error) { f(p); return len(p), nil }
