package broker

import (
	"bytes"
	"context"
	"crypto/sha256"
	"io"
	"math/rand"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
)

// A SOURCE DOWNLOAD STREAMS (FetchRequest.Sink). A request to fetch a large repo failed because a
// 96 MB repo tarball was over the 32 MB a download could be while it was held whole as base64 in
// JSON. These serve a large fake tarball from this machine and hold that it reaches the sink whole,
// in pieces, and that one over the bound is refused saying its size, without being read.

// fakeTarball is n bytes no compressor shrinks, the same for every call.
func fakeTarball(n int) []byte {
	out := make([]byte, n)
	rand.New(rand.NewSource(7)).Read(out)
	return out
}

// pieces counts the writes a sink took and hashes what came through, holding no copy of it.
type pieces struct {
	writes int
	n      int64
	sum    [32]byte
	h      interface {
		io.Writer
		Sum([]byte) []byte
	}
}

func newPieces() *pieces { return &pieces{h: sha256.New()} }

func (p *pieces) Write(b []byte) (int, error) {
	p.writes++
	p.n += int64(len(b))
	return p.h.Write(b)
}

func serveTarball(t *testing.T, body []byte, sayLength bool) string {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/x-gzip")
		if sayLength {
			w.Header().Set("Content-Length", strconv.Itoa(len(body)))
		}
		_, _ = io.Copy(w, bytes.NewReader(body))
	}))
	t.Cleanup(server.Close)
	return server.URL
}

func TestALargeTarballStreamsToTheSinkWholeAndInPieces(t *testing.T) {
	const size = 96 << 20 // the size of a large repo, three times the old bound
	body := fakeTarball(size)
	url := serveTarball(t, body, true)
	got := newPieces()
	var head FetchResult
	res, err := testFetch(context.Background(), FetchRequest{URL: url, Decide: allow, forbid: publicOnly,
		Limits: Limits{MaxBody: 200 << 20}, Sink: func(h FetchResult) io.Writer { head = h; return got }})
	if err != nil {
		t.Fatal(err)
	}
	if head.Status != 200 || head.Total != size {
		t.Fatalf("the sink's head = %+v, want status 200 and the host's length", head)
	}
	if got.n != size || sha256.Sum256(body) != [32]byte(got.h.Sum(nil)) {
		t.Fatalf("the sink took %d bytes, want %d with the same hash", got.n, size)
	}
	if got.writes < 2 || res.Body != "" || res.Dropped != 0 || res.Total != size {
		t.Fatalf("the body was not streamed: %d writes, body %d bytes, dropped %d, total %d", got.writes, len(res.Body), res.Dropped, res.Total)
	}
}

func TestATarballSaidOverTheBoundIsNotReadAndSaysItsSize(t *testing.T) {
	const size, bound = 40 << 20, 32 << 20
	url := serveTarball(t, fakeTarball(size), true)
	called := false
	res, err := testFetch(context.Background(), FetchRequest{URL: url, Decide: allow, forbid: publicOnly,
		Limits: Limits{MaxBody: bound}, Sink: func(FetchResult) io.Writer { called = true; return io.Discard }})
	if err != nil {
		t.Fatal(err)
	}
	if called || res.Total != size || res.Dropped != size-bound {
		t.Fatalf("over the bound: sink called %v, total %d, dropped %d; want no read, %d and %d", called, res.Total, res.Dropped, size, size-bound)
	}
}

func TestATarballThatNeverSaidItsLengthIsCutAtTheBoundAndSaysSo(t *testing.T) {
	const size, bound = 12 << 20, 8 << 20
	url := serveTarball(t, fakeTarball(size), false)
	got := newPieces()
	res, err := testFetch(context.Background(), FetchRequest{URL: url, Decide: allow, forbid: publicOnly,
		Limits: Limits{MaxBody: bound, MaxDrain: 16 << 20}, Sink: func(FetchResult) io.Writer { return got }})
	if err != nil {
		t.Fatal(err)
	}
	if got.n != bound || res.Dropped != size-bound || res.Total != size {
		t.Fatalf("an unsaid length: sink took %d, dropped %d, total %d; want %d, %d, %d", got.n, res.Dropped, res.Total, bound, size-bound, size)
	}
}
