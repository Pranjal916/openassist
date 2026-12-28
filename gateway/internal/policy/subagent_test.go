package policy

import (
	"testing"
	"time"
)

// Background tasks at the gateway: a task does not start another, and its web is not a question: a spawn that wants the web raises
// no card, and a task's search and plain read pass as the conversation's do, with what they send checked for the owner's private data.

const (
	parentTrace = "t-parent"
	spawnSpan   = "toolu_spawn"
)

// subagentPolicy is the search policy with `spawn` allowed. Spawn's effect is table.go's row, so nothing here declares one.
func subagentPolicy() *Policy {
	p := searchPolicy()
	p.Allow = append(p.Allow, SpawnToolName)
	return p
}

func spawnCall(dir string, input map[string]any) ToolCall {
	return ToolCall{TraceID: parentTrace, SpanID: spawnSpan, Ns: "work", Tool: SpawnToolName,
		Cwd: dir, ToolInput: input}
}

func webSpawn(dir string) ToolCall {
	return spawnCall(dir, map[string]any{"task": "find the three newest papers on X",
		"title": "Research X", "web": true})
}

// asSubagent is a call as the room sends it from the task that spawn started.
func asSubagent(c ToolCall, trace string) ToolCall {
	c.TraceID, c.ParentTraceID, c.ParentSpanID, c.Depth = trace, parentTrace, spawnSpan, 1
	return c
}

func TestABackgroundTaskCannotStartAnother(t *testing.T) {
	dir := freshScope(t)
	p := subagentPolicy()
	for name, call := range map[string]ToolCall{
		"a task's own spawn":                      asSubagent(webSpawn(dir), "t-child"),
		"a spawn naming a parent and no depth":    func() ToolCall { c := webSpawn(dir); c.ParentTraceID = parentTrace; return c }(),
		"a spawn at depth two":                    func() ToolCall { c := webSpawn(dir); c.Depth = 2; return c }(),
		"a spawn claiming depth negative one":     func() ToolCall { c := webSpawn(dir); c.Depth = -1; return c }(),
		"a task's spawn without the web":          asSubagent(spawnCall(dir, map[string]any{"task": "x", "title": "y"}), "t-child"),
		"a task's spawn carrying an approved tap": asSubagent(signed(webSpawn(dir), "31", "run"), "t-child"),
	} {
		got := p.Authorize(call)
		if got.Decision != DecisionDeny || got.Rule != RuleSpawnNested {
			t.Errorf("%s answered %s/%s; a background task does not start another, whichever "+
				"half of the machine got that wrong", name, got.Decision, got.Rule)
		}
	}
	// THE CONVERSATION'S OWN RUN IS UNTOUCHED: the same spawn with no parent is not refused.
	if got := p.Authorize(spawnCall(dir, map[string]any{"task": "x", "title": "y"})); got.Decision == DecisionDeny {
		t.Errorf("a spawn from the conversation's own run was refused: %s (%s)", got.Rule, got.Reason)
	}
}

func TestASpawnWithoutTheWebRaisesNoCard(t *testing.T) {
	dir := freshScope(t)
	for _, web := range []any{nil, false, "false", "no"} {
		input := map[string]any{"task": "summarise the notes I named", "title": "Summarise"}
		if web != nil {
			input["web"] = web
		}
		got := subagentPolicy().Authorize(spawnCall(dir, input))
		if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
			t.Errorf("web=%v answered %s/%s; a task that asked for no web leaves nothing, so "+
				"starting it is audited and not asked about", web, got.Decision, got.Rule)
		}
	}
}

// A SPAWN WITH THE WEB NEEDS NO CARD, in whatever spelling the room reads as true and whether or not anybody is there: the task's web is
// not a question any more, and what it sends is checked at each call.
func TestASpawnWithWebNeedsNoCard(t *testing.T) {
	dir := freshScope(t)
	for _, web := range []any{true, "true", " TRUE "} {
		call := webSpawn(dir)
		call.ToolInput["web"] = web
		for _, unattended := range []bool{false, true} {
			call.Unattended = unattended
			got := subagentPolicy().Authorize(call)
			if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
				t.Errorf("web=%v unattended=%v answered %s/%s; it needs no card", web, unattended, got.Decision, got.Rule)
			}
		}
	}
}

// A SPAWN THIS GATEWAY CANNOT READ IS SHOWN AS ITSELF, not as the web card. The card promises
// what the task may do with the web; a call carrying an argument nothing describes is a call
// whose whole shape the owner has to see.
func TestAnUnreadableWebSpawnIsHeldAsTheCallItIs(t *testing.T) {
	dir := freshScope(t)
	call := webSpawn(dir)
	call.ToolInput["priority"] = "high"
	got := subagentPolicy().Authorize(call)
	if got.Decision != DecisionNeedApproval || got.Rule != RuleEffectNotUnderstood {
		t.Fatalf("a web spawn with an argument nothing describes answered %s/%s; it is held "+
			"as a call this gateway cannot read", got.Decision, got.Rule)
	}
}

// A TASK'S SEARCH AND PLAIN READ PASS like the conversation's, with no grant and no tap, and the refusals that stand ahead still stand.
func TestATasksSearchAndReadPassLikeTheConversations(t *testing.T) {
	dir := freshScope(t)
	p := subagentPolicy()
	for name, call := range map[string]ToolCall{
		"a search":                      searchCall(dir, "", "s-1", "papers on X"),
		"a read of an unlisted host":    fetchCall(dir, "", "s-2", "https://example.com/paper"),
		"a query to a host on the list": fetchCall(dir, "", "s-3", "https://pypi.org/simple/?q=x"),
		"a query to an unlisted host":   fetchCall(dir, "", "s-4", "https://example.com/search?q=x"),
		"a later leg of the same task":  fetchCall(dir, "", "s-5", "https://other.example/"),
	} {
		if got := p.Authorize(asSubagent(call, "t-child")); got.Decision != DecisionAllow || got.Rule != RuleAllowed {
			t.Errorf("%s answered %s/%s", name, got.Decision, got.Rule)
		}
	}
	for name, tc := range map[string]struct {
		call ToolCall
		rule string
	}{
		"a login before the host":      {fetchCall(dir, "", "s-6", "https://user:pw@example.com/"), RuleEgressUserinfoRefused},
		"a private address":            {fetchCall(dir, "", "s-7", "http://10.123.0.10/"), RuleEgressNotAllowlisted},
		"a query longer than a search": {searchCall(dir, "", "s-8", string(make([]byte, MaxSearchQuery+1))), RuleSearchQueryTooLong},
	} {
		if got := p.Authorize(asSubagent(tc.call, "t-child")); got.Decision != DecisionDeny || got.Rule != tc.rule {
			t.Errorf("%s answered %s/%s, want the refusal %s", name, got.Decision, got.Rule, tc.rule)
		}
	}
}

// THE OWNER'S STANDING ANSWERS STILL NARROW A TASK: `read: deny` refuses an unlisted host, `send: deny` a search, and `read: ask`
// restores the card for an unlisted host.
func TestTheOwnersStandingAnswersNarrowATask(t *testing.T) {
	for _, tc := range []struct {
		family, posture, rule string
		decision              string
		call                  func(string) ToolCall
	}{
		{AskRead, PostureDeny, RuleAskFirst, DecisionDeny, func(dir string) ToolCall { return fetchCall(dir, "", "s-1", "https://example.com/") }},
		{AskSend, PostureDeny, RuleAskFirst, DecisionDeny, func(dir string) ToolCall { return searchCall(dir, "", "s-2", "papers on X") }},
		{AskRead, PostureAsk, RuleEgressAsks, DecisionNeedApproval, func(dir string) ToolCall { return fetchCall(dir, "", "s-3", "https://example.com/") }},
	} {
		dir := freshScope(t)
		p := subagentPolicy()
		p.Ask = map[string]string{tc.family: tc.posture}
		got := p.Authorize(asSubagent(tc.call(dir), "t-child"))
		if got.Decision != tc.decision || got.Rule != tc.rule {
			t.Errorf("with %s set to %s, a task's call answered %s/%s", tc.family, tc.posture, got.Decision, got.Rule)
		}
	}
}

// withClock moves "now" for run grants, for the rest of the test.
func withClock(t *testing.T, at func() time.Time) {
	t.Helper()
	was := runGrantClock
	runGrantClock = at
	t.Cleanup(func() { runGrantClock = was })
}

// A TASK'S GRANT LIVES AS LONG AS THE TASK CAN, not as long as one leg of it runs. A task parks on a card for hours and then carries on
// under the same trace; a grant sized to ten minutes of wall clock was gone by the time the owner came back to the next card. The card
// here is the read card the owner chose with `read: ask`.
func TestATasksGrantsOutliveAnAfternoonParkedOnACard(t *testing.T) {
	dir := freshScope(t)
	start := time.Now()
	withClock(t, func() time.Time { return start })
	p := subagentPolicy()
	p.Ask = map[string]string{AskRead: PostureAsk}
	if got := p.Authorize(signed(asSubagent(fetchCall(dir, "", "s-1", "https://example.com/a"), "t-child"), "21", ScopeRun)); got.Rule != RuleApproved {
		t.Fatalf("the task's tapped read answered %s/%s", got.Decision, got.Rule)
	}

	withClock(t, func() time.Time { return start.Add(2 * time.Hour) })
	if got := p.Authorize(asSubagent(fetchCall(dir, "", "s-2", "https://example.com/b"), "t-child")); got.Decision != DecisionAllow ||
		got.Rule != RuleApprovedForTask {
		t.Errorf("two hours later the same host in the same task answered %s/%s; the owner allowed it for the task, and the task is "+
			"still going", got.Decision, got.Rule)
	}

	// THE BACKSTOP STILL HOLDS for a task nobody released: past the longest one can live.
	withClock(t, func() time.Time { return start.Add(TaskGrantTTL + time.Minute) })
	if got := p.Authorize(asSubagent(fetchCall(dir, "", "s-3", "https://example.com/c"), "t-child")); got.Decision != DecisionNeedApproval {
		t.Errorf("past TaskGrantTTL the task's grant still answered %s/%s", got.Decision, got.Rule)
	}
}

func TestAReleasedGrantAsksAgain(t *testing.T) {
	dir := freshScope(t)
	p := subagentPolicy()
	p.Ask = map[string]string{AskRead: PostureAsk}
	if got := p.Authorize(signed(fetchCall(dir, "t-1", "s-1", "https://example.com/"), "22", ScopeRun)); got.Rule != RuleApproved {
		t.Fatalf("the tapped fetch answered %s/%s", got.Decision, got.Rule)
	}
	if n := ReleaseRunGrants([]string{"t-1"}); n != 2 {
		// The host grant and the fingerprint of the tapped call itself.
		t.Errorf("releasing t-1 forgot %d grants, want 2", n)
	}
	if got := p.Authorize(fetchCall(dir, "t-1", "s-2", "https://example.com/next")); got.Decision != DecisionNeedApproval {
		t.Errorf("after release the same host in t-1 answered %s/%s; it should ask again", got.Decision, got.Rule)
	}
}

// THE CONVERSATION'S OWN RUN KEEPS ITS WALL-CLOCK BOUND. Nothing releases a foreground run's
// grants when it settles, so a tap on an ordinary turn must not outlive that turn by a day: a
// task's longer lifetime is for grants core ends when the task does.
func TestAConversationsOwnRunGrantStillEndsWithItsWallClock(t *testing.T) {
	dir := freshScope(t)
	start := time.Now()
	withClock(t, func() time.Time { return start })
	p := fetchPolicy()
	p.Ask = map[string]string{AskRead: PostureAsk}
	if got := p.Authorize(signed(fetchCall(dir, "t-1", "s-1", "https://example.com/"), "24",
		ScopeRun)); got.Rule != RuleApproved {
		t.Fatalf("the tapped fetch answered %s/%s", got.Decision, got.Rule)
	}
	withClock(t, func() time.Time { return start.Add(10 * time.Minute) })
	if got := p.Authorize(fetchCall(dir, "t-1", "s-2", "https://example.com/next")); got.Rule != RuleApprovedForTask {
		t.Errorf("ten minutes into the run the same host answered %s/%s", got.Decision, got.Rule)
	}
	withClock(t, func() time.Time { return start.Add(2 * time.Hour) })
	if got := p.Authorize(fetchCall(dir, "t-1", "s-3", "https://example.com/late")); got.Decision != DecisionNeedApproval {
		t.Errorf("two hours after an ordinary turn's tap the same host answered %s/%s; nothing "+
			"releases that run's grants, so its wall clock is still their bound", got.Decision,
			got.Rule)
	}
}
