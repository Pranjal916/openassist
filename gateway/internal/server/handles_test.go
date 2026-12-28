package server

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/outbound/outboundtest"
	"openassist/gateway/internal/policy"
)

func handlesServer(t *testing.T) (*gatewayServer, string) {
	t.Helper()
	return handlesServerIn(t, policy.HandlesObserve)
}

func handlesServerIn(t *testing.T, mode string) (*gatewayServer, string) {
	t.Helper()
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist, pol.MaxSubagentDepth = []string{"pypi.org"}, 1
	pol.Handles = &policy.Handles{Mode: mode, URLsPerBodyMax: 8, URLsPerBeginMax: 4, PerTraceMax: 64}
	srv, _ := executeServer(t, data, pol, true)
	return srv, data
}

// Only the owner's own turn issues URLs at a mint: a root /turns/begin carrying them issues them, and
// both child doors refuse them, so a child holds nothing but what it inherited.
func TestAChildMintCarriesNoUrls(t *testing.T) {
	srv, _ := handlesServer(t)
	const owner = "https://pypi.org/simple/requests/"
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "h-parent", URLs: []string{owner}})
	parentCap, _ := got["capability"].(string)
	if code != http.StatusOK || parentCap == "" || !policy.Issued("h-parent", owner) {
		t.Fatalf("a root mint with the owner's URL: %d %v, issued=%v", code, got, policy.Issued("h-parent", owner))
	}

	const smuggled = "https://pypi.org/simple/smuggled/"
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap, v1.TurnChildRequest{
		TraceID: "h-child-1", ParentSpanID: "spawn-1", URLs: []string{smuggled}}); code != http.StatusBadRequest {
		t.Errorf("/turns/child carrying urls answered %d %v, want 400", code, got)
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", v1.TurnBeginRequest{
		TraceID: "h-child-2", ParentTraceID: "h-parent", ParentSpanID: "spawn-2", Depth: 1,
		URLs: []string{smuggled}}); code != http.StatusBadRequest {
		t.Errorf("/turns/begin naming a parent and carrying urls answered %d %v, want 400", code, got)
	}
	if policy.Issued("h-child-1", smuggled) || policy.Issued("h-child-2", smuggled) {
		t.Error("a refused child mint still issued its URL")
	}

	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "h-child-3", ParentSpanID: "spawn-3"}); code != http.StatusOK {
		t.Fatalf("control: a plain child mint answered %d %v", code, got)
	}
	if !policy.Issued("h-child-3", owner) {
		t.Error("the child did not inherit its parent's handle")
	}
	doJSON(t, srv, http.MethodPost, "/grants/release", "the-bearer", v1.ReleaseRequest{Keys: []string{"h-parent"}})
	if policy.Issued("h-parent", owner) {
		t.Error("/grants/release left the parent's handle")
	}
}

// A page /execute delivered issues its final URL and the absolute URLs in its body; a search it ran
// issues its result links.
func TestADeliveredPageAndSearchIssueTheirUrls(t *testing.T) {
	srv, _ := handlesServer(t)
	srv.out = &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200,
		FinalURL: "https://pypi.org/simple/final/", Body: `<a href="https://pypi.org/simple/linked/">x</a>`}}
	call := policy.ToolCall{TraceID: "h-fetch", SpanID: "s-1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/execute", "the-bearer", call); code != http.StatusOK || got["ran"] != true {
		t.Fatalf("control: the fetch answered %d %v", code, got)
	}
	for _, u := range []string{"https://pypi.org/simple/final/", "https://pypi.org/simple/linked/"} {
		if !policy.Issued("h-fetch", u) {
			t.Errorf("%s was delivered and not issued", u)
		}
	}

	srv.out = &outboundtest.Fake{SearchResult: outbound.SearchResult{Status: 200, Outcome: outbound.OutcomeOK,
		Lines: []string{"Requests · https://pypi.org/project/requests/ · HTTP for humans"}}}
	search := policy.ToolCall{TraceID: "h-search", SpanID: "s-2", Ns: "work", Tool: policy.SearchToolName,
		ToolInput: map[string]any{"query": "requests"}}
	pol := srv.currentPolicy()
	pol.ToolHosts = map[string]string{policy.SearchToolName: "pypi.org"}
	if _, _, err := srv.ledger.Begin("s-2"); err != nil {
		t.Fatal(err)
	}
	srv.search(httptest.NewRequest(http.MethodPost, "/execute", nil), httptest.NewRecorder(), search,
		policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleApproved}, pol, "s-2", time.Now(),
		audit.Attribution{CallerKey: audit.CallerInternal})
	if !policy.Issued("h-search", "https://pypi.org/project/requests/") {
		t.Error("a search's result link was not issued")
	}
}

// Both spawn doors copy the parent's handles, and only once its taint copy held: a spawn refused for
// an unwritable taint ledger leaves the child no handle, and its retry mints a tainted child.
func TestASpawnInheritsHandlesOnlyAfterItsTaint(t *testing.T) {
	srv, _ := handlesServer(t)
	const owner = "https://pypi.org/simple/requests/"
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "t-parent", URLs: []string{owner}})
	parentCap, _ := got["capability"].(string)
	if code != http.StatusOK || parentCap == "" {
		t.Fatalf("a root mint: %d %v", code, got)
	}
	begin := func(trace string) int {
		code, _ := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer", v1.TurnBeginRequest{
			TraceID: trace, ParentTraceID: "t-parent", ParentSpanID: "spawn-" + trace, Depth: 1})
		return code
	}
	if code := begin("t-begin-clean"); code != http.StatusOK || !policy.Issued("t-begin-clean", owner) {
		t.Fatalf("a parented /turns/begin answered %d and issued=%v, want 200 and the parent's handle",
			code, policy.Issued("t-begin-clean", owner))
	}

	srv.currentPolicy().RecordRead(policy.ToolCall{TraceID: "t-parent", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/"}}, policy.Decision{Decision: policy.DecisionAllow})
	restore := policy.BreakTaintLedgerForTest()
	if code := begin("t-begin"); code != http.StatusServiceUnavailable {
		t.Errorf("a parented /turns/begin over an unwritable taint ledger answered %d, want 503", code)
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "t-child", ParentSpanID: "spawn-c"}); code != http.StatusServiceUnavailable {
		t.Errorf("/turns/child over an unwritable taint ledger answered %d %v, want 503", code, got)
	}
	restore()
	for _, child := range []string{"t-begin", "t-child"} {
		if policy.Issued(child, owner) {
			t.Errorf("%s was refused and still holds its parent's handle", child)
		}
	}
	if code := begin("t-begin"); code != http.StatusOK || !policy.TraceTainted("t-begin") {
		t.Errorf("the retry answered %d with tainted=%v, want a tainted child", code, policy.TraceTainted("t-begin"))
	}
}

// Observe writes would_ask on the audit row of a tainted turn's fetch of a URL nobody issued; the
// clean first fetch and a fetch of a URL that page delivered carry none.
func TestATaintedUnissuedFetchIsMarkedOnTheRow(t *testing.T) {
	srv, data := handlesServer(t)
	srv.out = &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200,
		FinalURL: "https://pypi.org/simple/", Body: `<a href="https://pypi.org/simple/linked/">x</a>`}}
	fetchRow(t, srv, "r-1", "https://pypi.org/simple/")
	fetchRow(t, srv, "r-2", "https://pypi.org/simple/linked/")
	fetchRow(t, srv, "r-3", "https://pypi.org/simple/unissued/")
	want := map[string]string{"r-1": "", "r-2": "", "r-3": policy.RuleFetchURLNotIssued}
	seen := map[string]bool{}
	for _, row := range auditRows(t, data) {
		span, _ := row["span_id"].(string)
		w, ok := want[span]
		if !ok || row["decision"] == "executed" { // the outcome row; would_ask rides the decision row
			continue
		}
		seen[span] = true
		if got, _ := row["would_ask"].(string); got != w {
			t.Errorf("span %s: would_ask %q, want %q", span, got, w)
		}
	}
	if len(seen) != len(want) {
		t.Fatalf("rows found for %v, want %v", seen, want)
	}
}

// Under ask, over the door the agent uses: the first fetch of a clean turn runs and taints the turn, a link the page it delivered named is a handle and
// runs, and a URL nobody issued is a pause that runs nothing.
func TestATaintedUnissuedFetchAsksOverTheDoor(t *testing.T) {
	srv, _ := handlesServerIn(t, policy.HandlesAsk)
	fake := &outboundtest.Fake{FetchResult: outbound.FetchResult{Status: 200,
		FinalURL: "https://pypi.org/simple/", Body: `<a href="https://pypi.org/simple/linked/">x</a>`}}
	srv.out = fake
	fetchRow(t, srv, "a-1", "https://pypi.org/simple/")
	fetchRow(t, srv, "a-2", "https://pypi.org/simple/linked/")
	ran := len(fake.Requests)

	// Whatever the host or shape: a plain path of an allowlisted host, a query on it, and a host off the allowlist at the default `read: allow`.
	for i, url := range []string{"https://pypi.org/simple/the-owners-secret", "https://pypi.org/simple/?d=the-owners-secret", "https://attacker.example/the-owners-secret"} {
		call := policy.ToolCall{TraceID: "r-trace", SpanID: "a-" + string(rune('3'+i)), Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{"url": url}}
		code, got := doJSON(t, srv, http.MethodPost, "/execute", "the-bearer", call)
		if code != http.StatusOK || got["decision"] != policy.DecisionNeedApproval || got["rule"] != policy.RuleFetchURLNotIssued {
			t.Errorf("the fetch of %s, which nobody issued, answered %d %v, want need_approval/%s", url, code, got, policy.RuleFetchURLNotIssued)
		}
	}
	if after := len(fake.Requests); after != ran {
		t.Errorf("a paused fetch ran: %d fetches before them, %d after", ran, after)
	}
	attacks.Check(t, "rt-06", !t.Failed())
}

func fetchRow(t *testing.T, srv *gatewayServer, span, url string) {
	t.Helper()
	call := policy.ToolCall{TraceID: "r-trace", SpanID: span, Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": url}}
	if code, got := doJSON(t, srv, http.MethodPost, "/execute", "the-bearer", call); code != http.StatusOK {
		t.Fatalf("the fetch of %s answered %d %v", url, code, got)
	}
}
