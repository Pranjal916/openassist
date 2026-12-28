package server

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/outbound/outboundtest"
	"openassist/gateway/internal/policy"
)

// A `fetch_source` download /execute performed is answered as frames (outbound/frames.go): the decision
// in the head, the bytes as data, how it ended in the tail, so the agent writes it to disk as it comes
// and nothing holds it whole. A page fetch stays one JSON reply. The agent's reader is
// core/security/gateway_execute.py, held by tests/agent/test_fetch_source_stream.py.
func TestASourceDownloadIsAnsweredAsFramesWithTheDecisionInItsHead(t *testing.T) {
	srv, _ := handlesServer(t)
	pol := srv.currentPolicy()
	pol.Allow = append(pol.Allow, policy.SourceToolName)
	pol.EgressAllowlist = append(pol.EgressAllowlist, "codeload.github.com")
	body := strings.Repeat("tarball bytes ", 300_000)
	srv.out = &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200, Body: body, Total: int64(len(body)), Cap: 200 << 20,
		FinalURL: "https://codeload.github.com/a/b/tar.gz/HEAD"}}
	call := policy.ToolCall{TraceID: "src-1", SpanID: "s-1", Ns: "work", Tool: policy.SourceToolName,
		ToolInput: map[string]any{"url": "https://codeload.github.com/a/b/tar.gz/HEAD"}}
	raw, _ := json.Marshal(call)
	r := httptest.NewRequest(http.MethodPost, "/execute", bytes.NewReader(raw))
	r.Header.Set("Authorization", "Bearer the-bearer")
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	if w.Header().Get("Content-Type") != outbound.SourceContentType {
		t.Fatalf("a source download answered %d %q: %.300s", w.Code, w.Header().Get("Content-Type"), w.Body.String())
	}
	reply := bytes.NewReader(w.Body.Bytes())
	kind, payload, err := outbound.ReadFrame(reply, nil)
	var head v1.Response
	if err != nil || kind != outbound.FrameHead || json.Unmarshal(payload, &head) != nil {
		t.Fatalf("the reply did not open with its head: %c %v", kind, err)
	}
	if !head.Ran || head.Decision.Decision != policy.DecisionAllow || head.Status != 200 || head.Body != "" {
		t.Fatalf("the head = %+v", head)
	}
	var got bytes.Buffer
	var tail outbound.SourceTail
	for {
		kind, payload, err = outbound.ReadFrame(reply, nil)
		if err != nil {
			t.Fatalf("the reply ended before its tail: %v", err)
		}
		if kind == outbound.FrameTail {
			_ = json.Unmarshal(payload, &tail)
			break
		}
		got.Write(payload)
	}
	if got.String() != body || tail.Total != int64(len(body)) || tail.Cap != 200<<20 || tail.Error != "" {
		t.Fatalf("the data = %d bytes, tail %+v; want the body whole, its total and the cap", got.Len(), tail)
	}
	if rest, _ := io.ReadAll(reply); len(rest) != 0 {
		t.Fatalf("%d bytes followed the tail", len(rest))
	}
}
