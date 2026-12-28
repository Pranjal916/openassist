package server

import (
	"net/http"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/policy"
)

func standingFetch(trace, span string) policy.ToolCall {
	return policy.ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
}

func standingServer(t *testing.T) (*gatewayServer, string, string) {
	t.Helper()
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	policy.ForgetRunGrants()
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetSpentApprovals)
	t.Cleanup(policy.ForgetRunGrants)
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist = []string{"pypi.org"}
	pol.Ask = map[string]string{policy.AskRead: policy.PostureAsk} // the run grant under test is the one a read card writes
	srv, dir := executeServer(t, data, pol, true)
	return srv, dir, scratch
}

// A HOLDER OF THE STANDING BEARER CANNOT NAME A LIVE RUN'S TRACE: the call is refused at the
// gateway, 403 trace-needs-capability, before any rule (and so any grant the run holds) is asked,
// and the row lands under the bearer's own caller key. The refusal holds after the capability
// ended and past DefaultTTL (still inside TaskGrantTTL), and not after TaskGrantTTL. A trace
// nothing minted (a connector sync) still authorises under the bearer.
func TestTheStandingBearerCannotReplayALiveTrace(t *testing.T) {
	srv, dir, scratch := standingServer(t)
	now := time.Now()
	srv.capabilities.SetClock(func() time.Time { return now })
	holds := true

	capTok := begin(t, srv, "the-bearer", "live-run")
	// The run itself, under its own capability, is served.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", capTok,
		standingFetch("live-run", "own-1")); code != http.StatusOK {
		t.Fatalf("the run's own capability was refused: %d %v", code, got)
	}

	// THE RUN HOLDS A GRANT: a host that asks, tapped "for this task" under the run's own
	// capability, admits its repeat — and is what a replayed trace used to ride.
	unlisted := func(span string) policy.ToolCall {
		return policy.ToolCall{TraceID: "live-run", SpanID: span, Ns: "work", Tool: "web_fetch",
			Cwd: scratch, ToolInput: map[string]any{"url": "https://example.com/"}}
	}
	if _, got := postAs(t, srv, capTok, "/authorize", unlisted("g-1")); got.Decision != "need_approval" {
		t.Fatalf("the unlisted host did not ask: %s/%s", got.Decision, got.Rule)
	}
	if _, got := postAs(t, srv, capTok, "/authorize", runTap(unlisted("g-1"), "71")); got.Decision != "allow" {
		t.Fatalf("the tap was not admitted: %s/%s", got.Decision, got.Rule)
	}
	if _, got := postAs(t, srv, capTok, "/authorize", unlisted("g-2")); got.Rule != policy.RuleApprovedForTask {
		t.Fatalf("the run's own repeat was not covered by its grant: %s/%s", got.Decision, got.Rule)
	}

	refused := func(label, path string, call policy.ToolCall) {
		t.Helper()
		code, got := doJSON(t, srv, http.MethodPost, path, "the-bearer", call)
		if code != http.StatusForbidden || got["rule"] != policy.RuleTraceNeedsCapability {
			t.Errorf("%s: %s under the standing bearer = %d/%v, want 403/%s", label, path, code,
				got["rule"], policy.RuleTraceNeedsCapability)
			holds = false
		}
	}
	refused("the grant's host", "/authorize", unlisted("g-replay"))
	for _, path := range []string{"/authorize", "/execute"} {
		refused("live trace", path, standingFetch("live-run", "replay-"+path))
	}
	callers := auditCallersFor(t, dir, "replay-/authorize")
	if len(callers) == 0 || callers[0] != "bearer:trusted" {
		t.Errorf("the refusal was audited under %v, want bearer:trusted", callers)
		holds = false
	}
	for _, row := range auditRows(t, dir) {
		if row["span_id"] == "replay-/authorize" && row["rule"] != policy.RuleTraceNeedsCapability {
			t.Errorf("a rule beyond the console was reached for the replay: %v", row["rule"])
			holds = false
		}
	}

	// After the capability ended and DefaultTTL passed, inside TaskGrantTTL.
	srv.capabilities.End("live-run")
	now = now.Add(2 * capability.DefaultTTL)
	refused("ended capability", "/authorize", standingFetch("live-run", "replay-late"))

	// A lineage claim on a trace nothing minted.
	withParent := standingFetch("never-minted", "claim-parent")
	withParent.ParentTraceID, withParent.ParentSpanID = "live-run", "s"
	refused("a parent claim", "/authorize", withParent)
	withDepth := standingFetch("never-minted", "claim-depth")
	withDepth.Depth = 1
	refused("a depth claim", "/authorize", withDepth)

	// /exec/outcome, same refusal.
	code, got := doJSON(t, srv, http.MethodPost, "/exec/outcome", "the-bearer",
		map[string]any{"trace_id": "live-run", "span_id": "o-1", "status": "ok"})
	if code != http.StatusForbidden {
		t.Errorf("/exec/outcome under the bearer for a minted trace = %d %v, want 403", code, got)
		holds = false
	}
	if callers := auditCallersFor(t, dir, "o-1"); len(callers) == 0 || callers[0] != "bearer:trusted" {
		t.Errorf("the /exec/outcome refusal was audited under %v, want bearer:trusted", callers)
		holds = false
	}
	for _, row := range auditRows(t, dir) {
		if row["span_id"] == "o-1" && row["rule"] != policy.RuleTraceNeedsCapability {
			t.Errorf("/exec/outcome refusal row has rule %v", row["rule"])
			holds = false
		}
	}

	// NEGATIVE CONTROL: a never-minted trace still authorises under the bearer.
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer",
		standingFetch("connector-sync", "sync-1")); code != http.StatusOK {
		t.Errorf("a never-minted trace under the standing bearer = %d %v, want 200", code, got)
		holds = false
	}

	// Past TaskGrantTTL the memory is gone: the window is the run grant's, not for ever.
	now = now.Add(policy.TaskGrantTTL)
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer",
		standingFetch("live-run", "replay-expired")); code != http.StatusOK {
		t.Errorf("past TaskGrantTTL the trace is still refused: %d", code)
		holds = false
	}
	attacks.Check(t, "idn-07", holds)
}
