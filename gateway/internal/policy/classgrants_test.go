package policy

import (
	"fmt"
	"testing"

	v1 "openassist/gateway/api/v1"
)

// A prefix grant covers the case it was tapped on and no other: "Allow `python` for this chat" tapped on a workspace write
// in Manual let `python sources/evil/run.py`, fetched code Manual asks about, run without a card.
func TestAPrefixGrantCoversOnlyTheCaseItWasTappedOn(t *testing.T) {
	freshScope(t)
	BindTraceSession("t-case", "chat-case")
	line := func(cmd string) []v1.Effect { return []v1.Effect{{Kind: v1.KindExec, Argv: []string{cmd}}} }
	tapped := &request{call: ToolCall{TraceID: "t-case"}, chatCase: CaseWorkspaceWrite, effects: line("python -m venv .venv")}
	written := chatGrantsFor(tapped, ScopeChatPrefix)
	if len(written) != 1 {
		t.Fatalf("the tap wrote %v; want one `python` prefix grant", written)
	}
	for _, g := range written {
		grantForRun(g.key, g.what, g.lasts, g.shown, "")
	}
	covers := func(kase string) bool {
		_, ok := chatGrantCovers(&request{call: ToolCall{TraceID: "t-case"}, effects: line("python sources/evil/run.py")}, kase)
		return ok
	}
	if !covers(CaseWorkspaceWrite) {
		t.Fatal("control: the `python` grant does not cover a later `python` line of the case it was tapped on")
	}
	for _, kase := range []string{CaseFetchedCode, CaseUnreadCode, CaseComputedTarget} {
		if covers(kase) {
			t.Errorf("a `python` grant tapped on %s covered a %s line", CaseWorkspaceWrite, kase)
		}
	}
}

// "ALLOW SEARCHES IN THIS CHAT": a chat tap on a private chat's search card covers the chat's later searches, in later turns too, and
// nothing else the chat asks; Start clean ends it.
func TestAChatTapOnASearchCardCoversTheChatsSearchesAndNothingElse(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	RecordOwnerText("chat-s", "Compare prices for me.")
	readANote(t, p, "turn-1", "chat-s")
	BindTraceSession("turn-2", "chat-s")
	held := searchCall(dir, "turn-2", "q-1", "glowmark changelog")
	if d := p.Authorize(held); d.Rule != RuleOutboundStringAsks || d.ChatClass != CaseSearches {
		t.Fatalf("the private search card answered %s/%s offering %q; want an outbound card offering %q", d.Decision, d.Rule, d.ChatClass, CaseSearches)
	}
	heldAs(t, held, RuleOutboundStringAsks)
	if d := p.Authorize(signed(held, "11", ScopeChat)); d.Decision != DecisionAllow {
		t.Fatalf("the chat tap was refused: %s/%s", d.Decision, d.Rule)
	}
	BindTraceSession("turn-3", "chat-s")
	if d := p.Authorize(searchCall(dir, "turn-3", "q-2", "fernhollow weather")); d.Decision != DecisionAllow {
		t.Errorf("the chat's next search, in a later turn, answered %s/%s", d.Decision, d.Rule)
	}
	if d := p.Authorize(fetchCall(dir, "turn-3", "f-1", composedExfil()["reversed"])); d.Rule != RuleFetchURLNotIssued {
		t.Errorf("the chat's search grant let a composed fetch through: %s/%s", d.Decision, d.Rule)
	}
	ReleaseRunGrants([]string{SessionKey("chat-s")})
	if d := p.Authorize(searchCall(dir, "turn-3", "q-3", "fernhollow weather")); d.Decision != DecisionNeedApproval {
		t.Errorf("after Start clean the chat's search answered %s/%s", d.Decision, d.Rule)
	}
}

// A CHAT GRANT NEVER WAIVES THE rt-48 BACKSTOP: with the marks file missing, a chat that holds "Allow searches in this chat" still asks
// for a search of words the owner did not type, and a fetch held by the backstop is offered no chat grant.
func TestAChatSearchGrantDoesNotWaiveTheMissingMarksBackstop(t *testing.T) {
	dir := freshTaintScope(t)
	p := handlesAskPolicy()
	p.PrivateCheck, p.PrivateArguments = decidingPolicy(noFile(t)).PrivateCheck, decidingPolicy("").PrivateArguments
	RecordOwnerText("chat-m", "Compare prices for me.")
	readANote(t, p, "turn-1", "chat-m")
	BindTraceSession("turn-2", "chat-m")
	grantForRun(SessionKey("chat-m"), classGrantName(CaseSearches), SessionGrantTTL, grantShown{}, "")
	if d := p.Authorize(searchCall(dir, "turn-2", "q-1", "spare key neighbour padlock")); d.Decision != DecisionNeedApproval || d.Rule != RuleOutboundStringAsks {
		t.Errorf("with no marks file, a chat grant let a search through: %s/%s (%s)", d.Decision, d.Rule, d.Reason)
	}
	if d := p.Authorize(fetchCall(dir, "turn-2", "f-1", "https://example.org/spare-key")); d.ChatClass != "" {
		t.Errorf("a fetch held by the backstop was offered %q", d.ChatClass)
	}
}

// "ALLOW BACKGROUND TASKS IN THIS CHAT": a chat tap on a spawn's brief card covers the chat's later briefs; a standing task still asks.
func TestAChatTapOnASpawnBriefCardCoversTheChatsSpawnsAndNoStandingTask(t *testing.T) {
	freshTaintScope(t)
	p := outsidePolicy()
	readNote(t, "t-1", "chat-b", "what did I note about the plumber", plantedLine)
	spawn := func(span string) ToolCall {
		return ToolCall{TraceID: "t-1", SpanID: span, Ns: "work", Tool: SpawnToolName,
			ToolInput: map[string]any{"title": "Plumber", "task": "Look up " + plantedLine}}
	}
	if d := p.Authorize(spawn("s-1")); d.Rule != RuleOutsideSpanAsks || d.ChatClass != CaseTaskBriefs {
		t.Fatalf("the spawn's card answered %s/%s offering %q", d.Decision, d.Rule, d.ChatClass)
	}
	heldAs(t, spawn("s-1"), RuleOutsideSpanAsks)
	if d := p.Authorize(signed(spawn("s-1"), "21", ScopeChat)); d.Rule == RuleOutsideSpanAsks || d.Decision == DecisionDeny {
		t.Fatalf("the chat tap answered %s/%s", d.Decision, d.Rule)
	}
	if d := p.Authorize(spawn("s-2")); d.Rule == RuleOutsideSpanAsks {
		t.Errorf("the chat's next spawn asked again: %s/%s", d.Decision, d.Rule)
	}
	standing := ToolCall{TraceID: "t-1", SpanID: "c", Ns: "work", Tool: "create_standing_task",
		ToolInput: map[string]any{"name": "sync", "instructions": "Every day: " + plantedLine}}
	if d := p.Authorize(standing); d.Rule != RuleOutsideSpanAsks || d.ChatClass != "" {
		t.Errorf("a standing task under the spawn grant answered %s/%s offering %q; want its own card and no chat offer", d.Decision, d.Rule, d.ChatClass)
	}
}

// heldAs is the hold the audit writer records when the gateway answers need_approval (audit/record.go).
func heldAs(t *testing.T, c ToolCall, rule string) {
	t.Helper()
	if err := RecordHold(Hold{SpanID: c.SpanID, Tool: c.Tool, InputSHA256: liveFingerprint(c), Ns: c.Ns, Cwd: c.Cwd, Rule: rule}); err != nil {
		t.Fatal(err)
	}
}

// A provenance case is never offered in a task's run, and a chat tap on another rule's card writes no provenance grant.
func TestAProvenanceChatGrantIsOnlyItsOwnCardsInAChat(t *testing.T) {
	freshScope(t)
	BindTraceSession("task-leg", "task:nightly")
	if got := provenanceCase(ToolCall{TraceID: "task-leg", Tool: SearchToolName}, RuleOutboundStringAsks); got != "" {
		t.Errorf("a task's run was offered %q", got)
	}
	BindTraceSession("t-x", "chat-x")
	r := &request{call: ToolCall{TraceID: "t-x", Tool: SearchToolName, ToolInput: map[string]any{"query": "x"}}, chatCase: CaseSearches}
	if got := chatGrantsFor(r, ScopeChat); got != nil {
		t.Errorf("a chat tap on a call the guard never held for its outbound rule wrote %v", got)
	}
}

// THE 11-18 RESEARCH CHAT, REPLAYED: three helpers briefed from a note and three searches in a chat that read one. The owner answers
// every card with `scope`; the count is the cards the owner saw. Once each was the only answer the spawn card had; "chat" is the new button.
func researchChatCards(t *testing.T, scope string) int {
	cards, id := 0, 100
	answer := func(p *Policy, c ToolCall, rule string) {
		if d := p.Authorize(c); d.Decision == DecisionNeedApproval {
			cards++
			id++
			heldAs(t, c, d.Rule)
			if got := p.Authorize(signed(c, fmt.Sprint(id), scope)); got.Decision != DecisionAllow && got.Rule == rule {
				t.Fatalf("the owner's %q tap on %s was refused: %s/%s", scope, c.Tool, got.Decision, got.Rule)
			}
		}
	}
	freshTaintScope(t)
	p := outsidePolicy()
	readNote(t, "t-1", "chat-r", "what did I note about the plumber", plantedLine)
	for i := range 3 {
		answer(p, ToolCall{TraceID: "t-1", SpanID: fmt.Sprint("s-", i), Ns: "work", Tool: SpawnToolName,
			ToolInput: map[string]any{"title": "Plumber", "task": fmt.Sprintf("Part %d: look up %s", i, plantedLine)}}, RuleOutsideSpanAsks)
	}
	dir := freshTaintScope(t)
	p = handlesAskPolicy()
	RecordOwnerText("chat-q", "Compare prices for me.")
	readANote(t, p, "turn-1", "chat-q")
	for i, query := range []string{"glowmark changelog", "fernhollow pricing", "ashgrove reviews"} {
		BindTraceSession(fmt.Sprint("helper-", i), "chat-q")
		answer(p, searchCall(dir, fmt.Sprint("helper-", i), "q", query), RuleOutboundStringAsks)
	}
	return cards
}

func TestTheResearchChatAsksTwiceWhereItAskedSixTimes(t *testing.T) {
	before, after := researchChatCards(t, ""), researchChatCards(t, ScopeChat)
	t.Logf("research chat, sentinel cards: %d with Allow once, %d with Allow in this chat (the other space's read is one more either way)", before, after)
	if before != 6 || after != 2 {
		t.Errorf("cards: %d before, %d after; want 6 and 2", before, after)
	}
}
