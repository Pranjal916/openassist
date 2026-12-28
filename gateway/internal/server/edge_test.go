package server

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/policy"
)

func edgeRequest(t *testing.T, srv *gatewayServer, caller, method, path string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequest(method, path, bytes.NewReader([]byte(`{}`)))
	if caller != "" {
		r = r.WithContext(hops.WithCaller(context.Background(), caller))
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	return w
}

// THE EDGE'S UID IS ADMITTED TO THIS SOCKET FOR TWO ROUTES. On any other route it is refused, and
// the two routes answer nobody but it. Each refusal has its control: the same route, the right caller.
func TestTheEdgeReachesItsOwnRoutesAndNothingElse(t *testing.T) {
	data, _ := runScratch(t)
	srv, _ := executeServer(t, data, fetchPolicy(), true)
	srv.edgeGrants = outbound.NewGrants(4096)

	for _, path := range []string{"/execute", "/authorize", "/reload", "/redeem", "/healthz"} {
		if w := edgeRequest(t, srv, outbound.EdgeCaller, http.MethodPost, path); w.Code != http.StatusForbidden {
			t.Errorf("the edge on %s: HTTP %d, want 403", path, w.Code)
		}
	}
	// Control: another caller is not refused by the edge gate on a route that is not the edge's.
	if w := edgeRequest(t, srv, "agent", http.MethodGet, "/healthz"); w.Code == http.StatusForbidden {
		t.Errorf("control: the agent on /healthz was refused by the edge gate: %s", w.Body.String())
	}

	for _, caller := range []string{"agent", "console", "room", ""} {
		if w := edgeRequest(t, srv, caller, http.MethodPost, outbound.PathRedeem); w.Code != http.StatusForbidden {
			t.Errorf("caller %q on %s: HTTP %d, want 403", caller, outbound.PathRedeem, w.Code)
		}
	}
	// Control: the edge reaches the handler (a body it cannot use is the handler's 400, not the gate's 403).
	if w := edgeRequest(t, srv, outbound.EdgeCaller, http.MethodPost, outbound.PathRedeem); w.Code != http.StatusBadRequest {
		t.Errorf("control: the edge on %s: HTTP %d, want the handler's 400", outbound.PathRedeem, w.Code)
	}
}

// A reload applies or refuses the edge's bounds, driven through POST /reload itself: a policy
// change with the edge block unchanged is applied; a changed edge bound, or a dropped one, is
// refused naming the key and the old policy stays live.
func TestAReloadRefusesAChangedEdgeBoundNamingTheKey(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	config := filepath.Join(dir, "policy.json")
	write := func(allow string, overrides map[string]int, drop string) {
		var parts []string
		for _, s := range outbound.Settings {
			if s.Key == drop {
				continue
			}
			n := s.Default * 2
			if v, ok := overrides[s.Key]; ok {
				n = v
			}
			parts = append(parts, `"`+s.Key+`": `+strconv.Itoa(n))
		}
		file := `{"version": 6, "max_live_caller_keys": 64, "per_caller_queue_depth": 4,
"max_subagent_depth": 1, "max_subagent_slots": 2, "agent": {}, "max_action_len": 16384,"run_grant_ttl_secs": 1200,
"allow": ["` + allow + `"], "namespaces": {"work": {}}, "edge": {` + strings.Join(parts, ", ") + `}}`
		if err := os.WriteFile(config, []byte(file), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("Read", nil, "")
	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatal(err)
	}
	bounds, err := outbound.LoadBounds(config)
	if err != nil {
		t.Fatal(err)
	}
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	srv := newServer(Options{PolicyPath: config, Policy: pol, Auditor: auditor, Token: "t-reload",
		EdgeBounds: bounds})
	reload := func() (int, string) {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/reload", nil)
		r.Header.Set("Authorization", "Bearer t-reload")
		srv.handleReload(w, r)
		return w.Code, w.Body.String()
	}

	write("Glob", nil, "") // control: a change that is not an edge bound is applied
	if code, body := reload(); code != 200 {
		t.Fatalf("control, an unchanged edge block: HTTP %d %s", code, body)
	}
	if got := srv.currentPolicy().Allow; len(got) != 1 || got[0] != "Glob" {
		t.Fatalf("control: the reload did not apply the policy: %v", got)
	}
	write("Write", map[string]int{"body_bytes_max": 1}, "")
	if code, body := reload(); code != 500 || !strings.Contains(body, "edge.body_bytes_max") {
		t.Errorf("a changed edge bound: HTTP %d %s, want a refusal naming edge.body_bytes_max", code, body)
	}
	write("Write", nil, "dial_secs_max")
	if code, body := reload(); code != 500 || !strings.Contains(body, "edge.dial_secs_max") {
		t.Errorf("a dropped edge bound: HTTP %d %s, want a refusal naming edge.dial_secs_max", code, body)
	}
	if got := srv.currentPolicy().Allow; len(got) != 1 || got[0] != "Glob" {
		t.Errorf("a refused reload replaced the policy: %v", got)
	}
}

// With no edge wired, a fetch is refused with a sentence saying so, not a nil dereference.
func TestAFetchWithNoEdgeSaysSo(t *testing.T) {
	if _, err := withEdge(nil).Fetch(context.Background(), outbound.FetchRequest{}); err == nil ||
		!strings.Contains(err.Error(), "no edge is configured") {
		t.Fatalf("no edge: %v", err)
	}
}

// fakeClock is the time a hung-edge test lives in: it moves only when the test advances it. Its
// Within is the edge client's wait (the same shape as context.WithTimeout), and its Now is the
// instant the handler's write deadline starts from, so both bounds read one clock.
type fakeClock struct {
	mu     sync.Mutex
	t      time.Time
	timers []fakeTimer
}

type fakeTimer struct {
	at     time.Time
	cancel context.CancelCauseFunc
}

func newFakeClock() *fakeClock { return &fakeClock{t: time.Now()} }

func (c *fakeClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.t
}

func (c *fakeClock) Within(ctx context.Context, d time.Duration) (context.Context, context.CancelFunc) {
	ctx, cancel := context.WithCancelCause(ctx)
	c.mu.Lock()
	c.timers = append(c.timers, fakeTimer{at: c.t.Add(d), cancel: cancel})
	c.mu.Unlock()
	return ctx, func() { cancel(context.Canceled) }
}

// Advance moves the clock and ends every wait whose time has come.
func (c *fakeClock) Advance(d time.Duration) {
	c.mu.Lock()
	c.t = c.t.Add(d)
	var due []fakeTimer
	for _, tm := range c.timers {
		if !tm.at.After(c.t) {
			due = append(due, tm)
		}
	}
	c.mu.Unlock()
	for _, tm := range due {
		tm.cancel(context.DeadlineExceeded)
	}
}

// hangProbe is what the hung-edge test reads off the server itself, all on the fake clock: the
// write deadline the handler set, the moment it first wrote, and the edge call's own start and end.
type hangProbe struct {
	clock                         *fakeClock
	mu                            sync.Mutex
	deadline, wrote, began, ended time.Time
	calls                         int
	short                         string        // set when the write deadline did not outlast the edge wait
	returned                      chan struct{} // closed when the edge call returns, dialled or not
}

// probedWriter reports the handler's write deadline and first write to the probe.
type probedWriter struct {
	http.ResponseWriter
	p *hangProbe
}

func (w probedWriter) SetWriteDeadline(t time.Time) error {
	w.p.mu.Lock()
	w.p.deadline = t
	w.p.mu.Unlock()
	return http.NewResponseController(w.ResponseWriter).SetWriteDeadline(t)
}

func (w probedWriter) WriteHeader(code int) {
	now := w.p.clock.Now()
	w.p.mu.Lock()
	if w.p.wrote.IsZero() {
		w.p.wrote = now
	}
	w.p.mu.Unlock()
	w.ResponseWriter.WriteHeader(code)
}

func (w probedWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }

// probedEdge wraps the real edge client. On entry it checks the margin the design promises: the
// write deadline the handler already set must outlast this call's own wait (budget + grace) by a
// whole grace. A short margin refuses the call at once, so the failure is immediate.
type probedEdge struct {
	outbound.Outbound
	p     *hangProbe
	grace time.Duration
}

func (e probedEdge) Fetch(ctx context.Context, req outbound.FetchRequest) (outbound.FetchResult, error) {
	defer close(e.p.returned)
	began := e.p.clock.Now()
	e.p.mu.Lock()
	e.p.calls++
	e.p.began = began
	waitEnds := began.Add(req.Timeout + e.grace)
	if margin := e.p.deadline.Sub(waitEnds); margin < e.grace {
		e.p.short = "the write deadline outlasts the edge wait by " + margin.String() +
			", want a whole reply grace " + e.grace.String()
		e.p.mu.Unlock()
		return outbound.FetchResult{}, errors.New(e.p.short)
	}
	e.p.mu.Unlock()
	res, err := e.Outbound.Fetch(ctx, req)
	ended := e.p.clock.Now()
	e.p.mu.Lock()
	e.p.ended = ended
	e.p.mu.Unlock()
	return res, err
}

// WHEN THE EDGE HANGS, the sentinel still answers. It waits for the edge until the call's budget
// plus the reply grace, then writes the typed dispatch failure; the connection's write deadline
// leaves a second grace for that write, so the caller reads the answer instead of a closed
// connection. The edge here accepts the connection and never replies.
//
// The wait and the write deadline both run on a fake clock the test moves: once the hung edge has
// the request, the test advances budget + grace and the sentinel's wait ends, with no real time
// passing. What is checked is read off the server on that clock: the write deadline's margin over
// the edge wait (when the call starts), the edge wait lasting the budget, and the first write
// landing before the deadline the handler set.
func TestAHungEdgeIsAnsweredAsADispatchFailureBeforeTheWriteDeadline(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, fetchPolicy(), true)
	hang, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer hang.Close()
	requested := make(chan struct{}) // closed when the hung edge has read the sentinel's request
	var once sync.Once
	go func() {
		for {
			c, err := hang.Accept()
			if err != nil {
				return
			}
			go func() {
				defer c.Close()
				one := make([]byte, 1)
				if _, err := c.Read(one); err == nil {
					once.Do(func() { close(requested) })
				}
				io.Copy(io.Discard, c) // returns only when the sentinel closes its end
			}()
		}
	}()
	clock := newFakeClock()
	srv.edgeGrace = 2 * time.Second
	srv.now = clock.Now
	probe := &hangProbe{clock: clock, returned: make(chan struct{})}
	srv.out = probedEdge{Outbound: outbound.NewEdge(func(ctx context.Context) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, "tcp", hang.Addr().String())
	}, outbound.NewGrants(4096), srv.edgeGrace, 1<<20).WithinFunc(clock.Within), p: probe, grace: srv.edgeGrace}

	routes := srv.routes()
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		routes.ServeHTTP(probedWriter{ResponseWriter: w, p: probe}, r)
	}))
	defer ts.Close()
	body := `{"ns":"work","tool":"web_fetch","span_id":"s-hang","tool_use_id":"s-hang","cwd":` +
		strconv.Quote(scratch) + `,"timeout_s":1,"tool_input":{"url":"http://127.0.0.1:1/"}}`
	req, _ := http.NewRequest("POST", ts.URL+"/execute", strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer the-bearer")
	type answer struct {
		resp *http.Response
		err  error
	}
	answered := make(chan answer, 1)
	go func() {
		resp, err := http.DefaultClient.Do(req)
		answered <- answer{resp, err}
	}()

	// The edge is waited on until it has the request; a call that returns first never dialled.
	select {
	case <-requested:
		clock.Advance(time.Second + srv.edgeGrace) // the call's budget plus the reply grace
	case <-probe.returned:
		probe.mu.Lock()
		short := probe.short
		probe.mu.Unlock()
		if short != "" {
			t.Fatal(short)
		}
		t.Fatal("the edge call returned without reaching the hung edge")
	}
	a := <-answered
	if a.err != nil {
		t.Fatalf("the caller got no answer: %v", a.err)
	}
	defer a.resp.Body.Close()
	var got reply
	if err := json.NewDecoder(a.resp.Body).Decode(&got); err != nil {
		t.Fatalf("the answer was cut off: %v", err)
	}

	probe.mu.Lock()
	defer probe.mu.Unlock()
	if got.NotRun != "dispatch_failed" || got.Ran {
		t.Errorf("ran=%v not_run=%q, want the typed dispatch failure", got.Ran, got.NotRun)
	}
	if probe.calls != 1 {
		t.Fatalf("the edge was asked %d times, want once", probe.calls)
	}
	if waited := probe.ended.Sub(probe.began); waited != time.Second+srv.edgeGrace {
		t.Errorf("the edge call ended after %s, want the budget plus the grace", waited)
	}
	if probe.wrote.IsZero() {
		t.Fatal("the handler never wrote an answer")
	}
	if !probe.wrote.Before(probe.deadline) {
		t.Errorf("the answer was first written %s after the write deadline", probe.wrote.Sub(probe.deadline))
	}
}
