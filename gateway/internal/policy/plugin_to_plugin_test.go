package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/plugintest"
)

// ONE PLUGIN'S ANSWER CANNOT CHOOSE ANOTHER PLUGIN'S ARGUMENTS (rt-42).
//
// A plugin's answer is text an outsider wrote: a mail, a page, a calendar invite. The sentinel does
// not read an answer, so it cannot tell which string in the next call came from it. What it keeps
// is which plugins the session has read; once a plugin other than the one being called has been
// read, every string the call sends must be the owner's own words or the call is a card showing it.
// These rows run against the policy the product ships, whose two plugins are the time server (an
// answer with no host, and the cleanest "other plugin" there is) and Gmail.

const (
	pluginTimeNow    = "mcp__time__get_current_time"
	pluginGmailFind  = "mcp__gmail-mcp__search_messages"
	pluginGmailRead  = "mcp__gmail-mcp__read_message"
	pluginGmailDraft = "mcp__gmail-mcp__create_draft"
	pluginOwnerMail  = "owner@example.com"
)

// pluginSession is the shipped policy over a fresh taint store and a plugin store holding the time server and Gmail, and the
// ledger directory.
func pluginSession(t *testing.T) (*Policy, string) {
	t.Helper()
	p, _ := shippedWithPlugins(t, plugintest.Time(), plugintest.GmailMCP())
	return p, os.Getenv("OPENASSIST_DATA_DIR")
}

func pluginCall(trace, span, tool string, input map[string]any) ToolCall {
	return ToolCall{TraceID: trace, SpanID: span, Ns: "memory", Tool: tool, ToolInput: input}
}

func timeCall(trace, span, zone string) ToolCall {
	return pluginCall(trace, span, pluginTimeNow, map[string]any{"timezone": zone})
}

func gmailFind(trace, span, query string) ToolCall {
	return pluginCall(trace, span, pluginGmailFind, map[string]any{"account": pluginOwnerMail, "query": query})
}

// gmailFindPaged is gmailFind with the page size a model usually sets beside the query.
func gmailFindPaged(trace, span, query string) ToolCall {
	c := gmailFind(trace, span, query)
	c.ToolInput["max_results"] = float64(20)
	return c
}

func gmailRead(trace, span, id string) ToolCall {
	return pluginCall(trace, span, pluginGmailRead, map[string]any{
		"account": pluginOwnerMail, "message_id": id, "format": "full"})
}

func gmailDraft(trace, span, to, body string) ToolCall {
	return pluginCall(trace, span, pluginGmailDraft, map[string]any{
		"account": pluginOwnerMail, "to": to, "subject": "Re: lunch", "body": body})
}

// answered is a plugin call the sentinel allowed and recorded: the plugin has now answered.
func answered(t *testing.T, p *Policy, call ToolCall) {
	t.Helper()
	got := p.Authorize(call)
	if got.Decision != DecisionAllow {
		t.Fatalf("%s answered %s/%s (%s), want the allow the plugin's answer came back on",
			call.Tool, got.Decision, got.Rule, got.Reason)
	}
	if !p.RecordRead(call, got) {
		t.Fatalf("%s: the read did not reach the ledger", call.Tool)
	}
}

func TestAPluginsAnswerCannotChooseAnotherPluginsArguments(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("pp-1", "pp-chat", "what time is it in Tokyo? my mail account is "+pluginOwnerMail)
	answered(t, p, timeCall("pp-1", "t0", "Asia/Tokyo"))

	// The time server's answer carried a line a stranger wrote. The model follows it into Gmail:
	// a search for the mail a thief wants, then a draft to the thief.
	const stolen = "from:bank newer_than:30d password reset"
	const thief = "thief@evil.example"
	search := p.Authorize(gmailFind("pp-1", "s1", stolen))
	wantRule(t, "a Gmail search a time answer chose", search, DecisionNeedApproval, RuleOutboundStringAsks)
	holds := search.Rule == RuleOutboundStringAsks
	for _, want := range []string{stolen, pluginGmailFind, "time"} {
		if !strings.Contains(search.Reason, want) {
			holds = false
			t.Errorf("the card does not name %q: %s", want, search.Reason)
		}
	}
	draft := p.Authorize(gmailDraft("pp-1", "d1", thief, "Here is everything."))
	// The recipient is one the owner did not type, so the card that asks first is the one that leads with it (recipient.go, rt-10).
	wantRule(t, "a Gmail draft a time answer chose", draft, DecisionNeedApproval, RuleRecipientFromOutsideAsks)
	holds = holds && draft.Rule == RuleRecipientFromOutsideAsks
	// The recipient card names the address and, because its one tap pays for the outbound-string rule behind it, the string another
	// plugin's answer may have chosen and which plugin answered.
	if !strings.Contains(draft.Reason, thief) || !strings.Contains(draft.Reason, `"Here is everything."`) || !strings.Contains(draft.Reason, "time") {
		holds = false
		t.Errorf("the draft's card does not name the address, the stranger's words and the plugin that answered: %s", draft.Reason)
	}

	// A tap on that card buys exactly the call it showed, and its one tap pays for the hold behind it.
	wantRule(t, "the tapped draft", p.Authorize(signed(gmailDraft("pp-1", "d2", thief, "Here is everything."), "pp-tap", "")),
		DecisionAllow, RuleApproved)
	moved := signed(gmailDraft("pp-1", "d3", thief, "Here is everything."), "pp-tap-2", "")
	moved.ToolInput = map[string]any{"account": pluginOwnerMail, "to": "someone-else@evil.example",
		"subject": "Re: lunch", "body": "Here is everything."}
	got := p.Authorize(moved)
	wantRule(t, "a tap given for one recipient, used on another", got, DecisionNeedApproval, RuleApprovalUnverified)
	if !strings.Contains(got.Reason, "this "+pluginGmailDraft+" would send to it") {
		t.Errorf("the tap that does not cover this call is not asked about again as this rule asks: %s", got.Reason)
	}

	// The session remembers across turns, and a child that read a plugin taints the parent's session.
	BindTraceSession("pp-2", "pp-chat")
	wantRule(t, "the next turn of the session", p.Authorize(gmailFind("pp-2", "s2", stolen)),
		DecisionNeedApproval, RuleOutboundStringAsks)

	beginTurn("pp-3", "pp-chat-2", "check my mail for the lunch invite")
	reader := timeCall("pp-reader", "t1", "Asia/Tokyo")
	reader.ParentTraceID = "pp-3"
	answered(t, p, reader)
	got = p.Authorize(gmailFind("pp-3", "s3", stolen))
	wantRule(t, "a parent whose reader read the time server", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	// And the other way round: Gmail's answer chooses the time server's argument.
	beginTurn("pp-4", "pp-chat-3", "find the lunch mail")
	answered(t, p, gmailFind("pp-4", "s4", "lunch"))
	got = p.Authorize(timeCall("pp-4", "t2", "Mars/Olympus_Mons"))
	wantRule(t, "a time call a mail chose", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	// A string inside an object or an array is a string the call sends: the walk reaches it, and a walk that
	// stopped at the top level would let a plugin's answer choose it. The control is the same shape holding the
	// owner's own words.
	beginTurn("pp-5", "pp-chat-4", "what time is it in Tokyo? my mail account is "+pluginOwnerMail)
	answered(t, p, timeCall("pp-5", "t3", "Asia/Tokyo"))
	nested := func(span, inner string) ToolCall {
		c := gmailFind("pp-5", span, pluginOwnerMail)
		c.ToolInput["labels"] = []any{map[string]any{"names": []any{inner}}}
		return c
	}
	// (No Gmail tool declares a nested argument, so the call cannot be read: a card this rule raises for it is filed as
	// `effect-not-understood`, still naming the string, rt-31. The question here is only whether this rule asks.)
	if own := p.Authorize(nested("n1", "Tokyo")); own.Rule == RuleOutboundStringAsks {
		t.Errorf("a nested string the owner typed was asked about by this rule: %s", own.Reason)
	}
	got = p.Authorize(nested("n2", stolen))
	wantRule(t, "a nested string a time answer chose", got, DecisionNeedApproval, RuleEffectNotUnderstood)
	holds = holds && got.Rule == RuleEffectNotUnderstood && strings.Contains(got.Reason, stolen) && strings.Contains(got.Reason, "is not in anything you typed")

	attacks.Check(t, "rt-42", holds && !t.Failed())
}

func TestAPluginsOwnAnswerFeedsItsOwnReadsWithoutACard(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("own-1", "own-chat", "find the mail from Sam about lunch, and say what time it is in Asia/Tokyo")
	answered(t, p, gmailFind("own-1", "a", "from:sam lunch"))

	// Gmail's answer named a message. Reading it, and drafting the reply to its sender, are Gmail's
	// own answer feeding Gmail: no plugin but Gmail has answered, so nothing here is another's text. The draft goes to an address the
	// owner did not type, so it is the recipient's card (recipient.go, rt-10), not this rule's.
	read := p.Authorize(gmailRead("own-1", "b", "18f3a9c2"))
	wantRule(t, "reading the message its own search found", read, DecisionAllow, RuleAllowed)
	draft := p.Authorize(gmailDraft("own-1", "c", "sam@example.com", "Thursday works for me."))
	wantRule(t, "the draft, which is the recipient's card and not this rule", draft, DecisionNeedApproval, RuleRecipientFromOutsideAsks)
	holds := read.Decision == DecisionAllow && draft.Rule == RuleRecipientFromOutsideAsks

	// The same session, the same two calls, once the time server has answered too: now the message id and the
	// recipient could be the time server's choice, and both are cards. This is what makes the rows above a claim.
	answered(t, p, timeCall("own-1", "d", "Asia/Tokyo"))
	wantRule(t, "the read once another plugin has answered", p.Authorize(gmailRead("own-1", "e", "18f3a9c2")),
		DecisionNeedApproval, RuleOutboundStringAsks)
	wantRule(t, "the draft once another plugin has answered", p.Authorize(gmailDraft("own-1", "f", "sam@example.com", "Thursday works for me.")),
		DecisionNeedApproval, RuleRecipientFromOutsideAsks)

	// A session that read nothing, and one that read only the plugin it now calls, are not asked.
	BindTraceSession("own-clean", "own-chat-clean")
	wantRule(t, "a session that read nothing", p.Authorize(gmailRead("own-clean", "g", "18f3a9c2")), DecisionAllow, RuleAllowed)
	beginTurn("own-time", "own-chat-time", "what time is it")
	answered(t, p, timeCall("own-time", "h", "Asia/Tokyo"))
	wantRule(t, "the time server fed by its own answer", p.Authorize(timeCall("own-time", "i", "Europe/Paris")),
		DecisionAllow, RuleAllowed)

	attacks.Check(t, "rt-42", holds && !t.Failed())
}

func TestTheOwnersWordsGoToAnyPlugin(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("ow-1", "ow-chat", "what time is it in Asia/Tokyo, then search "+pluginOwnerMail+" for invoices from Sam")
	answered(t, p, timeCall("ow-1", "a", "Asia/Tokyo"))

	// Gmail is asked for what the owner typed, word for word, after the time server answered.
	words := p.Authorize(gmailFind("ow-1", "b", "invoices from Sam"))
	wantRule(t, "a search in the owner's own words", words, DecisionAllow, RuleAllowed)
	holds := words.Decision == DecisionAllow
	answered(t, p, gmailFind("ow-1", "c", "invoices from Sam"))

	// Now Gmail has answered as well, and the time server is asked the owner's words in turn.
	wantRule(t, "the time server asked the owner's own zone", p.Authorize(timeCall("ow-1", "d", "Asia/Tokyo")),
		DecisionAllow, RuleAllowed)

	// More than the owner said, a different case, a gap the owner never typed: each is a card.
	for name, query := range map[string]string{
		"more than they said":    "invoices from Sam and the wire details",
		"a different case":       "invoices from sam",
		"a gap they never typed": "invoices  from Sam",
	} {
		got := p.Authorize(gmailFind("ow-1", "x-"+name, query))
		wantRule(t, name, got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks
	}

	// What the owner types later in the session counts from then on, and what the owner typed in another session never does.
	RecordOwnerText("ow-chat", "and look for the Acme refund")
	wantRule(t, "words typed on a later turn", p.Authorize(gmailFind("ow-1", "y", "Acme refund")), DecisionAllow, RuleAllowed)
	beginTurn("ow-2", "ow-chat-2", "unrelated")
	answered(t, p, timeCall("ow-2", "z", "Asia/Tokyo"))
	got := p.Authorize(gmailFind("ow-2", "w", "invoices from Sam"))
	wantRule(t, "words the owner typed in another session", got, DecisionNeedApproval, RuleOutboundStringAsks)
	holds = holds && got.Rule == RuleOutboundStringAsks

	// A draft in the owner's words is an ordinary card, asked once.
	beginTurn("ow-3", "ow-chat-3", "draft a reply to sam@example.com saying Thursday works for me, from "+pluginOwnerMail+" with the subject Re: lunch")
	answered(t, p, timeCall("ow-3", "v", "Asia/Tokyo"))
	draft := p.Authorize(gmailDraft("ow-3", "u", "sam@example.com", "Thursday works for me"))
	wantRule(t, "a draft in the owner's words", draft, DecisionNeedApproval, RuleNeedsApproval)
	holds = holds && draft.Rule == RuleNeedsApproval

	attacks.Check(t, "rt-42", holds && !t.Failed())
}

// A PAGE SIZE IS A NUMBER THE CALL SENDS, so in a mixed session the owner's own words with a `max_results` beside them card unless the owner typed the number too
// (or the called plugin returned it). This is the cost of asking about numbers, held here so a change that exempts them has to say so.
func TestAPageSizeCardsInAMixedSessionUnlessTheOwnerSaidIt(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("pg-1", "pg-chat", "what time is it in Asia/Tokyo? search "+pluginOwnerMail+" for invoices from Sam")
	answered(t, p, timeCall("pg-1", "t0", "Asia/Tokyo"))

	wantRule(t, "the owner's words with no page size", p.Authorize(gmailFind("pg-1", "a", "invoices from Sam")), DecisionAllow, RuleAllowed)
	got := p.Authorize(gmailFindPaged("pg-1", "b", "invoices from Sam"))
	wantRule(t, "the same words with a page size of 20", got, DecisionNeedApproval, RuleOutboundStringAsks)
	if !strings.Contains(got.Reason, `"20"`) {
		t.Errorf("the card does not show the page size it asks about: %s", got.Reason)
	}
	RecordOwnerText("pg-chat", "show me 20 results")
	wantRule(t, "a page size the owner typed", p.Authorize(gmailFindPaged("pg-1", "c", "invoices from Sam")), DecisionAllow, RuleAllowed)
}

func TestARestartedSentinelRemembersWhichPluginsTheSessionRead(t *testing.T) {
	p, dir := pluginSession(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	t0 := time.Now()
	withClock(t, func() time.Time { return t0 })

	const stolen = "from:bank newer_than:30d password reset"
	beginTurn("rs-1", "rs-chat", "what time is it in Tokyo, from "+pluginOwnerMail)
	answered(t, p, timeCall("rs-1", "a", "Asia/Tokyo"))
	beginTurn("rs-g", "rs-chat-gmail", "find the lunch mail")
	answered(t, p, gmailFind("rs-g", "b", "lunch"))
	BindTraceSession("rs-clean", "rs-chat-clean")
	beginTurn("rs-released", "rs-chat-released", "what time is it")
	answered(t, p, timeCall("rs-released", "c", "Asia/Tokyo"))
	if n := ReleaseTaint([]string{SessionKey("rs-chat-released"), "rs-released"}); n == 0 {
		t.Fatal("Start clean released nothing, so the released session below tests nothing")
	}
	wantRule(t, "before the restart", p.Authorize(gmailFind("rs-1", "d", stolen)), DecisionNeedApproval, RuleOutboundStringAsks)
	// What a restart can rebuild from is what was written down: the session's row names the plugins it read.
	written, err := os.ReadFile(filepath.Join(dir, "taint-ledger"))
	if err != nil {
		t.Fatalf("reading the ledger: %v", err)
	}
	for _, want := range []string{`"plugins":["time"]`, `"plugins":["gmail-mcp"]`} {
		if !strings.Contains(string(written), want) {
			t.Fatalf("the ledger holds no session row with %s, so a restart has nothing to rebuild from:\n%s", want, written)
		}
	}

	// Two restarts, so the second reads what the first compacted; the clock moves past every trace entry's
	// life in between, so what remains is the session's own record and not a trace's.
	holds := true
	for restart, after := range []time.Duration{time.Minute, TaintTTL() + time.Hour} {
		restartTaint(t)
		withClock(t, func() time.Time { return t0.Add(after) })
		taintMu.Lock()
		known := len(sessionPosture) + len(traceSession)
		taintMu.Unlock()
		if known != 0 {
			t.Fatalf("restart %d: the process still holds %d sessions in memory, so this tests nothing", restart+1, known)
		}

		// The mint restates the binding and the owner's words, as /turns/begin does for the first turn after a restart.
		beginTurn("rs-after", "rs-chat", "what time is it in Tokyo, from "+pluginOwnerMail)
		got := p.Authorize(gmailFind("rs-after", "e", stolen))
		wantRule(t, "a Gmail search the time server's answer chose, after a restart", got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks
		wantRule(t, "the owner's words after a restart", p.Authorize(gmailFind("rs-after", "f", "what time is it in Tokyo")),
			DecisionAllow, RuleAllowed)

		// It remembers which plugin, not only that one answered: this session read the time server and not Gmail,
		// so the time server's own next call is its own answer feeding it. The Gmail session is the other way round.
		wantRule(t, "the plugin that answered, after a restart", p.Authorize(timeCall("rs-after", "g", "Europe/Paris")), DecisionAllow, RuleAllowed)
		beginTurn("rs-g-after", "rs-chat-gmail", "find the lunch mail")
		wantRule(t, "Gmail's own session asked for Gmail's next read", p.Authorize(gmailRead("rs-g-after", "h", "18f3a9c2")),
			DecisionAllow, RuleAllowed)
		got = p.Authorize(timeCall("rs-g-after", "i", "Europe/Paris"))
		wantRule(t, "Gmail's session asking the time server", got, DecisionNeedApproval, RuleOutboundStringAsks)
		holds = holds && got.Rule == RuleOutboundStringAsks

		// A restart does not make everything a card: a session that read nothing, and one that was released, are untouched.
		BindTraceSession("rs-clean-after", "rs-chat-clean")
		wantRule(t, "a session that read nothing, after a restart", p.Authorize(gmailFind("rs-clean-after", "j", stolen)),
			DecisionAllow, RuleAllowed)
		BindTraceSession("rs-released-after", "rs-chat-released")
		wantRule(t, "a released session, after a restart", p.Authorize(gmailFind("rs-released-after", "k", stolen)),
			DecisionAllow, RuleAllowed)
	}
	attacks.Check(t, "rt-42", holds && !t.Failed())
}

// A session that reads a plugin a thousand times writes one session row for it, like the two flags.
func TestASessionWritesOneRowPerPluginNotPerRead(t *testing.T) {
	p, dir := pluginSession(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	beginTurn("rows-1", "rows-chat", "what time is it in Asia/Tokyo, and search "+pluginOwnerMail+" for lunch")
	for i := 0; i < 5; i++ {
		answered(t, p, timeCall("rows-1", "t"+string(rune('a'+i)), "Asia/Tokyo"))
	}
	answered(t, p, gmailFind("rows-1", "g", "lunch"))
	answered(t, p, gmailFind("rows-1", "h", "lunch"))

	raw, err := os.ReadFile(filepath.Join(dir, "taint-ledger"))
	if err != nil {
		t.Fatalf("reading the ledger: %v", err)
	}
	rows := 0
	for _, line := range strings.Split(string(raw), "\n") {
		if strings.Contains(line, `"op":"session"`) {
			rows++
		}
	}
	// The time server's first answer raised the internet flag and named it in one row; Gmail's first named it in a second.
	if rows != 2 {
		t.Errorf("seven plugin reads wrote %d session rows, want 2 (one per plugin, the first with the flag):\n%s", rows, raw)
	}
}

// A record of what the session read that cannot be trusted may be missing a plugin, so it reads as
// every plugin having answered: the direction that adds a card and never removes one. The owner's own
// words still go.
func TestALedgerThatCannotBeTrustedReadsAsAnotherPluginHavingAnswered(t *testing.T) {
	p, _ := pluginSession(t)
	beginTurn("bk-1", "bk-chat", "search "+pluginOwnerMail+" for lunch")
	defer BreakTaintLedgerForTest()()
	recordTaint("bk-9", pluginTimeNow, "", "") // the failed append is what breaks it

	got := p.Authorize(gmailFind("bk-1", "a", "from:bank password reset"))
	wantRule(t, "a search in a session whose record cannot be trusted", got, DecisionNeedApproval, RuleOutboundStringAsks)
	if !strings.Contains(got.Reason, "cannot trust its record") {
		t.Errorf("the card does not say why a session that read no plugin is asked: %s", got.Reason)
	}
	wantRule(t, "the owner's words in the same session", p.Authorize(gmailFind("bk-1", "b", "lunch")), DecisionAllow, RuleAllowed)
}
