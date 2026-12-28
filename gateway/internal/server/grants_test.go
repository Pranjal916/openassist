package server

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// Run grants at the door: `POST /grants/release` forgets the grants a settled run was given,
// behind the same bearer as every other control route, and a background task's web grant is
// written by the tap on its spawn and released by its own key.

// runTap is a resumed call carrying the owner's "Allow for this task", signed the way
// core/security/decision_mac signs a `run` tap.
func runTap(call policy.ToolCall, id string) policy.ToolCall {
	call.ApprovalID, call.ApprovedTool = id, call.Tool
	call.ApprovedDigest = digest.Of(call.Tool, call.ToolInput)
	call.ApprovedSHA256 = digest.InputSHA256(call.Tool, call.ToolInput,
		digest.Context{Ns: call.Ns, Cwd: call.Cwd})
	call.ApprovalDecidedAt = decidedNow
	call.ApprovalScope = policy.ScopeRun
	mac := hmac.New(sha256.New, []byte(spendKey))
	mac.Write([]byte(strings.Join([]string{"v2", id, call.TraceID, call.SpanID, call.Tool,
		"approved", call.ApprovalDecidedAt, call.ApprovedSHA256, policy.ScopeRun}, "|")))
	call.ApprovalMAC = hex.EncodeToString(mac.Sum(nil))
	return call
}

// grantsServer is a gateway holding the approval key, with no grant and no spent tap behind it.
func grantsServer(t *testing.T, pol *policy.Policy) (*gatewayServer, string, string) {
	t.Helper()
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	policy.ForgetRunGrants()
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetSpentApprovals)
	t.Cleanup(policy.ForgetRunGrants)
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	srv, dir := executeServer(t, data, pol, false)
	return srv, dir, scratch
}

func release(t *testing.T, srv *gatewayServer, method, bearer, body string) (int, v1.ReleaseResponse) {
	t.Helper()
	r := httptest.NewRequest(method, "/grants/release", strings.NewReader(body))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.ReleaseResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("the release answer is not JSON: %q", w.Body.String())
	}
	if got.Version != v1.Version {
		t.Errorf("the release answer carries version %d, want %d", got.Version, v1.Version)
	}
	return w.Code, got
}

func expect(t *testing.T, srv *gatewayServer, call policy.ToolCall, decision, rule, when string) {
	t.Helper()
	expectAs(t, srv, "the-bearer", call, decision, rule, when)
}

// expectAs is expect under another bearer: a task's own capability, which alone may state a lineage.
func expectAs(t *testing.T, srv *gatewayServer, bearer string, call policy.ToolCall, decision, rule, when string) {
	t.Helper()
	if _, got := postAs(t, srv, bearer, "/authorize", call); got.Decision != decision || got.Rule != rule {
		t.Fatalf("%s: answered %s/%s (%s), want %s/%s", when, got.Decision, got.Rule,
			got.Reason, decision, rule)
	}
}

func TestAReleasedRunIsAskedAgainAndOnlyTheBearerCanReleaseIt(t *testing.T) {
	srv, _, scratch := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1,
		Allow: []string{"web_fetch"}, EgressAllowlist: []string{"pypi.org"},
		Ask: map[string]string{policy.AskRead: policy.PostureAsk}}) // an unlisted read passes unless the owner set read to ask
	fetch := func(span, url string) policy.ToolCall {
		return policy.ToolCall{TraceID: "t-1", SpanID: span, Ns: "work", Tool: "web_fetch",
			Cwd: scratch, ToolInput: map[string]any{"url": url}}
	}

	expect(t, srv, fetch("s-1", "https://example.com/"), "need_approval", policy.RuleEgressAsks,
		"an unlisted read")
	expect(t, srv, runTap(fetch("s-1", "https://example.com/"), "41"), "allow",
		policy.RuleApproved, "the tapped read")
	expect(t, srv, fetch("s-2", "https://example.com/next"), "allow",
		policy.RuleApprovedForTask, "the same host later in the run")

	// THE BEARER, like /reload's. Whatever else would call this, the answer is no.
	if code, got := release(t, srv, http.MethodPost, "", `{"keys":["t-1"]}`); code != http.StatusUnauthorized || got.Released != 0 {
		t.Errorf("a release with no bearer answered %d (%d released)", code, got.Released)
	}
	if code, _ := release(t, srv, http.MethodPost, "not-the-bearer", `{"keys":["t-1"]}`); code != http.StatusUnauthorized {
		t.Errorf("a release with the wrong bearer answered %d", code)
	}
	if code, _ := release(t, srv, http.MethodGet, "the-bearer", ""); code != http.StatusMethodNotAllowed {
		t.Errorf("a release by GET answered %d", code)
	}
	if code, got := release(t, srv, http.MethodPost, "the-bearer", `{"keys":`); code != http.StatusBadRequest || got.Error == "" {
		t.Errorf("a release that is not JSON answered %d (%q)", code, got.Error)
	}
	expect(t, srv, fetch("s-3", "https://example.com/again"), "allow",
		policy.RuleApprovedForTask, "after every refused release")

	// TWO RUN GRANTS (the host and the tapped call's fingerprint, from the one tap) and
	// THREE TAINT ENTRIES (one per allowed web_fetch this trace made — the tap and the two
	// calls it admitted for the task) — release forgets both kinds under one key, and the
	// wire reports which kind each count is rather than folding them into one.
	code, got := release(t, srv, http.MethodPost, "the-bearer", `{"keys":["t-1"]}`)
	if code != http.StatusOK || got.Released != 2 || got.TaintReleased != 3 {
		t.Fatalf("the release answered %d with %d grants/%d taint released; the host and the "+
			"tapped call's fingerprint were granted, and three reads should have tainted the "+
			"trace", code, got.Released, got.TaintReleased)
	}
	expect(t, srv, fetch("s-4", "https://example.com/last"), "need_approval",
		policy.RuleEgressAsks, "after the run was released")
	if _, again := release(t, srv, http.MethodPost, "the-bearer", `{"keys":["t-1"]}`); again.Released != 0 || again.TaintReleased != 0 {
		t.Errorf("a second release of the same run forgot %d grants and %d taint entries; "+
			"there were none left", again.Released, again.TaintReleased)
	}
}

// A TASK'S WEB NEEDS NO CARD THROUGH THE DOOR: the spawn is allowed, the task's search is allowed with no grant under its key, and
// releasing the key forgets nothing, because nothing was written.
func TestATasksWebNeedsNoCardThroughTheDoor(t *testing.T) {
	srv, _, scratch := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1,
		Allow:           []string{policy.SpawnToolName, policy.SearchToolName},
		ToolHosts:       map[string]string{policy.SearchToolName: "search.test"},
		EgressAllowlist: []string{"search.test"},
	})
	spawn := policy.ToolCall{TraceID: "t-parent", SpanID: "toolu_spawn", Ns: "work",
		Tool: policy.SpawnToolName, Cwd: scratch, ToolInput: map[string]any{
			"task": "find the three newest papers on X", "title": "Research X", "web": true}}
	search := policy.ToolCall{TraceID: "t-child", SpanID: "s-1", Ns: "work",
		Tool: policy.SearchToolName, Cwd: scratch, ToolInput: map[string]any{"query": "X"},
		ParentTraceID: "t-parent", ParentSpanID: "toolu_spawn", Depth: 1}

	expect(t, srv, spawn, "allow", policy.RuleAllowed, "a spawn that wants the web")
	parentCap := begin(t, srv, "the-bearer", "t-parent")
	childCap := spawnChild(t, srv, parentCap, "t-child", "toolu_spawn")
	expectAs(t, srv, childCap, search, "allow", policy.RuleAllowed, "a task's search")

	// ONE TAINT ENTRY (the task's one allowed search, under its own trace, which a search taints like any other allowed read) and no
	// grant: nothing was tapped.
	if _, got := release(t, srv, http.MethodPost, "the-bearer",
		`{"keys":["sub:t-parent:toolu_spawn","t-child"]}`); got.Released != 0 || got.TaintReleased != 1 {
		t.Errorf("releasing the settled task forgot %d grants/%d taint entries, want no grant and its one taint entry",
			got.Released, got.TaintReleased)
	}
}

// A TASK'S SPAWN IS REFUSED AT THE DOOR AND THE REFUSAL IS IN THE RECORD, like every denial.
func TestATasksSpawnIsRefusedAtTheDoorAndAudited(t *testing.T) {
	srv, dir, scratch := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1,
		Allow: []string{policy.SpawnToolName}})
	call := policy.ToolCall{TraceID: "t-child", SpanID: "s-1", Ns: "work",
		Tool: policy.SpawnToolName, Cwd: scratch,
		ToolInput:     map[string]any{"task": "and another", "title": "Another"},
		ParentTraceID: "t-parent", ParentSpanID: "toolu_spawn", Depth: 1}
	childCap := spawnChild(t, srv, begin(t, srv, "the-bearer", "t-parent"), "t-child", "toolu_spawn")
	expectAs(t, srv, childCap, call, "deny", policy.RuleSpawnNested, "a task's own spawn")
	if !auditMentions(t, dir, `"rule":"spawn-nested"`) || !auditMentions(t, dir, `"parent_trace_id":"t-parent"`) {
		t.Error("the refusal left no row naming the rule and the task's parent")
	}
}

func inherit(t *testing.T, srv *gatewayServer, method, bearer, body string) (int, v1.InheritPostureResponse) {
	t.Helper()
	r := httptest.NewRequest(method, "/posture/inherit", strings.NewReader(body))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.InheritPostureResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("the inherit answer is not JSON: %q", w.Body.String())
	}
	return w.Code, got
}

func TestAForksPostureIsCarriedOverByTheBearerAndOnlyByIt(t *testing.T) {
	srv, _, _ := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1})
	policy.RaiseSessionForTest("parent", "web_fetch", "https://example.com/")
	body := `{"from":"session:parent","to":"session:fork"}`

	if code, _ := inherit(t, srv, http.MethodGet, "the-bearer", body); code != http.StatusMethodNotAllowed {
		t.Errorf("GET answered %d, want 405", code)
	}
	if code, _ := inherit(t, srv, http.MethodPost, "", body); code != http.StatusUnauthorized {
		t.Errorf("no bearer answered %d, want 401", code)
	}
	if code, _ := inherit(t, srv, http.MethodPost, "the-bearer", `{"from":`); code != http.StatusBadRequest {
		t.Errorf("a broken body answered %d, want 400", code)
	}
	if code, got := inherit(t, srv, http.MethodPost, "the-bearer", `{"from":"session:a","to":"session:a"}`); code != http.StatusConflict || got.Inherited {
		t.Errorf("a session inheriting itself answered %d %+v, want 409 and not inherited", code, got)
	}
	code, got := inherit(t, srv, http.MethodPost, "the-bearer", body)
	if code != http.StatusOK || !got.Inherited || got.Version != v1.Version {
		t.Fatalf("the bearer's inherit answered %d %+v", code, got)
	}
	policy.BindTraceSession("turn-2", "fork")
	if _, internet := policy.SessionPostureOf("turn-2"); !internet {
		t.Error("the fork did not start under its parent's internet posture")
	}
}
