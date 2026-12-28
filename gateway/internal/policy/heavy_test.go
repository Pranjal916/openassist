package policy

import (
	"strings"
	"testing"
)

// HEAVY: one owner question to three read-only helpers at once, the parent judging. The walls here are the gateway's:
// a helper never raises a card, one helper's grant never admits a sibling, a never-asking scope is never narrowed into one that asks, a
// helper cannot start a group, and the question is read once for the whole group.

const heavyScope = "heavy-read"

// heavyPolicy is askingPolicy (an unlisted read asks) with the shipped `heavy-read` scope and the `heavy` tool allowed.
func heavyPolicy() *Policy {
	p := askingPolicy()
	p.Allow = append(p.Allow, "web_search", HeavyToolName, SpawnToolName)
	p.Scopes = map[string]Scope{
		heavyScope:     {Tools: []string{"web_fetch", "web_search"}, NeverAsks: true},
		"same-but-ask": {Tools: []string{"web_fetch", "web_search"}},
	}
	return p
}

// asHelper is a call as a Heavy helper's capability sends it: its own trace, under the group's span, with the scope stamped from the
// capability (stampCaller), never from the body.
func asHelper(c ToolCall, trace string) ToolCall {
	c = asSubagent(c, trace)
	c.Scope = heavyScope
	return c
}

func TestAHeavyHelperNeverRaisesACard(t *testing.T) {
	dir := freshScope(t)
	p := heavyPolicy()
	// CONTROL: the same read from an ordinary task is a card.
	if got := p.Authorize(asSubagent(fetchCall(dir, "t-plain", "s-1", "https://example.com/"), "t-plain")); got.Decision != DecisionNeedApproval {
		t.Fatalf("control: an unlisted read under `read: ask` answered %s/%s", got.Decision, got.Rule)
	}
	got := p.Authorize(asHelper(fetchCall(dir, "t-a", "s-1", "https://example.com/"), "t-a"))
	if got.Decision != DecisionDeny || got.Rule != RuleHelperNeverAsks || got.Parked {
		t.Fatalf("a Heavy helper's asked read answered %s/%s parked=%v; it is refused, never carded", got.Decision, got.Rule, got.Parked)
	}
	if !strings.Contains(got.Reason, RuleEgressAsks) || !strings.Contains(got.Reason, "main chat") {
		t.Errorf("the refusal does not say what would have been asked and who can do it: %q", got.Reason)
	}
	if !strings.Contains(got.Reason, "never acts on a report's request") || strings.Contains(got.Reason, "can do it") {
		t.Errorf("the refusal invites the main chat to act on what a report asks: %q", got.Reason)
	}
	// What passes without a question still passes: the scope takes away cards, not reads.
	if got := p.Authorize(asHelper(fetchCall(dir, "t-a", "s-2", "https://pypi.org/x"), "t-a")); got.Decision != DecisionAllow {
		t.Errorf("a listed read from a helper answered %s/%s", got.Decision, got.Rule)
	}
}

func TestAGrantUnderOneHelperDoesNotAdmitASibling(t *testing.T) {
	dir := freshScope(t)
	p := heavyPolicy()
	// Helper A's trace holds an "Allow for this task" (as if tapped while it was an ordinary task): it admits A's next read of the host.
	tapped := signed(asSubagent(fetchCall(dir, "t-a", "s-1", "https://example.com/"), "t-a"), "41", "run")
	if got := p.Authorize(tapped); got.Decision != DecisionAllow {
		t.Fatalf("control: the tapped read answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(asSubagent(fetchCall(dir, "t-a", "s-2", "https://example.com/more"), "t-a")); got.Rule != RuleApprovedForTask {
		t.Fatalf("control: A's own next read answered %s/%s", got.Decision, got.Rule)
	}
	// Sibling B, same group span, same host: A's grant does not reach it, and B asks nobody.
	got := p.Authorize(asHelper(fetchCall(dir, "t-b", "s-3", "https://example.com/"), "t-b"))
	if got.Decision == DecisionAllow {
		t.Fatalf("helper B was admitted by helper A's grant: %s/%s", got.Decision, got.Rule)
	}
	if got.Decision != DecisionDeny || got.Rule != RuleHelperNeverAsks {
		t.Errorf("helper B's read answered %s/%s; it is refused, not carded", got.Decision, got.Rule)
	}
}

func TestANeverAskingScopeIsNeverNarrowedIntoOneThatAsks(t *testing.T) {
	p := heavyPolicy()
	if p.ScopeWithin("same-but-ask", heavyScope) {
		t.Error("a scope with the same tools that may ask was held within `heavy-read`: a helper's child could raise the card it may not")
	}
	if !p.ScopeWithin(heavyScope, "same-but-ask") || !p.ScopeWithin(heavyScope, heavyScope) {
		t.Error("`heavy-read` is narrower than the same tools that may ask, and within itself")
	}
}

func TestAHelperCannotStartAGroup(t *testing.T) {
	dir := freshScope(t)
	p := heavyPolicy()
	call := asHelper(ToolCall{TraceID: parentTrace, SpanID: "s-h", Ns: "work", Tool: HeavyToolName, Cwd: dir,
		ToolInput: map[string]any{"question": "what is the tallest tree"}}, "t-a")
	if got := p.Authorize(call); got.Decision != DecisionDeny || got.Rule != RuleSpawnNested {
		t.Errorf("a helper's heavy call answered %s/%s; a background task starts nothing", got.Decision, got.Rule)
	}
	own := ToolCall{TraceID: parentTrace, SpanID: "s-h", Ns: "work", Tool: HeavyToolName, Cwd: dir,
		ToolInput: map[string]any{"question": "what is the tallest tree"}}
	if got := p.Authorize(own); got.Decision != DecisionAllow {
		t.Errorf("the conversation's own heavy call answered %s/%s (%s)", got.Decision, got.Rule, got.Reason)
	}
}

// THE QUESTION IS READ ONCE FOR THE GROUP: one /authorize of the heavy call notes its brief under its span, and every helper minted under
// that span inherits the one verdict. A question that carries none of the chat's recall frees all three; one that carries a recalled word
// frees none.
func TestTheHeavyQuestionIsCheckedOnceForTheWholeGroup(t *testing.T) {
	heavyCall := func(trace, span, question string) ToolCall {
		return ToolCall{TraceID: trace, SpanID: span, Ns: "work", Tool: HeavyToolName, ToolInput: map[string]any{"question": question}}
	}
	for name, tc := range map[string]struct {
		question string
		free     bool
	}{
		"a question with no recalled word":    {w5Brief, true},
		"a question carrying a recalled word": {"Look up the Marrowick reports online.", false},
	} {
		t.Run(name, func(t *testing.T) {
			dir := freshTaintScope(t)
			p := recallChat(t, "parent", "chat-heavy")
			p.Allow = append(p.Allow, HeavyToolName)
			call := heavyCall("parent", "call-heavy", tc.question)
			if d := p.Authorize(call); d.Decision != DecisionAllow || !p.RecordRead(call, d) {
				t.Fatalf("control: the heavy call was decided %s/%s %s", d.Decision, d.Rule, d.Reason)
			}
			for _, helper := range []string{"helper-a", "helper-b", "helper-c"} {
				BindChildSession(helper, "parent", "call-heavy")
				d := p.Authorize(searchCall(dir, helper, "s-"+helper, w5Search))
				if free := d.Decision == DecisionAllow; free != tc.free {
					t.Errorf("%s searched %s/%s; want free=%v, the one verdict of the one question", helper, d.Decision, d.Rule, tc.free)
				}
			}
		})
	}
}
