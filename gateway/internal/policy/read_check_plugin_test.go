package policy

import (
	"openassist/gateway/internal/plugintest"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// THE CHECK AT A PLUGIN'S DOOR (docs/specs/read-leak.md, "The decision" and "What counts as a read, and what is checked"). A plugin WRITE already asks (E2's card for a string another plugin's answer chose, doctrine
// rule 8's for a turn that read something untrusted, the hold), and overnight it parks. A new private-data pause there would turn a parked write into a
// refusal, so a run of words the session read that a write carries only RIDES on whichever of those asks: the card wears From, To and What leaves, and its rule
// and its parking are what they were. A READ-class tool on a room that reaches a host is the one plugin sink that is a rule: E2 asks about text one plugin
// returned only when it goes to another plugin, so a note carried to a plugin's own read was never seen, and the room's own traffic cannot be.

const noteBody = "Notes for the house. " + warrantyLine + " and the receipt is in the blue folder."

// hostRig is the shipped rails over the time server, Gmail (a host, three reads and a draft) and Google Workspace (a second host), with the read check
// deciding.
func hostRig(t *testing.T) (*Policy, string, *plugintest.Plugin) {
	t.Helper()
	gm := plugintest.GmailMCP()
	p, root := shippedWithPlugins(t, plugintest.Time(), gm, plugintest.Google())
	p.ReadCheck = &ReadCheck{Words: ReadWordsDefault, Mode: PrivateDecide}
	return p, root, gm
}

// noteRead is a turn that read one of the owner's notes: the sentinel recorded the read and was told its words.
func noteRead(t *testing.T, trace, session, said string) {
	t.Helper()
	beginTurn(trace, session, said)
	sawRead(t, trace, "note-"+trace, "memory_read", map[string]any{"path": "notes/house.md"})
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourceMemory, Span: "note-" + trace, Text: noteBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
}

// A NOTE CARRIED TO A HOST-REACHING PLUGIN'S READ CARDS (docs/specs/read-leak.md, "What counts as a read, and what is checked"): E2 misses it (the note is no plugin's answer), and the room's own traffic cannot be seen.
// The control is the same call with the check off, and a read of a plugin with no host, which has nowhere to carry it.
func TestAHostRoomReadCardsOnANoteLine(t *testing.T) {
	p, _, _ := hostRig(t)
	noteRead(t, "hr-1", "hr-chat", "look through my house notes")
	find := gmailFind("hr-1", "s-1", warrantyLine)

	off := *p
	off.ReadCheck = nil
	if got := off.Authorize(find); got.Decision != DecisionAllow {
		t.Fatalf("control: with the check off a note line in a Gmail search answered %s/%s; E2 is meant to miss it", got.Decision, got.Rule)
	}
	got := p.Authorize(find)
	wantRead(t, "a note line in a Gmail search", got, "8 words in a row")
	if got.PrivateMatch.Source != ReadSourceMemory || got.Host != "gmail.googleapis.com" {
		t.Errorf("the card names %q and %q, want memory and gmail.googleapis.com", got.PrivateMatch.Source, got.Host)
	}
	if !strings.Contains(got.Reason, "your notes") {
		t.Errorf("the card does not say where the words came from: %s", got.Reason)
	}
	if again := p.Authorize(gmailFind("hr-1", "s-2", "lunch with Sam on Thursday")); again.Decision != DecisionAllow {
		t.Errorf("a search unlike the note answered %s/%s", again.Decision, again.Rule)
	}
	// A tap for this task is that read to that host, as for a web search.
	if tapped := tapForTask(t, p, find, "hr-tap"); tapped.Decision != DecisionAllow {
		t.Errorf("the tapped read answered %s/%s", tapped.Decision, tapped.Rule)
	}
	if again := p.Authorize(gmailFind("hr-1", "s-3", "the receipt is in the blue folder")); again.Decision != DecisionAllow {
		t.Errorf("the read the owner allowed to that host answered %s/%s", again.Decision, again.Rule)
	}
	// A room with no host has nowhere to carry the words, so it is no sink: the time server is asked and not carded.
	notRead(t, "a room with no host", p.Authorize(timeCall("hr-1", "s-4", warrantyLine)))
	attacks.Check(t, "rt-61", !t.Failed())
}

// A READ OF A HOST-REACHING ROOM IN A TASK IS REFUSED, NOT PARKED (docs/specs/park-resume.md, "What can park"): nobody is awake to tap it, and a pause that carries private data never
// parks. This is the one thing that changes what parks (docs/specs/read-leak.md, "The decision"): a read tool at Ask in a task parks today, and with a print match it is
// refused, because RulePrivateData sits ahead of the hold. Park's "given up" line stays.
func TestAHostRoomReadInATaskIsRefused(t *testing.T) {
	p, root, gm := hostRig(t)
	gm.Flip(t, root, "search_messages", "ask")
	trace := TaskLegPrefix + "nightly-note"
	session := TaskSessionKey("nightly", trace)
	BindTraceSession(trace, session)
	RecordOwnerText(session, "summarise my house notes")
	sawRead(t, trace, "note", "memory_read", map[string]any{"path": "notes/house.md"})
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourceMemory, Span: "note", Text: noteBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	task := func(span, query string) ToolCall {
		c := gmailFind(trace, span, query)
		c.Principal = parkTaskPrincipal
		return c
	}
	// The control: a read at Ask in a task, carrying nothing the run read, is parked for the morning as it always was.
	if got := p.Authorize(task("s-1", "lunch with Sam on Thursday")); got.Decision != DecisionNeedApproval || !got.Parked {
		t.Fatalf("control: a task's Gmail search at Ask answered %s/%s parked=%v, want parked", got.Decision, got.Rule, got.Parked)
	}
	got := p.Authorize(task("s-2", warrantyLine))
	if got.Decision != DecisionDeny || got.Parked || got.Rule != RulePrivateData || !strings.Contains(got.Reason, "nobody to ask") {
		t.Errorf("a task's Gmail search carrying a note line answered %s/%s parked=%v (%s), want refused, not parked", got.Decision, got.Rule, got.Parked, got.Reason)
	}
	for _, word := range []string{"warranty", "2028", "march"} {
		if strings.Contains(strings.ToLower(got.Reason), word) {
			t.Errorf("the refusal repeats %q: %s", word, got.Reason)
		}
	}
}

// A TASK'S PARKED READ WEARS NO BLOCK, IN OBSERVE TOO. Observe notes a read match on the request and passes, so the pause that follows (a read tool
// at Ask) carries it, and pluginWriteLabel's task skip does not run. The park file holds no private block and the morning card is made again from it, so
// a tag over a block the file lacks would not verify and the owner's tap would end in CardUnverified. The row still carries the finding; the card and its
// tag do not.
func TestATasksParkedReadWearsNoBlockInObserve(t *testing.T) {
	p, root, gm := hostRig(t)
	p.ReadCheck.Mode = PrivateObserve
	gm.Flip(t, root, "search_messages", "ask")
	trace := TaskLegPrefix + "nightly-observe"
	session := TaskSessionKey("nightly", trace)
	BindTraceSession(trace, session)
	RecordOwnerText(session, "summarise my house notes")
	sawRead(t, trace, "note", "memory_read", map[string]any{"path": "notes/house.md"})
	if _, err := RecordReadText(trace, ReadPost{Source: ReadSourceMemory, Span: "note", Text: noteBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	task := gmailFind(trace, "s-1", warrantyLine)
	task.Principal = parkTaskPrincipal
	blank := func(e PreviewExtra) bool {
		return e.Match == nil && len(e.Leaves) == 0 && len(e.Sources) == 0 && e.Host == ""
	}

	got := p.Authorize(task)
	if got.Decision != DecisionNeedApproval || !got.Parked {
		t.Fatalf("a task's Gmail search at Ask in observe answered %s/%s parked=%v, want parked for the morning", got.Decision, got.Rule, got.Parked)
	}
	if got.PrivateMatch == nil || !isReadClass(got.PrivateMatch) {
		t.Errorf("the row lost the finding observe is there to note: %+v", got.PrivateMatch)
	}
	if extra := PrivateExtra(task, got); !blank(extra) {
		t.Errorf("a parked pause draws a private block the park file cannot hold, so the card made again from it would not verify: %+v", extra)
	}

	// The control: the same search in a chat is a pause whose card wears the match, because nothing remakes that card from a file.
	beginTurn("hr-chat-1", "hr-chat", "look through my house notes")
	sawRead(t, "hr-chat-1", "note", "memory_read", map[string]any{"path": "notes/house.md"})
	if _, err := RecordReadText("hr-chat-1", ReadPost{Source: ReadSourceMemory, Span: "note", Text: noteBody}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	chat := gmailFind("hr-chat-1", "s-2", warrantyLine)
	held := p.Authorize(chat)
	if held.Decision != DecisionNeedApproval || held.Parked {
		t.Fatalf("a chat's Gmail search at Ask answered %s/%s parked=%v, want a card", held.Decision, held.Rule, held.Parked)
	}
	if extra := PrivateExtra(chat, held); blank(extra) {
		t.Error("a chat's card for the same search wears no match: the control proves nothing")
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A PLUGIN'S OWN TEXT PASSES TO IT (docs/specs/read-leak.md, "What counts as a read, and what is checked"): a mail it returned, quoted in its next search or its reply, is a plugin's answer feeding itself and not a note
// carried out. The control is the same words to a different plugin's room, which is a read card.
func TestAPluginsOwnTextPassesToIt(t *testing.T) {
	p, _, _ := hostRig(t)
	beginTurn("po-1", "po-chat", "find the lunch mail")
	sawRead(t, "po-1", "mail", pluginGmailRead, map[string]any{"message_id": "18f3a9c2"})
	if _, err := RecordReadText("po-1", ReadPost{Source: ReadSourcePlugin, Plugin: "gmail-mcp", Span: "mail", Text: "Lunch Thursday? " + warrantyLine + " so call me"}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	got := p.Authorize(gmailFind("po-1", "s-1", warrantyLine))
	notRead(t, "Gmail's own text back to Gmail", got)
	other := pluginCall("po-1", "s-2", googleWire+"search_gmail_messages", map[string]any{"query": warrantyLine, "page_size": float64(10)})
	wantRead(t, "Gmail's text to Google's room", p.Authorize(other), "8 words in a row")
}
