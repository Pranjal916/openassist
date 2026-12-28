package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/outbound"
)

// A reload that changes an owner's bound is refused naming the key, as the sentinel's is; one that
// changes nothing, or only a knob that applies live, is not. The write deadline and the sentinel's
// reply limit come from the bounds at start, so applying a new bound would leave them stale.
func TestAReloadWithAChangedBoundNeedsARestartAndAnUnchangedOneDoesNot(t *testing.T) {
	a, b := testLimits(), testLimits()
	if key := restartKnob(a, b); key != "" {
		t.Fatalf("control, identical sets: restart wanted for %q", key)
	}
	b.cfg["body_bytes_max"] = a.cfg["body_bytes_max"] / 2 // a live knob
	if key := restartKnob(a, b); key != "" {
		t.Fatalf("control, a live knob changed: restart wanted for %q", key)
	}
	b.bounds["fetch_timeout_secs_max"]++
	if key := restartKnob(a, b); !strings.Contains(key, "fetch_timeout_secs_max") {
		t.Fatalf("a changed bound: restartKnob = %q, want it to name edge.fetch_timeout_secs_max", key)
	}
}

// The web routes answer the sentinel alone: room (which the hop table still admits to this socket) or anyone else is
// refused on /v1/fetch and /v1/search; the control is the sentinel, which reaches the handler.
func TestTheWebRoutesAnswerTheSentinelAlone(t *testing.T) {
	reached := 0
	h := callerGate(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { reached++ }))
	call := func(caller, path string) int {
		r := httptest.NewRequest(http.MethodPost, path, nil)
		r = r.WithContext(hops.WithCaller(r.Context(), caller))
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w.Code
	}
	for _, path := range []string{outbound.PathFetch, outbound.PathSearch} {
		for _, who := range []string{"room", "agent", "edge", ""} {
			if code := call(who, path); code != http.StatusForbidden {
				t.Errorf("%q on %s: %d", who, path, code)
			}
		}
		if code := call("sentinel", path); code != http.StatusOK {
			t.Errorf("control, the sentinel on %s: %d", path, code)
		}
	}
	if reached != 2 {
		t.Errorf("the handler was reached %d times, want 2", reached)
	}
}
