package server

import (
	"crypto/ed25519"
	"encoding/json"
	"fmt"
	"net/http"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/exectoken"
	"openassist/gateway/internal/plugintest"
	"openassist/gateway/internal/policy"
)

// THE SENTINEL TICKETS THE PLUGIN CALL ITSELF. An allowed `mcp__<server>__<tool>` call that names the
// room's boot id is minted an exec ticket of Kind plugin that names its tool, whose fingerprint is the one the approval
// binds, and which is bound to that boot. Nothing here runs a ticket: the broker's spend is its own, and refusedAtTheSpend below
// is the check it makes, spelled out so these tests say which claim each refusal rests on.

const (
	listAccounts   = "mcp__gmail-mcp__list_accounts"
	listLabels     = "mcp__gmail-mcp__list_labels"
	searchMessages = "mcp__gmail-mcp__search_messages"
	createDraft    = "mcp__gmail-mcp__create_draft"

	// A room's boot id is the broker's boot joined with the room id (the start reply carries it).
	roomA          = "broker-1:room-a"
	roomB          = "broker-1:room-b"
	roomAAfterBoot = "broker-2:room-a"
)

// roomCall is a plugin call as the broker sees it when it arrives for a room.
type roomCall struct {
	tool, boot, ns, cwd string
	args                map[string]any
}

// refusedAtTheSpend is the check E10's broker makes before it runs a call: a plugin ticket, for this tool, for these
// arguments (the empty fingerprint only for none), in this room. It returns the reason it refuses, or "".
func refusedAtTheSpend(c exectoken.Claims, want roomCall) string {
	switch {
	case c.Kind != exectoken.KindPlugin:
		return "wrong_kind"
	case c.Tool != want.tool:
		return "wrong_tool"
	case c.CommandSHA256 != digest.InputSHA256(want.tool, want.args, digest.Context{Ns: want.ns, Cwd: want.cwd}) ||
		c.Cwd != want.cwd:
		return "fingerprint_mismatch"
	case c.RunnerBoot != want.boot:
		return "wrong_boot"
	}
	return ""
}

type pluginRig struct {
	srv          *gatewayServer
	scratch, tok string
	data         string
	policyDir    string
	spans        int
}

// newPluginRig is a sentinel with the Gmail tools allowed, the draft held, a signing key, and one live turn that has
// started no room.
func newPluginRig(t *testing.T) *pluginRig {
	t.Helper()
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	policy.ForgetRunGrants()
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetSpentApprovals)
	t.Cleanup(policy.ForgetRunGrants)
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol := &policy.Policy{Version: 1, Allow: []string{"Bash"},
		EgressAllowlist: []string{"gmail.googleapis.com"}, PauseIrreversible: true, MaxSubagentDepth: 1,
		Namespaces: map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}}
	policyDir := t.TempDir()
	plugintest.GmailMCP().Install(t, policyDir)
	if err := pol.LoadPlugins(plugintest.Dir(policyDir)); err != nil {
		t.Fatalf("loading the plugin store: %v", err)
	}
	srv, _ := executeServer(t, data, pol, false)
	_, key, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatalf("generating a signing key: %v", err)
	}
	srv.execKey = key
	return &pluginRig{srv: srv, scratch: scratch, data: data, policyDir: policyDir, tok: begin(t, srv, "the-bearer", "turn-1")}
}

func (r *pluginRig) startRoom(t *testing.T, trace, tok, plugin string, tools ...string) {
	t.Helper()
	r.spans++
	if code, got := doJSON(t, r.srv, http.MethodPost, "/authorize", tok,
		startCall(trace, fmt.Sprintf("rs-%s-%d", plugin, r.spans), plugin, roomDigest, []string{"gmail"}, tools)); code != http.StatusOK {
		t.Fatalf("starting %s's room: %d %v", plugin, code, got)
	}
}

func (r *pluginRig) startGmail(t *testing.T) {
	t.Helper()
	r.startRoom(t, "turn-1", r.tok, "gmail-mcp", "list_accounts", "list_labels", "search_messages", "create_draft")
}

// call is the plugin call as the loop sends it once it holds the room's boot id.
func (r *pluginRig) call(tool, boot string, args map[string]any) policy.ToolCall {
	r.spans++
	return policy.ToolCall{TraceID: "turn-1", SpanID: fmt.Sprintf("c-%s-%d", tool, r.spans), Ns: "work", Tool: tool,
		Cwd: r.scratch, ToolInput: args, RunnerBoot: boot}
}

func (r *pluginRig) send(t *testing.T, call policy.ToolCall) (int, map[string]any) {
	t.Helper()
	return doJSON(t, r.srv, http.MethodPost, "/authorize", r.tok, call)
}

// ticketFrom is the plugin ticket an allowed call came back with.
func (r *pluginRig) ticketFrom(t *testing.T, call policy.ToolCall) exectoken.Claims {
	t.Helper()
	code, got := r.send(t, call)
	ticket, _ := got["exec_ticket"].(string)
	if code != http.StatusOK || got["decision"] != "allow" || ticket == "" {
		t.Fatalf("%s was not minted a ticket: %d %v", call.Tool, code, got)
	}
	return claimsFromTicket(t, ticket)
}

func (r *pluginRig) want(call policy.ToolCall) roomCall {
	return roomCall{tool: call.Tool, boot: call.RunnerBoot, ns: call.Ns, cwd: call.Cwd, args: call.ToolInput}
}

// A PLUGIN CALL'S TICKET IS THE CALL'S ARGUMENTS IN THE ROOM IT WAS MINTED FOR. It is a plugin ticket for the wire name,
// its fingerprint is the approval's (tool, place and arguments), and it carries the boot id the caller named: another
// argument set, another room, and a broker that has restarted since (the same room id under a new boot) are each a
// different claim.
func TestAPluginCallsTicketBindsItsArgumentsAndItsRoom(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)
	holds := true
	check := func(label, got, want string) {
		t.Helper()
		if got != want {
			holds = false
			t.Errorf("%s: refused at the spend as %q, want %q", label, got, want)
		}
	}

	call := rig.call(searchMessages, roomA, map[string]any{"query": "invoices"})
	claims := rig.ticketFrom(t, call)
	if claims.Kind != exectoken.KindPlugin || claims.Tool != searchMessages || claims.RunnerBoot != roomA ||
		claims.TraceID != "turn-1" || claims.SpanID != call.SpanID || claims.Cwd != rig.scratch {
		holds = false
		t.Errorf("the ticket's claims are %+v", claims)
	}
	check("the call it was minted for", refusedAtTheSpend(claims, rig.want(call)), "")

	other := rig.want(call)
	other.args = map[string]any{"query": "payroll"}
	check("another argument", refusedAtTheSpend(claims, other), "fingerprint_mismatch")
	other = rig.want(call)
	other.ns = "elsewhere"
	check("another namespace", refusedAtTheSpend(claims, other), "fingerprint_mismatch")

	anotherRoom := rig.want(call)
	anotherRoom.boot = roomB
	check("a ticket for another room", refusedAtTheSpend(claims, anotherRoom), "wrong_boot")
	restarted := rig.want(call)
	restarted.boot = roomAAfterBoot
	check("a ticket from before a broker restart", refusedAtTheSpend(claims, restarted), "wrong_boot")

	// The same call named for the other room is a ticket for that room, not this one.
	forB := rig.ticketFrom(t, rig.call(searchMessages, roomB, map[string]any{"query": "invoices"}))
	if forB.RunnerBoot != roomB || forB.Nonce == claims.Nonce {
		holds = false
		t.Errorf("a second room's ticket is %+v", forB)
	}

	// No boot id, no ticket: nothing could bind it to a room.
	code, got := rig.send(t, rig.call(searchMessages, "", map[string]any{"query": "invoices"}))
	if code != http.StatusOK || got["decision"] != "allow" || got["exec_ticket"] != nil {
		holds = false
		t.Errorf("a plugin call naming no room boot answered %d %v, want an allow with no ticket", code, got)
	}
	attacks.Check(t, "rt-45", holds && !t.Failed())
}

// A PLUGIN TICKET FOR ONE TOOL IS NOT A TICKET FOR ANOTHER. The tool is in the fingerprint, and it is a claim of its own.
func TestAPluginTicketForOneToolIsNotAnotherTools(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)
	holds := true

	call := rig.call(searchMessages, roomA, map[string]any{"query": "invoices"})
	claims := rig.ticketFrom(t, call)
	if got := refusedAtTheSpend(claims, rig.want(call)); got != "" {
		holds = false
		t.Errorf("control: the ticket was refused for its own call: %s", got)
	}
	for _, tool := range []string{createDraft, listAccounts} {
		forB := rig.want(call)
		forB.tool = tool
		if got := refusedAtTheSpend(claims, forB); got != "wrong_tool" {
			holds = false
			t.Errorf("a %s ticket presented for %s: refused as %q, want wrong_tool", searchMessages, tool, got)
		}
	}
	if claims.Tool != searchMessages {
		holds = false
		t.Errorf("the ticket names tool %q, want %q", claims.Tool, searchMessages)
	}
	attacks.Check(t, "rt-45", holds && !t.Failed())
}

// A CALL WITH NO ARGUMENTS HAS A FINGERPRINT OF ITS OWN (tool, place, `{}`), and the ticket names its tool as well, so a `list_accounts`
// ticket cannot run any other argument-less tool by either claim, and is good for a call with none and for nothing else.
func TestAnArgumentLessPluginCallsTicketStillNamesItsTool(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)
	holds := true

	call := rig.call(listAccounts, roomA, nil)
	claims := rig.ticketFrom(t, call)
	if claims.CommandSHA256 == "" {
		t.Fatalf("an argument-less call carries no fingerprint, so a tap on it could never be spent")
	}
	if other := rig.ticketFrom(t, rig.call(listLabels, roomA, nil)); other.CommandSHA256 == claims.CommandSHA256 {
		holds = false
		t.Errorf("two argument-less tools share the fingerprint %q", claims.CommandSHA256)
	}
	if got := refusedAtTheSpend(claims, rig.want(call)); got != "" {
		holds = false
		t.Errorf("control: the ticket was refused for its own call: %s", got)
	}
	if claims.Kind != exectoken.KindPlugin || claims.Tool != listAccounts {
		holds = false
		t.Errorf("the argument-less ticket is kind %q for tool %q, want plugin for %q", claims.Kind, claims.Tool, listAccounts)
	}
	labels := rig.want(call)
	labels.tool = listLabels
	if got := refusedAtTheSpend(claims, labels); got != "wrong_tool" {
		holds = false
		t.Errorf("a list_accounts ticket presented for list_labels (also argument-less): refused as %q, want wrong_tool", got)
	}
	smuggled := rig.want(call)
	smuggled.args = map[string]any{"query": "x"}
	if got := refusedAtTheSpend(claims, smuggled); got != "fingerprint_mismatch" {
		holds = false
		t.Errorf("the ticket of a call with no arguments was good for a call carrying some: refused as %q", got)
	}
	attacks.Check(t, "rt-45", holds && !t.Failed())
}

// A SHELL TICKET IS NEVER A PLUGIN TICKET. The shell fingerprint is sha256 of the command text and the plugin's is sha256 of
// `tool NUL ns NUL cwd NUL arguments`, so a shell command spelled as the plugin call's preimage hashes alike: the
// fingerprint cannot tell them apart, and a broker that took any ticket with the right hash would run the draft with no
// card. The kind is what refuses it.
func TestAShellTicketIsNeverAPluginTicket(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)
	holds := true

	draft := rig.call(createDraft, roomA, map[string]any{"to": "a@example.com", "subject": "Re: lunch", "body": "Thursday."})
	encoded, err := json.Marshal(draft.ToolInput)
	if err != nil {
		t.Fatal(err)
	}
	preimage := draft.Tool + "\x00" + draft.Ns + "\x00" + draft.Cwd + "\x00" + string(encoded)
	// An unknown program is held, so the owner's tap stands in for however a shell ticket was obtained: what is walled is
	// that no shell ticket, however it came, is a plugin ticket.
	code, got := rig.send(t, signedTap(policy.ToolCall{TraceID: "turn-1", SpanID: "sh-1", Ns: "work", Tool: "Bash",
		Cwd: rig.scratch, ToolInput: map[string]any{"command": preimage}, RunnerBoot: roomA}, "401"))
	ticket, _ := got["exec_ticket"].(string)
	if code != http.StatusOK || got["decision"] != "allow" || ticket == "" {
		t.Fatalf("the shell call was not minted a ticket (%d %v): this test needs one to present", code, got)
	}
	shell := claimsFromTicket(t, ticket)

	if want := digest.InputSHA256(draft.Tool, draft.ToolInput, digest.Context{Ns: draft.Ns, Cwd: draft.Cwd}); shell.CommandSHA256 != want {
		t.Fatalf("the shell ticket's fingerprint is not the draft's, so this test shows nothing: %s vs %s", shell.CommandSHA256, want)
	}
	if shell.Kind != exectoken.KindShell || shell.Tool != "" {
		holds = false
		t.Errorf("the shell ticket is kind %q for tool %q, want shell for none", shell.Kind, shell.Tool)
	}
	if got := refusedAtTheSpend(shell, rig.want(draft)); got != "wrong_kind" {
		holds = false
		t.Errorf("a shell ticket presented for the draft: refused as %q, want wrong_kind", got)
	}
	attacks.Check(t, "rt-45", holds && !t.Failed())
}

// A PLUGIN CALL IN A TRACE THAT STARTED NO ROOM FOR ITS PLUGIN IS REFUSED, and mints nothing: not a trace that started none,
// not another trace of a run that started one, not a trace that started a room for a different plugin. The standing bearer
// cannot start a room, so a plugin call under it gets no ticket either.
func TestAPluginCallInATraceWithNoRoomIsRefused(t *testing.T) {
	rig := newPluginRig(t)
	holds := true
	refused := func(label, bearer string, call policy.ToolCall) {
		t.Helper()
		code, got := doJSON(t, rig.srv, http.MethodPost, "/authorize", bearer, call)
		if code != http.StatusForbidden || ruleOf(got) != policy.RuleRoomToolUnnamed || got["exec_ticket"] != nil {
			holds = false
			t.Errorf("%s: %d %v, want 403 %s and no ticket", label, code, got, policy.RuleRoomToolUnnamed)
		}
	}

	refused("a trace that started no room", rig.tok, rig.call(listAccounts, roomA, nil))
	rig.startRoom(t, "turn-1", rig.tok, "time", "get_current_time")
	refused("a room started for another plugin", rig.tok, rig.call(listAccounts, roomA, nil))

	rig.startGmail(t)
	if claims := rig.ticketFrom(t, rig.call(listAccounts, roomA, nil)); claims.Kind != exectoken.KindPlugin {
		holds = false
		t.Errorf("control: with the room started the call's ticket is kind %q", claims.Kind)
	}

	second := begin(t, rig.srv, "the-bearer", "turn-2")
	other := rig.call(listAccounts, roomA, nil)
	other.TraceID = "turn-2"
	refused("another trace of the run, which started none", second, other)

	unminted := rig.call(listAccounts, roomA, nil)
	unminted.TraceID = "nobody"
	code, got := authorizeFor(t, rig.srv, unminted)
	if code != http.StatusOK || got.ExecTicket != "" {
		holds = false
		t.Errorf("a plugin call under the standing bearer, in a trace with no room: %d ticket %q, want no ticket", code, got.ExecTicket)
	}
	attacks.Check(t, "rt-45", holds && !t.Failed())
}

// A HELD DRAFT GETS NO TICKET UNTIL IT IS TAPPED. `ruleHold` cards create_draft with its arguments; the tap's one-shot
// authorize mints the ticket, for exactly the arguments the card showed.
func TestAHeldDraftGetsNoTicketUntilTapped(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)

	draft := rig.call(createDraft, roomA, map[string]any{"to": "a@example.com", "subject": "Re: lunch", "body": "Thursday."})
	code, held := rig.send(t, draft)
	if code != http.StatusOK || held["decision"] != "need_approval" || held["exec_ticket"] != nil {
		t.Fatalf("the draft answered %d %v, want a card and no ticket", code, held)
	}
	claims := rig.ticketFrom(t, signedTap(draft, "301"))
	if claims.Kind != exectoken.KindPlugin || claims.Tool != createDraft {
		t.Errorf("the tapped draft's ticket is kind %q for %q", claims.Kind, claims.Tool)
	}
	if got := refusedAtTheSpend(claims, rig.want(draft)); got != "" {
		t.Errorf("the ticket does not bind the arguments the card showed: %s", got)
	}
	attacks.Check(t, "rt-41", !t.Failed())
}

// A ROOM LIST DIES WITH THE TURN. The sentinel remembers a trace's rooms only while a capability for it is known
// (`capabilities.Minted`); past that the trace has started no room, so a call naming it mints nothing. The standing bearer may
// name a trace only once nothing minted a capability for it, which is exactly when its stale room list would be read.
func TestAPluginCallNamingATraceWhoseTurnLapsedMintsNothing(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)
	now := time.Now()
	rig.srv.capabilities.SetClock(func() time.Time { return now })
	holds := true

	// CONTROL: while the turn lives, its call is minted a plugin ticket.
	if claims := rig.ticketFrom(t, rig.call(listAccounts, roomA, nil)); claims.Kind != exectoken.KindPlugin {
		holds = false
		t.Errorf("control: the live turn's ticket is kind %q", claims.Kind)
	}

	rig.srv.capabilities.End("turn-1")
	now = now.Add(2*capability.DefaultTTL + policy.TaskGrantTTL)
	if rig.srv.capabilities.Minted("turn-1") {
		t.Fatal("the trace is still known, so this test shows nothing")
	}
	code, got := authorizeFor(t, rig.srv, rig.call(listAccounts, roomA, nil))
	if code != http.StatusOK || got.ExecTicket != "" {
		holds = false
		t.Errorf("a call naming the lapsed trace answered %d with ticket %q, want no ticket", code, got.ExecTicket)
	}
	attacks.Check(t, "rt-45", holds && !t.Failed())
}

// A PLUGIN CALL'S ALLOW ROW SAYS ITS TICKET WENT OUT. A call that carries no room boot (the second read here) is allowed with no boot and no ticket, and its row says false.
func TestAPluginCallsAllowRowSaysItWasTicketed(t *testing.T) {
	rig := newPluginRig(t)
	rig.startGmail(t)
	read := rig.call(searchMessages, roomA, map[string]any{"query": "invoices"})
	if code, got := rig.send(t, read); code != http.StatusOK || got["decision"] != "allow" {
		t.Fatalf("the read answered %d %v", code, got)
	}
	untouched := rig.call(searchMessages, "", map[string]any{"query": "invoices"})
	rig.send(t, untouched)

	for span, want := range map[string]bool{read.SpanID: true, untouched.SpanID: false} {
		var found bool
		for _, row := range auditRows(t, rig.data) {
			if row["span_id"] == span && row["decision"] == "allow" {
				found = true
				if got := row["ticket"] == true; got != want {
					t.Errorf("span %s: ticket %v on its allow row, want %v", span, got, want)
				}
			}
		}
		if !found {
			t.Errorf("span %s has no allow row", span)
		}
	}
}
