package server

import (
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// /turns/child TAKES THE PARENT'S LIVE CAPABILITY AS ITS BEARER, never the gateway's token,
// and does NOT die when the parent does: a background task outlives the leg that spawned it.
func TestTurnsChildMintsForAFreshTraceAndOutlivesTheParentsEnd(t *testing.T) {
	srv, _, _ := turnsServer(t, 50*time.Millisecond)
	clock := fakeCapabilityClock(t, srv)
	parentCap := begin(t, srv, "the-bearer", "parent")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "child", ParentSpanID: "span-1"})
	if code != http.StatusOK {
		t.Fatalf("/turns/child answered %d: %v", code, got)
	}
	childCap, _ := got["capability"].(string)
	if childCap == "" {
		t.Fatal("/turns/child minted no capability")
	}

	childCall := func() policy.ToolCall {
		call := authorizeCall("child")
		call.ParentTraceID = "parent"
		call.ParentSpanID = "span-1"
		return call
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", childCap, childCall()); code != http.StatusOK {
		t.Errorf("the child capability does not open /authorize for its own trace")
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", childCap, authorizeCall("parent")); code != http.StatusForbidden {
		t.Errorf("the child capability authorised the parent's own trace")
	}

	// THE GATEWAY'S TOKEN IS NOT A LIVE CAPABILITY: /turns/child refuses it as a bearer,
	// same as any other caller with no capability at all.
	if code, _ := doJSON(t, srv, http.MethodPost, "/turns/child", "the-bearer",
		v1.TurnChildRequest{TraceID: "other-child"}); code != http.StatusUnauthorized {
		t.Errorf("the gateway's own token minted a child capability: %d", code)
	}

	// ENDING THE PARENT DOES NOT END THE CHILD, even past the parent's own grace: the
	// child's own capability answers for exactly as long as it was minted for.
	doJSON(t, srv, http.MethodPost, "/turns/end", "the-bearer", v1.TurnEndRequest{TraceID: "parent"})
	// CONTROL: the parent's own capability still answers inside its grace, and is refused once the clock passes it.
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, authorizeCall("parent")); code != http.StatusOK {
		t.Fatalf("the parent capability was refused before its grace passed: %d", code)
	}
	clock.Advance(srv.turnGrace + time.Second)
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, authorizeCall("parent")); code != http.StatusUnauthorized {
		t.Fatalf("the parent capability still authenticates past its grace: %d", code)
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", childCap, childCall()); code != http.StatusOK {
		t.Errorf("the child capability was ended by its parent's own /turns/end: %d", code)
	}
}

// /turns/child REFUSES TO MINT FOR A TRACE THIS GATEWAY ALREADY KNOWS — a live capability of
// its own (a hijacked turn naming a victim's trace to inherit its grants) or just run state
// the policy engine remembers from a capability that is long gone.
func TestTurnsChildRefusesAnAlreadyKnownTrace(t *testing.T) {
	srv, _, _ := turnsServer(t, 50*time.Millisecond)
	clock := fakeCapabilityClock(t, srv)
	parentCap := begin(t, srv, "the-bearer", "parent")
	victimCap := begin(t, srv, "the-bearer", "victim")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "victim", ParentSpanID: "span-1"})
	if code != http.StatusConflict {
		t.Fatalf("/turns/child for a live trace answered %d, want 409: %v", code, got)
	}
	// AND THE VICTIM'S OWN CAPABILITY STILL CHECKS LIVE — the attempt minted nothing and
	// revoked nothing.
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", victimCap, authorizeCall("victim")); code != http.StatusOK {
		t.Errorf("the victim's capability was revoked by a refused /turns/child: %d", code)
	}

	// A TRACE WITH RUN STATE BUT NO LIVE CAPABILITY IS ALSO KNOWN. Mint and end one, leave
	// a taint behind, and a later child mint for the same trace id is still refused.
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	settledCap := begin(t, srv, "the-bearer", "settled")
	doJSON(t, srv, http.MethodPost, "/authorize", settledCap, authorizeCall("settled"))
	doJSON(t, srv, http.MethodPost, "/turns/end", "the-bearer", v1.TurnEndRequest{TraceID: "settled"})
	// CONTROL: the ended capability answers until the clock carries past its grace, so what refuses the
	// mint below is the run state left behind, not a capability that is still live.
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", settledCap, authorizeCall("settled")); code != http.StatusOK {
		t.Fatalf("the settled capability was refused before its grace passed: %d", code)
	}
	clock.Advance(srv.turnGrace + time.Second)
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", settledCap, authorizeCall("settled")); code != http.StatusUnauthorized {
		t.Fatalf("the settled capability still authenticates past its grace: %d", code)
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "settled", ParentSpanID: "span-1"}); code != http.StatusConflict {
		t.Errorf("/turns/child for a trace with run state answered %d, want 409: %v", code, got)
	}

	// A GENUINELY FRESH TRACE STILL MINTS.
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "brand-new", ParentSpanID: "span-1"}); code != http.StatusOK {
		t.Errorf("/turns/child for a fresh trace answered %d, want 200: %v", code, got)
	}
}

// /turns/child REQUIRES parent_span_id: the one piece of a child's own lineage the parent's
// capability does not already carry.
func TestTurnsChildRequiresAParentSpanID(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "parent")

	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "child"}); code != http.StatusBadRequest {
		t.Errorf("/turns/child with no parent_span_id answered %d, want 400: %v", code, got)
	}
}

// A SIBLING'S SPAN IS NOT A SHARED LINEAGE: two tasks spawned from the same parent trace,
// each under its own spawning span, are bound to that span alone — one cannot claim to be
// the other, and refusing the forgery leaves the real sibling's own capability untouched.
func TestASiblingsCapabilityCannotClaimAnothersSpawningSpan(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "parent")

	_, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "sibling-a", ParentSpanID: "span-a"})
	siblingACap, _ := got["capability"].(string)
	_, got = doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "sibling-b", ParentSpanID: "span-b"})
	siblingBCap, _ := got["capability"].(string)
	if siblingACap == "" || siblingBCap == "" {
		t.Fatal("/turns/child minted no capability for one of the siblings")
	}

	claimB := func() policy.ToolCall {
		call := authorizeCall("sibling-a")
		call.ParentTraceID = "parent"
		call.ParentSpanID = "span-b" // THE FORGERY: A's own capability, claiming B's span.
		return call
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", siblingACap, claimB()); code != http.StatusForbidden ||
		got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("sibling A's capability claimed sibling B's own span: %d/%v", code, got["rule"])
	}

	// THE REAL SIBLING'S OWN CAPABILITY, presenting its OWN span, is unaffected.
	trueB := func() policy.ToolCall {
		call := authorizeCall("sibling-b")
		call.ParentTraceID = "parent"
		call.ParentSpanID = "span-b"
		return call
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", siblingBCap, trueB()); code != http.StatusOK {
		t.Errorf("sibling B's own capability was refused its own span: %d", code)
	}
}

// A RE-MINT ACROSS A RESTART STATES ITS OWN LINEAGE: /turns/begin takes it directly, and the
// resulting capability admits its own span and refuses a sibling's, same as above.
func TestARestartedGatewaysReMintStatesItsOwnLineage(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	cap := beginWithLineage(t, srv, "the-bearer", "resumed-child", "parent", "span-1", 1)

	ownSpan := func() policy.ToolCall {
		call := authorizeCall("resumed-child")
		call.ParentTraceID = "parent"
		call.ParentSpanID = "span-1"
		return call
	}
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", cap, ownSpan()); code != http.StatusOK {
		t.Error("a re-mint stating its own lineage was refused its own span")
	}

	siblingsSpan := func() policy.ToolCall {
		call := authorizeCall("resumed-child")
		call.ParentTraceID = "parent"
		call.ParentSpanID = "a-siblings-span"
		return call
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", cap, siblingsSpan()); code != http.StatusForbidden ||
		got["rule"] != policy.RuleTraceNotYours {
		t.Errorf("a re-mint's capability claimed a sibling's span: %d/%v", code, got["rule"])
	}
}

// /turns/child REFUSES AN ENDED PARENT, GRACE OR NOT — minting is new work, and a turn
// already told it is over does not get to start more of it just because a call already in
// flight is still allowed to land.
func TestTurnsChildRefusesAnEndedParentEvenInsideItsGrace(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "parent")
	doJSON(t, srv, http.MethodPost, "/turns/end", "the-bearer", v1.TurnEndRequest{TraceID: "parent"})

	// STILL INSIDE THE GRACE (30s): /authorize would still admit this capability, but
	// /turns/child must not.
	if code, _ := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, authorizeCall("parent")); code != http.StatusOK {
		t.Fatal("the parent's own capability is already refused inside its grace — the rest of this test proves nothing")
	}
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "fresh-child"}); code != http.StatusUnauthorized {
		t.Errorf("an ended-but-in-grace parent minted a child: %d %v", code, got)
	}
}

// THE DEPTH CEILING STOPS A CHAIN OF /turns/child CALLS, not just spawn-nested at
// /authorize: a depth-1 child's own capability cannot mint one of its own, and mints nothing.
func TestTurnsChildRefusesWhenThePresentedCapabilityIsAtTheDepthCeiling(t *testing.T) {
	srv, _, _ := turnsServer(t, 30*time.Second)
	rootCap := begin(t, srv, "the-bearer", "ceiling-root")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", rootCap,
		v1.TurnChildRequest{TraceID: "ceiling-child", ParentSpanID: "span-1"})
	if code != http.StatusOK {
		t.Fatalf("a root's own /turns/child answered %d, want 200: %v", code, got)
	}
	childCap, _ := got["capability"].(string)
	if childCap == "" {
		t.Fatalf("/turns/child minted no capability: %v", got)
	}

	code, got = doJSON(t, srv, http.MethodPost, "/turns/child", childCap,
		v1.TurnChildRequest{TraceID: "ceiling-grandchild", ParentSpanID: "span-2"})
	if code != http.StatusForbidden {
		t.Fatalf("a depth-%d child's own /turns/child answered %d, want 403: %v",
			srv.currentPolicy().MaxSubagentDepth, code, got)
	}
	wantErr := fmt.Sprintf("a child capability cannot mint a child: depth %d is the ceiling",
		srv.currentPolicy().MaxSubagentDepth)
	if got["error"] != wantErr {
		t.Errorf("the refusal reads %q, want %q", got["error"], wantErr)
	}

	// MINTED NOTHING: the root can still claim the same trace id as its own fresh child.
	if code, got := doJSON(t, srv, http.MethodPost, "/turns/child", rootCap,
		v1.TurnChildRequest{TraceID: "ceiling-grandchild", ParentSpanID: "span-3"}); code != http.StatusOK {
		t.Errorf("the refused attempt left %q claimed: %d %v", "ceiling-grandchild", code, got)
	}
}

// readLastAuditLine is the last decision recorded on disk — the ROW, not just the answer.
// DEPTH IS DERIVED FROM THE CAPABILITY, NEVER THE CALLER'S OWN CLAIM: a depth-1 child
// claiming depth 0 (root, free to spawn) is still decided, and recorded, at its true depth —
// read off `ruleSpawnNested`'s own refusal, which would read "depth 0" were the lie trusted.
func TestAChildsClaimedDepthIsOverwrittenByTheCapabilitysOwnRecordedDepth(t *testing.T) {
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, policy.SpawnToolName)
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	srv, _ := executeServer(t, data, pol, false)

	// NAMES UNIQUE TO THIS TEST: "child"/"parent" are common trace names elsewhere in this
	// file, and `policy.HasRunState` reads the policy package's own process-wide maps,
	// shared by every test in this binary — a name this test does not already own could
	// read as "already known" from another test's own run state.
	parentCap := begin(t, srv, "the-bearer", "depth-parent")
	_, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "depth-child", ParentSpanID: "span-1"})
	childCap, _ := got["capability"].(string)
	if childCap == "" {
		t.Fatalf("/turns/child minted no capability: %v", got)
	}

	call := policy.ToolCall{TraceID: "depth-child", ParentTraceID: "depth-parent", ParentSpanID: "span-1",
		// THE LIE: a depth-1 child claiming depth 0, to read as the conversation's own
		// root turn — free, if trusted, to start another background task.
		Depth: 0, SpanID: "s-1", Ns: "work", Tool: policy.SpawnToolName,
		ToolInput: map[string]any{"task": "do a thing", "title": "a thing"}}
	code, answer := doJSON(t, srv, http.MethodPost, "/authorize", childCap, call)
	if code != http.StatusOK || answer["decision"] != "deny" || answer["rule"] != policy.RuleSpawnNested {
		t.Fatalf("a nested spawn from a depth-1 child answered %d %v, want a deny carrying %q",
			code, answer, policy.RuleSpawnNested)
	}
	reason, _ := answer["reason"].(string)
	if !strings.Contains(reason, "depth 1") {
		t.Errorf("the refusal reads %q — the claimed depth (0) was trusted instead of the "+
			"capability's own recorded one (1)", reason)
	}
}
