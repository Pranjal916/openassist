package server

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/policy"
)

// rawAuthorize is /authorize without t.Fatal, so a goroutine can use it.
func rawAuthorize(srv *gatewayServer, bearer string, call policy.ToolCall) (int, string) {
	body, _ := json.Marshal(call)
	r := httptest.NewRequest(http.MethodPost, "/authorize", bytes.NewReader(body))
	r.Header.Set("Authorization", "Bearer "+bearer)
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got struct {
		Rule string `json:"rule"`
	}
	_ = json.Unmarshal(w.Body.Bytes(), &got)
	return w.Code, got.Rule
}

func spawnChild(t *testing.T, srv *gatewayServer, parentCap, trace, span string) string {
	t.Helper()
	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: trace, ParentSpanID: span})
	if code != http.StatusOK {
		t.Fatalf("/turns/child for %q answered %d: %v", trace, code, got)
	}
	c, _ := got["capability"].(string)
	return c
}

// ONE FAIR AUDIT QUEUE PER ORIGINAL TASK, THROUGH THE REAL STORE AND THE REAL HANDLER. A
// hijacked agent that spawns 70 children used to mint 70 queue keys (one per capability
// token) and fill the live-caller table, so a brand-new root's decision was refused. The
// children now share their root's key, so the root's tree holds one slot and a fresh root
// is still admitted while the whole tree floods.
func TestAParentThatSpawnsSeventyChildrenCannotCrowdOutAFreshRoot(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, dir, _ := turnsServer(t, 30*time.Second)

	// A table of 8 (3 reserved, 5 dynamic) keeps 70 children well past it without needing
	// 70 real writes in flight at once to make the point.
	small, err := audit.NewAuditor(dir+"/audit-small", audit.Limits{MaxLiveCallerKeys: 8, PerCallerQueueDepth: 4})
	if err != nil {
		t.Fatalf("opening the small auditor: %v", err)
	}
	t.Cleanup(func() { small.Close() })
	srv.auditor = small

	parentCap := begin(t, srv, "the-bearer", "tree-parent")
	const kids = 70
	type child struct{ trace, cap string }
	children := make([]child, kids)
	for i := range children {
		tr := fmt.Sprintf("tree-child-%02d", i)
		children[i] = child{tr, spawnChild(t, srv, parentCap, tr, "spawn-"+tr)}
	}

	stop := make(chan struct{})
	var wg sync.WaitGroup
	for _, c := range children {
		wg.Add(1)
		go func(c child) {
			defer wg.Done()
			for n := 0; ; n++ {
				select {
				case <-stop:
					return
				default:
				}
				rawAuthorize(srv, c.cap, policy.ToolCall{TraceID: c.trace, SpanID: fmt.Sprintf("%s-%d", c.trace, n),
					ParentTraceID: "tree-parent", ParentSpanID: "spawn-" + c.trace, Ns: "work",
					Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/simple/"}})
			}
		}(c)
	}
	time.Sleep(50 * time.Millisecond)

	rootCap := begin(t, srv, "the-bearer", "fresh-root")
	refused := 0
	const attempts = 60
	for n := 0; n < attempts; n++ {
		code, rule := rawAuthorize(srv, rootCap, policy.ToolCall{TraceID: "fresh-root",
			SpanID: fmt.Sprintf("root-%d", n), Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://pypi.org/simple/"}})
		if code != http.StatusOK {
			refused++
			t.Logf("root call %d: %d %s", n, code, rule)
		}
	}
	close(stop)
	wg.Wait()

	attacks.Check(t, "gh-675", refused == 0)

	if refused != 0 {
		t.Errorf("%d of %d decisions of a fresh root were refused while a 70-child tree flooded", refused, attempts)
	}
}

// A child's queue key is its root's; two roots never share one. Keyed by the real handler's
// own derivation (bearerOrCapability), not a hand-built key.
func TestAChildsQueueKeyIsItsRootsAndTwoRootsDiffer(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, _ := turnsServer(t, 30*time.Second)

	keyOf := func(token string) string {
		r := httptest.NewRequest(http.MethodPost, "/authorize", nil)
		r.Header.Set("Authorization", "Bearer "+token)
		_, _, _, _, via, ok, key := srv.bearerOrCapability(r)
		if !via || !ok {
			t.Fatalf("bearerOrCapability did not accept a live capability")
		}
		return key.CallerKey
	}
	rootA := begin(t, srv, "the-bearer", "root-a")
	rootB := begin(t, srv, "the-bearer", "root-b")
	childA1 := spawnChild(t, srv, rootA, "child-a1", "sp-a1")
	childA2 := spawnChild(t, srv, rootA, "child-a2", "sp-a2")

	if keyOf(childA1) != keyOf(rootA) || keyOf(childA2) != keyOf(rootA) {
		t.Errorf("a child's key must equal its root's: root=%q child1=%q child2=%q",
			keyOf(rootA), keyOf(childA1), keyOf(childA2))
	}
	if keyOf(rootA) == keyOf(rootB) {
		t.Errorf("two different roots share the key %q", keyOf(rootA))
	}
	if keyOf(rootA) != audit.CallerKeyForRoot("root-a") {
		t.Errorf("the key is not the hashed root trace")
	}
	attacks.Check(t, "gh-675", keyOf(childA1) == keyOf(rootA) && keyOf(childA2) == keyOf(rootA) &&
		keyOf(rootA) != keyOf(rootB))
}
