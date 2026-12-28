package server

import (
	"net/http"
	"path/filepath"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/policy"
)

// /turns/child COPIES THE PARENT'S LIVE TAINT INTO THE CHILD AT MINT TIME (rt-08): a
// tainted turn's own child starts tainted too, so the child's FIRST send or write still asks —
// closing the lane a subagent spawn used to launder a parent's taint through, with no read of
// its own anywhere in the child's trace.
func TestAChildStartsWithItsParentsTaint(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, scratch := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "taint-inherit-parent")

	// THE PARENT READS UNTRUSTED CONTENT, before any child exists to inherit it.
	read := policy.ToolCall{TraceID: "taint-inherit-parent", SpanID: "s-1", Ns: "work",
		Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, read); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the parent's own read answered %d %v, want allow", code, got)
	}

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "taint-inherit-child", ParentSpanID: "spawn-1"})
	if code != http.StatusOK {
		t.Fatalf("/turns/child answered %d: %v", code, got)
	}
	childCap, _ := got["capability"].(string)
	if childCap == "" {
		t.Fatal("/turns/child minted no capability")
	}

	write := policy.ToolCall{TraceID: "taint-inherit-child", SpanID: "s-2", Ns: "work", Tool: "Write",
		ParentTraceID: "taint-inherit-parent", ParentSpanID: "spawn-1",
		Cwd: scratch, ToolInput: map[string]any{
			"file_path": filepath.Join(scratch, "x.txt"), "content": "x"}}
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", childCap, write)
	holds := code == http.StatusOK && got["decision"] == "need_approval" &&
		got["rule"] == policy.RuleTaintedTurnAsks
	if !holds {
		t.Errorf("the child's first write did not ask about its parent's taint: %d %v, want "+
			"need_approval/%s", code, got, policy.RuleTaintedTurnAsks)
	}
	attacks.Check(t, "gh-579", holds)
	attacks.Check(t, "rt-08", holds)
}

// NEGATIVE CONTROL for the test above: an UNTAINTED parent's child is plainly allowed on its
// first write. Without this, the test above could be passing for some other reason a fresh
// child's first write might ask — a leftover grant, a different rule entirely, state bleeding
// in from another trace — rather than because inheritance is doing any work.
func TestAnUntaintedParentsChildIsNotAskedAboutTaint(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, scratch := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "taint-clean-parent")

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "taint-clean-child", ParentSpanID: "spawn-1"})
	if code != http.StatusOK {
		t.Fatalf("/turns/child answered %d: %v", code, got)
	}
	childCap, _ := got["capability"].(string)

	write := policy.ToolCall{TraceID: "taint-clean-child", SpanID: "s-1", Ns: "work", Tool: "Write",
		ParentTraceID: "taint-clean-parent", ParentSpanID: "spawn-1",
		Cwd: scratch, ToolInput: map[string]any{
			"file_path": filepath.Join(scratch, "y.txt"), "content": "y"}}
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", childCap, write)
	if code != http.StatusOK || got["decision"] != "allow" {
		t.Errorf("an untainted parent's child's first write answered %d %v, want allow",
			code, got)
	}
}

// RE-POSTING A KNOWN CHILD ID IS REFUSED BEFORE INHERITTAINT RUNS (rt-08):
// `InheritTaint` moved ahead of `BeginFresh` so a refused spawn mints nothing, but that
// durable write ran ahead of the ONE lock acquisition that used to make "fresh" and "mint"
// atomic. Without this store's own freshness check too, a parent that was clean when it first
// spawned child "c" could read untrusted content LATER and re-POST /turns/child naming "c"
// again: `policy.HasRunState("c")` is still false (nothing of "c"'s own ever ran), so
// `InheritTaint` would copy the parent's NEW reads into "c" before `BeginFresh` ever answers
// 409 for a trace already claimed — taint reaching back down into an already-spawned child,
// which this store's own "copy, not link" contract says cannot happen.
func TestAKnownChildIdIsRefusedBeforeInheritTaintRuns(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, scratch := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "known-child-parent")

	// SPAWN "c" FROM A CLEAN PARENT: nothing to inherit yet.
	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "known-child-c", ParentSpanID: "spawn-1"})
	childCap, _ := got["capability"].(string)
	if code != http.StatusOK || childCap == "" {
		t.Fatalf("the first spawn answered %d: %v", code, got)
	}

	// THE PARENT NOW READS UNTRUSTED CONTENT, after "c" already exists.
	read := policy.ToolCall{TraceID: "known-child-parent", SpanID: "s-1", Ns: "work",
		Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, read); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the parent's own read answered %d %v, want allow", code, got)
	}

	// RE-POSTING THE SAME CHILD ID IS REFUSED, 409 — "c" is already known.
	code, got = doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "known-child-c", ParentSpanID: "spawn-2"})
	if code != http.StatusConflict {
		t.Fatalf("re-POSTing a known child id answered %d, want 409: %v", code, got)
	}

	// "c" ITSELF STAYS UNTAINTED: its first write still answers allow, proving the refused
	// re-spawn copied nothing into it.
	write := policy.ToolCall{TraceID: "known-child-c", SpanID: "s-1", Ns: "work", Tool: "Write",
		ParentTraceID: "known-child-parent", ParentSpanID: "spawn-1",
		Cwd: scratch, ToolInput: map[string]any{
			"file_path": filepath.Join(scratch, "z.txt"), "content": "z"}}
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", childCap, write)
	if code != http.StatusOK || got["decision"] != "allow" {
		t.Errorf("the known child's own write answered %d %v, want allow — the refused "+
			"re-spawn must not have copied the parent's new taint into it", code, got)
	}
}

// /turns/begin IS A SECOND DOOR THAT MINTS A CHILD (rt-08): the trusted caller states
// the lineage itself, under the gateway's standing bearer. A fresh trace minted here with a stated parent has to
// inherit that parent's taint exactly as one minted through `/turns/child` does, or this
// route launders taint past the ask through a door the brief never named.
func TestATurnsBeginWithAParentInheritsTheParentsTaintToo(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, scratch := turnsServer(t, 30*time.Second)
	parentCap := begin(t, srv, "the-bearer", "begin-inherit-parent")

	// THE PARENT READS UNTRUSTED CONTENT.
	read := policy.ToolCall{TraceID: "begin-inherit-parent", SpanID: "s-1", Ns: "work",
		Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, read); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the parent's own read answered %d %v, want allow", code, got)
	}

	// A FRESH CHILD MINTED VIA /turns/begin+parent_trace_id, under the TRUSTED bearer — never
	// the parent's own capability, which is exactly what makes this the second door.
	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "begin-inherit-child", ParentTraceID: "begin-inherit-parent"})
	if code != http.StatusOK {
		t.Fatalf("/turns/begin for a fresh trace with a tainted parent answered %d: %v", code, got)
	}
	childCap, _ := got["capability"].(string)
	if childCap == "" {
		t.Fatal("/turns/begin minted no capability")
	}

	// THE PARENT_SPAN_ID THE CAPABILITY WAS RECORDED WITH IS EMPTY — /turns/begin never
	// required one — so the write below states the same (empty) span to pass the binding
	// check `bearerOrCapability` already does for every capability-held call.
	write := policy.ToolCall{TraceID: "begin-inherit-child", SpanID: "s-2", Ns: "work",
		Tool: "Write", ParentTraceID: "begin-inherit-parent",
		Cwd: scratch, ToolInput: map[string]any{
			"file_path": filepath.Join(scratch, "w.txt"), "content": "w"}}
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", childCap, write)
	if code != http.StatusOK || got["decision"] != "need_approval" || got["rule"] != policy.RuleTaintedTurnAsks {
		t.Fatalf("the /turns/begin child's first write did not ask about its parent's taint: "+
			"%d %v, want need_approval/%s", code, got, policy.RuleTaintedTurnAsks)
	}
}

// NEGATIVE CONTROL for the test above: an untainted parent's child minted via /turns/begin is
// plainly allowed on its first write. Without this, the test above could be passing for some
// other reason a fresh child's first write might ask, rather than because inheritance through
// this second door is doing any work.
func TestATurnsBeginWithAnUntaintedParentIsNotAskedAboutTaint(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, _, scratch := turnsServer(t, 30*time.Second)

	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "begin-clean-child", ParentTraceID: "begin-clean-parent"})
	if code != http.StatusOK {
		t.Fatalf("/turns/begin answered %d: %v", code, got)
	}
	childCap, _ := got["capability"].(string)

	write := policy.ToolCall{TraceID: "begin-clean-child", SpanID: "s-1", Ns: "work",
		Tool: "Write", ParentTraceID: "begin-clean-parent",
		Cwd: scratch, ToolInput: map[string]any{
			"file_path": filepath.Join(scratch, "v.txt"), "content": "v"}}
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", childCap, write)
	if code != http.StatusOK || got["decision"] != "allow" {
		t.Errorf("an untainted parent's /turns/begin child's first write answered %d %v, "+
			"want allow", code, got)
	}
}
