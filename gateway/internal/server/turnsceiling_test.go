package server

import (
	"net/http"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
)

// THE DEPTH CEILING AT /turns/child IS THE LOADED POLICY'S: with `max_subagent_depth` two, the
// depth-1 child that depth one refuses mints a depth-2 grandchild, and that one is refused.
func TestTurnsChildReadsTheCeilingFromThePolicy(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	srv.currentPolicy().MaxSubagentDepth = 2
	rootCap := begin(t, srv, "the-bearer", "deep-root")
	mint := func(bearer, trace string) (int, string) {
		code, got := doJSON(t, srv, http.MethodPost, "/turns/child", bearer,
			v1.TurnChildRequest{TraceID: trace, ParentSpanID: "span-" + trace})
		c, _ := got["capability"].(string)
		return code, c
	}
	code, childCap := mint(rootCap, "deep-child")
	if code != http.StatusOK {
		t.Fatalf("the root's child answered %d, want 200", code)
	}
	code, grandCap := mint(childCap, "deep-grandchild")
	if code != http.StatusOK {
		t.Fatalf("under a ceiling of two the depth-1 child's child answered %d, want 200", code)
	}
	if code, _ := mint(grandCap, "deep-great"); code != http.StatusForbidden {
		t.Errorf("a depth-2 capability's child answered %d, want 403 at the ceiling of two", code)
	}
}
