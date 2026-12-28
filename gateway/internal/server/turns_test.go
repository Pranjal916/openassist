package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// turnsServer is a gateway holding the ordinary bearer, with a short turn grace that a test
// crosses by advancing a fakeCapabilityClock, not by sleeping. Returns the data dir (for audit reads) and the
// scratch dir the policy grants "work" (for a Write call that must stay contained).
func turnsServer(t *testing.T, grace time.Duration) (*gatewayServer, string, string) {
	t.Helper()
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist, pol.MaxSubagentDepth = []string{"pypi.org"}, 1
	pol.Ask = map[string]string{policy.AskRead: policy.PostureAsk} // the run grant under test is the one a read card writes
	srv, dir := executeServer(t, data, pol, false)
	srv.turnGrace = grace
	return srv, dir, scratch
}

func doJSON(t *testing.T, srv *gatewayServer, method, path, bearer string, body any) (int, map[string]any) {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatalf("encoding the body: %v", err)
	}
	r := httptest.NewRequest(method, path, strings.NewReader(string(raw)))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("decoding %s %s's response %q: %v", method, path, w.Body.String(), err)
	}
	return w.Code, got
}

func begin(t *testing.T, srv *gatewayServer, bearer, trace string) string {
	t.Helper()
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", bearer,
		v1.TurnBeginRequest{TraceID: trace})
	if code != http.StatusOK {
		t.Fatalf("/turns/begin for %q answered %d: %v", trace, code, got)
	}
	cap, _ := got["capability"].(string)
	if cap == "" {
		t.Fatalf("/turns/begin for %q minted no capability: %v", trace, got)
	}
	return cap
}

// beginWithLineage is /turns/begin the way a resume across a restart calls it: the trusted
// caller states the full lineage itself, rather than leaning on the store's own memory.
func beginWithLineage(t *testing.T, srv *gatewayServer, bearer, trace, parentTrace,
	parentSpan string, depth int) string {
	t.Helper()
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", bearer, v1.TurnBeginRequest{
		TraceID: trace, ParentTraceID: parentTrace, ParentSpanID: parentSpan, Depth: depth})
	if code != http.StatusOK {
		t.Fatalf("/turns/begin for %q answered %d: %v", trace, code, got)
	}
	cap, _ := got["capability"].(string)
	if cap == "" {
		t.Fatalf("/turns/begin for %q minted no capability: %v", trace, got)
	}
	return cap
}

func authorizeCall(trace string) policy.ToolCall {
	return policy.ToolCall{TraceID: trace, SpanID: "s-1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
}

// A MINTED CAPABILITY OPENS /authorize AND /execute FOR ITS OWN TRACE.
func TestACapabilityOpensAuthorizeAndExecuteForItsOwnTrace(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	cap := begin(t, srv, "the-bearer", "t-1")

	code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, authorizeCall("t-1"))
	if code != http.StatusOK {
		t.Fatalf("/authorize under the capability answered %d: %v", code, got)
	}
	decision, _ := got["decision"].(string)
	if decision == "" {
		t.Errorf("no decision came back: %v", got)
	}
}

// /execute ALSO OPENS TO A CAPABILITY, bound the same way /authorize is — named coverage
// for Copilot's own finding: a gateway built with no execution ledger answers
// `broker-unavailable` before the trace binding is even asked, so this needs a ledger.
func TestACapabilityOpensAndIsBoundOnExecuteToo(t *testing.T) {
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist = []string{"pypi.org"}
	srv, _ := executeServer(t, data, pol, true)

	cap := begin(t, srv, "the-bearer", "t-1")
	code, got := doJSON(t, srv, http.MethodPost, "/execute", cap, authorizeCall("t-1"))
	if code != http.StatusOK {
		t.Fatalf("/execute under the capability for its own trace answered %d: %v", code, got)
	}
	if _, refused := got["rule"].(string); refused && got["rule"] == policy.RuleTraceNotYours {
		t.Fatalf("a call under its own trace was refused trace-not-yours: %v", got)
	}

	code, got = doJSON(t, srv, http.MethodPost, "/execute", cap, authorizeCall("t-2"))
	if code != http.StatusForbidden || got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("/execute for a mismatched trace answered %d/%v, want 403/trace-not-yours",
			code, got["rule"])
	}
}

// TestACapabilityIsRefusedForAnyTraceButItsOwn is `attack_test.go`'s named waiver for
// `trace-not-yours`: a capability bound to a different trace is 403, never 401 — the
// bearer is real, and the caller should not be told to go and find a better one.
func TestACapabilityIsRefusedForAnyTraceButItsOwn(t *testing.T) {
	srv, dir, _ := turnsServer(t, 30*time.Second)
	cap := begin(t, srv, "the-bearer", "t-1")

	code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, authorizeCall("t-2"))
	if code != http.StatusForbidden {
		t.Fatalf("/authorize for a mismatched trace answered %d, want 403: %v", code, got)
	}
	if got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("rule = %v, want %q", got["rule"], policy.RuleTraceNotYours)
	}
	// THE OFFENDER'S OWN TRACE IS NAMED, so the row reads "t-1 tried to reach t-2",
	// never just "t-2 was touched by something".
	if reason, _ := got["reason"].(string); !strings.Contains(reason, "t-1") {
		t.Errorf("the refusal does not name the capability's own trace: %q", reason)
	}

	// AND THE REFUSAL IS A DENY ROW, not a silent 403: every refusal on this endpoint is
	// audited, trace binding included.
	trail := readLastAuditLine(t, dir)
	if trail["rule"] != policy.RuleTraceNotYours || trail["decision"] != policy.DecisionDeny {
		t.Errorf("the audit row is %v, want a deny carrying %q", trail, policy.RuleTraceNotYours)
	}
}

// A CAPABILITY ALSO BINDS LINEAGE, NOT ONLY THE TRACE: a caller cannot assert a different
// parent to reach a grant or a taint entry bound to someone else's run.
func TestACapabilityBindsTheParentItWasMintedUnderToo(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "parent")
	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "child", ParentSpanID: "span-1"})
	if code != http.StatusOK {
		t.Fatalf("/turns/child answered %d: %v", code, got)
	}
	childCap, _ := got["capability"].(string)

	callAs := func(trace, parent, parentSpan string) policy.ToolCall {
		call := authorizeCall(trace)
		call.ParentTraceID = parent
		call.ParentSpanID = parentSpan
		return call
	}

	// THE CHILD'S OWN LINEAGE IS ADMITTED.
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", childCap,
		callAs("child", "parent", "span-1")); code != http.StatusOK {
		t.Errorf("the child's own trace, parent and span were refused: %d", code)
	}
	// A DIFFERENT CLAIMED PARENT IS REFUSED, even though the trace_id is the child's own.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", childCap,
		callAs("child", "someone-elses-run", "span-1")); code != http.StatusForbidden ||
		got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("a forged parent_trace_id was admitted: %d/%v", code, got["rule"])
	}
	// A DIFFERENT CLAIMED PARENT SPAN IS REFUSED TOO, even with the right parent trace —
	// the span is this child's own lineage, not a detail the parent's capability settles.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", childCap,
		callAs("child", "parent", "someone-elses-span")); code != http.StatusForbidden ||
		got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("a forged parent_span_id was admitted: %d/%v", code, got["rule"])
	}
	// A ROOT CAPABILITY (no parent) REFUSES ANY CLAIMED PARENT — depth 0 is all it may be.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parentCap,
		callAs("parent", "anything", "")); code != http.StatusForbidden ||
		got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("a root capability admitted a claimed parent: %d/%v", code, got["rule"])
	}
}

// MINTING AGAIN FOR A TRACE ENDS THE EARLIER CAPABILITY — the resume path.
func TestBeginAgainEndsTheEarlierCapabilityAtTheGateway(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	first := begin(t, srv, "the-bearer", "t-1")
	second := begin(t, srv, "the-bearer", "t-1")

	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", first, authorizeCall("t-1")); code != http.StatusUnauthorized {
		t.Errorf("the earlier capability still authenticates: %d", code)
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", second, authorizeCall("t-1")); code != http.StatusOK {
		t.Errorf("the fresh capability does not authenticate: %d", code)
	}
}

// /turns/end STARTS A GRACE WINDOW: a capability keeps answering inside it and is refused
// once the capability clock has carried past it.
func TestTurnsEndRefusesTheCapabilityOnlyAfterItsGrace(t *testing.T) {
	srv, _, _ := turnsServer(t, 50*time.Millisecond)
	clock := fakeCapabilityClock(t, srv)
	cap := begin(t, srv, "the-bearer", "t-1")

	if code, got := doJSON(t, srv, http.MethodPost, "/turns/end", "the-bearer",
		v1.TurnEndRequest{TraceID: "t-1"}); code != http.StatusOK || got["ended"] != float64(1) {
		t.Fatalf("/turns/end answered %d %v, want 200 {ended:1}", code, got)
	}

	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", cap, authorizeCall("t-1")); code != http.StatusOK {
		t.Errorf("refused inside its own grace window: %d", code)
	}
	clock.Advance(srv.turnGrace + time.Second)
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", cap, authorizeCall("t-1")); code != http.StatusUnauthorized {
		t.Errorf("still authenticates past its grace window: %d", code)
	}
}

// /turns/end RELEASES NOTHING BUT THE CAPABILITY ITSELF — a run's grants and a trace's
// taint keep whatever release path and TTL they have everywhere else, even long past the
// turn's own grace: otherwise a parked run's "Allow for this task" would stop covering it
// after its first card, and a tainted read would wash out the moment the grace passed.
func TestTurnsEndReleasesNoRunGrantOrTaintEvenPastItsGrace(t *testing.T) {
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	policy.ForgetRunGrants()
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetSpentApprovals)
	t.Cleanup(policy.ForgetRunGrants)
	t.Cleanup(policy.ForgetTaint)

	srv, _, scratch := turnsServer(t, 50*time.Millisecond)
	clock := fakeCapabilityClock(t, srv)
	cap := begin(t, srv, "the-bearer", "t-1")

	fetch := func(span string) policy.ToolCall {
		return policy.ToolCall{TraceID: "t-1", SpanID: span, Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": "https://example.com/"}}
	}
	// A RUN GRANT: asked, tapped with a run-scoped approval, which admits a repeat.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, fetch("s-1")); code != http.StatusOK ||
		got["decision"] != "need_approval" {
		t.Fatalf("the first unlisted fetch did not ask: %d %v", code, got)
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, runTap(fetch("s-1"), "91")); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the tapped fetch was not allowed: %d %v", code, got)
	}
	// A TAINT ENTRY: that same allowed fetch is a read, so a write right after it asks.
	write := policy.ToolCall{TraceID: "t-1", SpanID: "s-2", Ns: "work", Tool: "Write",
		Cwd: scratch, ToolInput: map[string]any{
			"file_path": filepath.Join(scratch, "x.txt"), "content": "x"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, write); code != http.StatusOK ||
		got["decision"] != "need_approval" || got["rule"] != policy.RuleTaintedTurnAsks {
		t.Fatalf("the write after a tainting read did not ask: %d %v", code, got)
	}

	doJSON(t, srv, http.MethodPost, "/turns/end", "the-bearer", v1.TurnEndRequest{TraceID: "t-1"})
	// CONTROL: inside its grace the ended capability still answers; only the clock carrying past it kills it.
	// Probed with /turns/check, which changes no state (an /authorize here would re-taint the trace
	// and hide a /turns/end that releases it).
	check := func() (int, map[string]any) {
		return doJSON(t, srv, http.MethodPost, "/turns/check", "the-bearer", v1.TurnCheckRequest{Capability: cap})
	}
	if code, got := check(); code != http.StatusOK || got["ok"] != true {
		t.Fatalf("the capability was refused before its grace passed: %d %v", code, got)
	}
	clock.Advance(srv.turnGrace + time.Second)
	if code, got := check(); code != http.StatusOK || got["ok"] != false {
		t.Fatalf("the capability still authenticates past its grace: %d %v", code, got)
	}

	// ASKED OF THE POLICY NOW: the capability is dead, but the state it left is about the TRACE.
	// (The standing bearer is refused a minted trace — see standing_test.go.)
	if got := srv.currentPolicy().Authorize(fetch("s-3")); got.Decision != policy.DecisionAllow ||
		got.Rule != policy.RuleApprovedForTask {
		t.Errorf("the run grant was released by /turns/end + grace: %v", got)
	}
	if got := srv.currentPolicy().Authorize(write); got.Decision != policy.DecisionNeedApproval ||
		got.Rule != policy.RuleTaintedTurnAsks {
		t.Errorf("the taint was released by /turns/end + grace: %v", got)
	}
}

// /turns/check IS HOSTD'S OWN INTROSPECTION, behind the gateway's bearer and never cached
// by this gateway — it answers fresh for a live capability and for an ended one alike.
func TestTurnsCheckAnswersLiveness(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	cap := begin(t, srv, "the-bearer", "t-1")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/check", "the-bearer",
		v1.TurnCheckRequest{Capability: cap})
	if code != http.StatusOK || got["ok"] != true || got["trace_id"] != "t-1" {
		t.Fatalf("/turns/check on a live capability answered %d %v", code, got)
	}

	code, got = doJSON(t, srv, http.MethodPost, "/turns/check", "the-bearer",
		v1.TurnCheckRequest{Capability: "not-a-real-token"})
	if code != http.StatusOK || got["ok"] != false {
		t.Errorf("/turns/check on a bogus token answered %d %v, want ok:false", code, got)
	}

	// NEVER THE GATEWAY TOKEN ITSELF: /turns/check is a TRUSTED-caller route, and the
	// trusted token is not a capability to be checked as one.
	code, _ = doJSON(t, srv, http.MethodPost, "/turns/check", "", v1.TurnCheckRequest{Capability: cap})
	if code != http.StatusUnauthorized {
		t.Errorf("/turns/check with no bearer answered %d, want 401", code)
	}
}
func readLastAuditLine(t *testing.T, dataDir string) map[string]any {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dataDir, "audit", "gateway-*.jsonl"))
	if err != nil || len(matches) == 0 {
		t.Fatalf("no audit files under %s: %v", dataDir, err)
	}
	var last map[string]any
	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("reading %s: %v", path, err)
		}
		for _, line := range strings.Split(strings.TrimSpace(string(body)), "\n") {
			if line == "" {
				continue
			}
			var row map[string]any
			if err := json.Unmarshal([]byte(line), &row); err == nil {
				last = row
			}
		}
	}
	if last == nil {
		t.Fatal("no audit lines were written")
	}
	return last
}
