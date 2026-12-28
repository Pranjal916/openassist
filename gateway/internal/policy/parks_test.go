package policy

import (
	"openassist/gateway/internal/attacks"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/plugintest"
)

// PARKING (docs/specs/park-resume.md, "What can park" and "Lifetime and bounds"): a task's pause on a plugin tool is parked, and nothing else is. These are the policy's half;
// the file the parking writes and what the caller is told are the server's (server/parks_test.go).

const parkTaskPrincipal = "task:nightly"

// parkRig is the shipped rails over the Google Workspace tools, with the parks in memory.
func parkRig(t *testing.T) (*Policy, string) {
	t.Helper()
	p, root := shippedWithPlugins(t, plugintest.Google())
	SetParksDir("")
	t.Cleanup(func() { SetParksDir("") })
	return p, root
}

// sendCall is a send (a pause on a plugin tool) as the task's capability makes it.
func sendCall(span, principal string) ToolCall {
	c := googleCall("send_gmail_message", "task-leg:p1", span, map[string]any{"to": "sam@example.com", "subject": "hello", "body": "see you"})
	c.Principal = principal
	return c
}

// A TASK'S PAUSE ON A PLUGIN TOOL IS PARKED, NOT HELD AND NOT REFUSED: the decision stays the pause with the rule that asked, and the caller is told it is parked.
func TestATaskPluginAskParksAndTheCallerIsTold(t *testing.T) {
	p, _ := parkRig(t)
	attended := p.Authorize(sendCall("a-1", ""))
	if attended.Decision != DecisionNeedApproval || attended.Parked {
		t.Fatalf("setup: with somebody to ask, a send is %s/%s parked=%v", attended.Decision, attended.Rule, attended.Parked)
	}
	got := p.Authorize(sendCall("a-2", parkTaskPrincipal))
	if got.Decision != DecisionNeedApproval || !got.Parked || got.Rule != attended.Rule {
		t.Errorf("a task's send is %s/%s parked=%v, want the pause %s with parked set", got.Decision, got.Rule, got.Parked, attended.Rule)
	}
	if got.Reason != attended.Reason {
		t.Errorf("parking changed the sentence the card is drawn from:\n  held:   %s\n  parked: %s", attended.Reason, got.Reason)
	}
}

// THE BODY'S FLAG DOES NOT DECIDE PARKING; THE CAPABILITY'S PRINCIPAL DOES ("What can park"). A task whose body says a person is watching is still not
// watched, and a job that says nobody is watching is refused as before and never parked.
func TestUnattendedInTheBodyDoesNotDecideParking(t *testing.T) {
	p, _ := parkRig(t)
	for _, claimed := range []bool{false, true} {
		c := sendCall("b-task", parkTaskPrincipal)
		c.Unattended = claimed
		if got := p.Authorize(c); !got.Parked || got.Decision != DecisionNeedApproval {
			t.Errorf("a task's send with unattended=%v is %s parked=%v, want parked", claimed, got.Decision, got.Parked)
		}
	}
	job := sendCall("b-job", "job:verify-chain")
	job.Unattended = true
	if got := p.Authorize(job); got.Parked || got.Decision != DecisionDeny || !strings.Contains(got.Reason, "nobody to ask") {
		t.Errorf("a job's send with unattended=true is %s parked=%v (%s), want refused as before", got.Decision, got.Parked, got.Reason)
	}
	bare := sendCall("b-bare", "")
	bare.Unattended = true
	if got := p.Authorize(bare); got.Parked || got.Decision != DecisionDeny {
		t.Errorf("a call with no principal and unattended=true is %s parked=%v, want refused", got.Decision, got.Parked)
	}
}

// ONLY A PLUGIN TOOL AT DEPTH 0 PARKS ("What can park"). A subagent's ask, a web call, a shell command and a note write are refused with today's sentence.
func TestASubagentAndAWebCallAreRefusedNotParked(t *testing.T) {
	p, _ := parkRig(t)
	sub := sendCall("c-sub", parkTaskPrincipal)
	sub.Depth = 1
	got := p.Authorize(sub)
	wantRefusedForNobody(t, "a subagent's send", got)

	web := ToolCall{TraceID: "task-leg:p1", SpanID: "c-web", Ns: "memory", Principal: parkTaskPrincipal, Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://unlisted.example.org/page"}}
	web.Principal = parkTaskPrincipal
	if p.Ask == nil {
		p.Ask = map[string]string{}
	}
	p.Ask[AskRead] = PostureAsk
	got = p.Authorize(web)
	wantRefusedForNobody(t, "a web fetch of an unlisted host", got)

	shell := ToolCall{TraceID: "task-leg:p1", SpanID: "c-sh", Ns: "memory", Principal: parkTaskPrincipal, Tool: "Bash", Cwd: t.TempDir(),
		ToolInput: map[string]any{"command": "rm -rf ./build"}}
	wantRefusedForNobody(t, "an irreversible shell command", p.Authorize(shell))
}

func wantRefusedForNobody(t *testing.T, what string, got Decision) {
	t.Helper()
	if got.Decision != DecisionDeny || got.Parked {
		t.Errorf("%s is %s parked=%v (%s %s), want refused and not parked", what, got.Decision, got.Parked, got.Rule, got.Reason)
		return
	}
	if !strings.Contains(got.Reason, "nobody to ask") {
		t.Errorf("%s was refused without saying why nobody saw it: %s", what, got.Reason)
	}
}

// A TOOL SET OFF, AND ANY OTHER REFUSAL, IS NEVER PARKED: a refusal is not a pause.
func TestOffAndRefusalsNeverPark(t *testing.T) {
	google := plugintest.Google()
	google.Postures = map[string]string{"send_gmail_message": "off"}
	p, _ := shippedWithPlugins(t, google)
	SetParksDir("")
	t.Cleanup(func() { SetParksDir("") })
	got := p.Authorize(sendCall("d-off", parkTaskPrincipal))
	if got.Decision != DecisionDeny || got.Parked || got.Rule != RulePluginOff {
		t.Errorf("a send set Off is %s/%s parked=%v, want refused as off", got.Decision, got.Rule, got.Parked)
	}
	ungated := googleCall("delete_event", "task-leg:p1", "d-no", map[string]any{"event_id": "e1"})
	ungated.Principal = parkTaskPrincipal
	ungated.Tool = "mcp__never-installed__anything"
	if got := p.Authorize(ungated); got.Decision != DecisionDeny || got.Parked {
		t.Errorf("a call for a tool no plugin has is %s parked=%v, want refused", got.Decision, got.Parked)
	}
}

// A CALL ITS CARD CANNOT SHOW NEVER PARKS: the refusal that replaces the pause comes first, and the owner is never asked in the morning
// to tap on a card that leaves part of the call out.
func TestACallItsCardCannotShowNeverParks(t *testing.T) {
	p, _ := parkRig(t)
	c := sendCall("e-pad", parkTaskPrincipal)
	filler := map[string]any{}
	for k, v := range c.ToolInput {
		filler[k] = v
	}
	for i := 0; i < 400; i++ {
		filler["a"+strings.Repeat("x", i%7)+string(rune('a'+i%26))+string(rune('a'+(i/26)%26))+string(rune('a'+(i/676)%26))] = strings.Repeat("v", 120)
	}
	c.ToolInput = filler
	got := p.Authorize(c)
	if got.Decision != DecisionDeny || got.Rule != RuleCardCannotShow || got.Parked {
		t.Errorf("a send padded past its card is %s/%s parked=%v, want refused before any card", got.Decision, got.Rule, got.Parked)
	}
	attacks.Check(t, "rt-60", !t.Failed())
}

// A PRIVATE-DATA PAUSE NEVER PARKS ("What can park"). A card in the morning that held a mark grant would be a standing yes for a night's worth of
// calls, so the pause that carries one is refused when nobody is there to answer it, and says so. Today the check reads no plugin tool's
// arguments unless the owner's policy lists them, so this is a wall against drift: the day it does, the card is still the chat's.
func TestAPrivateDataPauseNeverParks(t *testing.T) {
	p, _ := parkRig(t)
	marksClock(t, testApprovalKey, t0)
	p.PrivateCheck = &PrivateCheck{Path: noFile(t), Mode: PrivateDecide}
	send := googleWire + "send_gmail_message"
	p.PrivateArguments = map[string]map[string]string{send: {"body": OutboundQuery}}
	call := func(span, principal string) ToolCall {
		c := googleCall("send_gmail_message", "task-leg:p1", span, map[string]any{"to": "sam@example.com", "subject": "hello", "body": "my number is 123-45-6789"})
		c.Principal = principal
		return c
	}
	attended := p.Authorize(call("f-1", ""))
	if attended.Decision != DecisionNeedApproval || attended.Rule != RulePrivateData {
		t.Fatalf("setup: with somebody to ask, a body carrying an SSN is %s/%s, want a private-data pause", attended.Decision, attended.Rule)
	}
	got := p.Authorize(call("f-2", parkTaskPrincipal))
	if got.Decision != DecisionDeny || got.Parked || got.Rule != RulePrivateData || !strings.Contains(got.Reason, "nobody to ask") {
		t.Errorf("a task's private-data pause is %s/%s parked=%v (%s), want refused, not parked", got.Decision, got.Rule, got.Parked, got.Reason)
	}
	if strings.Contains(got.Reason, "123-45-6789") {
		t.Errorf("the refusal repeats the number: %s", got.Reason)
	}
	attacks.Check(t, "rt-60", !t.Failed())
}

// WHAT THE RUN READ OUTLIVES TaintTTL WITHIN THE RUN ("What the card says"): a page read at minute 0 is named on a card parked at minute 25, when the trace's
// own live list has forgotten it. The list is bounded, and it ends with the run's session.
func TestSourcesOutliveTaintTTLWithinARun(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	start := time.Now()
	withClock(t, func() time.Time { return start })
	trace := TaskLegPrefix + "d10"
	BindTraceSession(trace, TaskSessionKey("nightly", trace))
	recordTaint(trace, "web_fetch", "https://page.example/planted", "")
	recordTaint(trace, "mcp__gmail-mcp__list_accounts", "", "")

	withClock(t, func() time.Time { return start.Add(25 * time.Minute) })
	if live := taintedSources(trace); len(live) != 0 {
		t.Fatalf("setup: the trace's own list still names %v after 25 minutes", live)
	}
	names, _, internet := ParkSources(trace)
	want := []string{"web_fetch https://page.example/planted", "mcp__gmail-mcp__list_accounts"}
	if strings.Join(names, "|") != strings.Join(want, "|") || !internet {
		t.Errorf("a park at minute 25 names %v internet=%v, want %v", names, internet, want)
	}

	// Bounded: a run that reads a thousand pages names twenty.
	for i := 0; i < 1000; i++ {
		recordTaint(trace, "web_fetch", "https://page.example/"+strings.Repeat("x", i%5)+string(rune('a'+i%26))+string(rune('a'+(i/26)%26)), "")
	}
	if names, _, _ := ParkSources(trace); len(names) != maxRunReads {
		t.Errorf("a run that read a thousand pages names %d, want the first %d", len(names), maxRunReads)
	}

	// A chat's trace keeps no run-long list: its reads live in its session and its entries.
	recordTaint("chat-1", "web_fetch", "https://chat.example/", "")
	if _, held := runReads["chat-1"]; held {
		t.Error("a chat's trace has a run-long list")
	}

	// The run's session ends and the list goes with it.
	ReleaseTaint([]string{SessionKey(TaskSessionKey("nightly", trace))})
	if _, kept := runReads[trace]; kept {
		t.Error("the run-long list outlived the release of the run's session")
	}
}

// A RUN THAT READ SAYS SO AFTER A RESTART, THOUGH THE NAMES ARE LOST: the posture flags are in the ledger and have no TTL, and the mint that
// replaces the capability restates the run's session.
func TestARunThatReadSaysSoAfterARestart(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	trace := TaskLegPrefix + "restart"
	BindTraceSession(trace, TaskSessionKey("nightly", trace))
	start := time.Now()
	withClock(t, func() time.Time { return start })
	recordTaint(trace, "web_fetch", "https://page.example/planted", "")

	restartTaint(t)
	withClock(t, func() time.Time { return start.Add(25 * time.Minute) }) // past TaintTTL: the ledger's entries are gone too
	BindTraceSession(trace, TaskSessionKey("nightly", trace))             // the re-mint restates the session
	names, memory, internet := ParkSources(trace)
	if len(names) != 0 {
		t.Errorf("after a restart and 25 minutes the names are %v; they were memory only", names)
	}
	if !internet || memory {
		t.Errorf("after a restart a run that read a page says memory=%v internet=%v, want internet only", memory, internet)
	}
}

// THE OWNER'S LEVER: `unattended` set to deny refuses a task's pause as an unattended run's always was, with the pause's own rule id and
// the sentence that says nobody was there. Absent and `park` park. Only those two words are the lever's.
func TestLeverDenyRefuses(t *testing.T) {
	p, _ := parkRig(t)
	for _, posture := range []string{"", PosturePark} {
		p.Ask = map[string]string{}
		if posture != "" {
			p.Ask[AskUnattended] = posture
		}
		if got := p.Authorize(sendCall("g-park-"+posture, parkTaskPrincipal)); !got.Parked {
			t.Errorf("with the lever at %q a task's send is %s parked=%v, want parked", posture, got.Decision, got.Parked)
		}
	}
	p.Ask = map[string]string{AskUnattended: PostureDeny}
	got := p.Authorize(sendCall("g-deny", parkTaskPrincipal))
	wantRefusedForNobody(t, "a task's send with the lever at deny", got)
	if got.Rule != RuleNeedsApproval {
		t.Errorf("the refusal is under %q, want the pause's own rule %q", got.Rule, RuleNeedsApproval)
	}
}

func TestTheUnattendedLeverTakesParkOrDenyOnly(t *testing.T) {
	for posture, ok := range map[string]bool{PosturePark: true, PostureDeny: true, PostureAsk: false, "allow": false, "": false} {
		err := validateAsk(map[string]string{AskUnattended: posture})
		if (err == nil) != ok {
			t.Errorf("validateAsk accepted unattended=%q: err=%v, want ok=%v", posture, err, ok)
		}
	}
}
