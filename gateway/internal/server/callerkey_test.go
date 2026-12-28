package server

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/hops"
)

// doJSONAs is doJSON for a request that arrived on the hop socket from the named service,
// the way hops.ConnContext tags a real connection.
func doJSONAs(t *testing.T, srv *gatewayServer, caller, path, bearer string, body string) int {
	t.Helper()
	r := httptest.NewRequest(http.MethodPost, path, strings.NewReader(body))
	r = r.WithContext(hops.WithCaller(context.Background(), caller))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	return w.Code
}

// THE STANDING BEARER IS NOT ONE SHARED QUEUE ANY MORE. Two services on the socket present the
// same bearer; the hop table already names each, so each lands in its own fair queue, and a
// caller on TCP (no socket, nothing named) keeps the shared key. Fails on a gateway that keys
// every bearer holder to bearer:trusted.
func TestStandingBearerRowsAreKeyedByTheSocketCaller(t *testing.T) {
	data, _ := runScratch(t)
	pol := policyWithSources(t)
	srv, dir := executeServer(t, data, pol, false)

	call := func(span string) string {
		return `{"trace_id":"t","span_id":"` + span + `","ns":"work","tool":"Read","tool_input":{}}`
	}
	doJSONAs(t, srv, "agent", "/authorize", "the-bearer", call("by-agent"))
	doJSONAs(t, srv, "console", "/authorize", "the-bearer", call("by-console"))
	doJSONAs(t, srv, "", "/authorize", "the-bearer", call("by-tcp"))

	want := map[string]string{
		"by-agent": "bearer:agent", "by-console": "bearer:console", "by-tcp": audit.CallerTrustedBearer}
	for span, key := range want {
		got := auditCallersFor(t, dir, span)
		if len(got) == 0 || got[0] != key {
			t.Errorf("%s: caller = %v, want [%s]", span, got, key)
		}
	}
	if audit.CallerTrustedBearer != "bearer:trusted" {
		t.Errorf("the TCP key moved to %q", audit.CallerTrustedBearer)
	}
}

// A caller with the wrong bearer stays anonymous even over the socket: the socket names who
// dialled, not whether it was let in.
func TestASocketCallerWithTheWrongBearerIsStillAnonymous(t *testing.T) {
	data, _ := runScratch(t)
	srv, dir := executeServer(t, data, policyWithSources(t), false)
	doJSONAs(t, srv, "agent", "/authorize", "wrong-bearer",
		`{"trace_id":"t","span_id":"wrong","ns":"work","tool":"Read","tool_input":{}}`)
	// The refusal fires before the body is decoded, so the row has no span id: read the last row.
	if got := lastAuditCaller(t, dir); got != audit.CallerAnonymous {
		t.Errorf("caller = %q, want exactly the row keyed %s", got, audit.CallerAnonymous)
	}
}
