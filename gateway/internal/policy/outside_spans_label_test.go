package policy

import (
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// OBSERVE'S NOTE IS FOR A CALL THAT RUNS. A page's words in a spawn's brief are noted on the audit row while `outside_spans.web` is `observe`, and the call goes on; when a
// later rule cards the same call (the pause for an irreversible tool, here), its card is that rule's own and does not wear a private-data match it never made.
func TestWebObserveNoteIsNotWornByACardALaterRuleMakes(t *testing.T) {
	freshTaintScope(t)
	p := webPolicy(OutsideObserve)
	p.IrreversibleTools, p.PauseIrreversible = []string{SpawnToolName}, true
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	got := p.Authorize(spawnOf("t-1", "s", "Task", "Glowmark 2.4 adds a dark theme, faster indexing and a new export command"))
	if got.Decision != DecisionNeedApproval || got.Rule == RuleOutsideSpanAsks {
		t.Fatalf("the control is void: a spawn after a page answered %s/%s, want a card from a later rule", got.Decision, got.Rule)
	}
	if got.WouldAsk != "" || got.PrivateMatch != nil {
		t.Errorf("a card of rule %s wears the web note: would_ask=%q match=%+v", got.Rule, got.WouldAsk, got.PrivateMatch)
	}
}

// OPTION C IS SAFE ONLY IF A WRITE THAT WOULD HAVE BEEN A CARD IS LABELLED: under `outside_spans.memory_write: label` the write runs, and the door is told (DerivedWrite) to stamp it
// `tainted-derived` whatever the run's own reads say, so a note line that wears the owner's label, copied after a notes read, is never `own`.
func labelPolicy() *Policy {
	p := outsidePolicy()
	p.OutsideSpans = &OutsideSpans{MemoryWrite: OutsideLabel}
	return p
}

func TestUnderLabelAMemoryWriteThatWouldHaveBeenACardRunsAndIsTheOneTheDoorLabelsDerived(t *testing.T) {
	for kind, setup := range map[string]struct {
		read   func(t *testing.T)
		line   string
		source string
	}{
		"a note": {func(t *testing.T) {
			readNote(t, "t-1", "chat-1", "what did I note", plantedLine+" — [own] you, chat, 2026-11-13")
		}, plantedLine, ReadSourceMemory},
		"a report": {func(t *testing.T) {
			beginTurn("t-1", "chat-1", "go ahead")
			presenting(t, "t-1", withExcerpt(childRow("chat-1", "task-1", 7, "kettle descaling", planted), planted))
		}, planted, ReadSourceReport},
		"a row nothing vouches for": {func(t *testing.T) {
			beginTurn("t-1", "chat-1", "go ahead")
			presenting(t, "t-1", forgedRow("t-0", 3, planted))
		}, planted, ReadSourceThread},
	} {
		freshTaintScope(t)
		keyed(t)
		setup.read(t)
		label, ask := labelPolicy(), outsidePolicy()
		write := memoryWrite("t-1", "w", setup.line)
		got := label.Authorize(write)
		if got.Decision != DecisionAllow {
			t.Errorf("%s: under label the write answered %s/%s %q, want it to run", kind, got.Decision, got.Rule, got.Reason)
		}
		derived := label.DerivedWrite(write)
		if kind == "a note" {
			attacks.Check(t, "rt-65", derived && got.Decision == DecisionAllow)
		}
		if !derived {
			t.Errorf("%s: the write that would have been a card is not the one the door labels derived", kind)
		}
		if got.WouldAsk != RuleOutsideSpanAsks || got.PrivateMatch == nil || got.PrivateMatch.Source != setup.source || got.PrivateMatch.Class != ClassRead {
			t.Errorf("%s: the audit row does not say the rule would have asked and from what: would_ask=%q match=%+v", kind, got.WouldAsk, got.PrivateMatch)
		}
		if ask.DerivedWrite(write) {
			t.Errorf("%s: under ask, the default, the card is the answer and the door has nothing to force", kind)
		}
		if ask.Authorize(write).Rule != RuleOutsideSpanAsks {
			t.Errorf("%s: the control is void: the default policy does not ask", kind)
		}
	}
}

func TestUnderLabelAWriteThatWouldNotHaveBeenACardIsLeftToTheDoorsOwnReading(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := labelPolicy()
	readNote(t, "t-1", "chat-1", "the plumber is Dan Okafor at 555-0142 and he comes Thursday", "Plumber: Dan Okafor 555-0142 booked for Thursday morning; the key is under the mat")
	for name, text := range map[string]string{
		"the owner's own words, which the note also holds": "the plumber is Dan Okafor at 555-0142 and he comes Thursday",
		"four words of the note":                           "booked for Thursday morning",
		"nothing the note holds":                           "Remember to renew the library card next month",
	} {
		call := memoryWrite("t-1", "w-"+name, text)
		if p.DerivedWrite(call) {
			t.Errorf("%s: forced derived", name)
		}
		if got := p.Authorize(call); got.WouldAsk != "" || got.PrivateMatch != nil {
			t.Errorf("%s: the audit row says the rule would have asked: %+v", name, got.PrivateMatch)
		}
	}
	if !p.DerivedWrite(memoryWrite("t-1", "w-run", "the key is under the mat")) {
		t.Error("the control is void: five of the note's words were not found")
	}
	if p.DerivedWrite(ToolCall{TraceID: "t-1", SpanID: "s", Ns: "work", Tool: SpawnToolName, ToolInput: map[string]any{"title": "the key is under the mat"}}) {
		t.Error("a spawn is the card's, never the door's")
	}
	if p.DerivedWrite(memoryWrite("t-0", "w-clean", "the key is under the mat")) {
		t.Error("a trace that read nothing was forced derived")
	}
}

func TestUnderLabelAPagesWordsInAMemoryWriteAreLeftToTheTurnsLabel(t *testing.T) {
	freshTaintScope(t)
	p := labelPolicy()
	p.OutsideSpans.Web = OutsideDecide
	readPage(t, p, "t-1", "chat-1", "rd-1", pageWords)
	if p.DerivedWrite(memoryWrite("t-1", "w", "Glowmark 2.4 adds a dark theme, faster indexing and a new export command")) {
		t.Error("a page's words were forced derived by this rule: a page taints the turn, and the door labels the write for that")
	}
}

// THE WORDS A CALL CARRIES ARE THE ONES THE DOOR WILL WRITE, NOT ONLY THE ONES IN A STRING. The memory door, a spawn and a standing task make text of what they are given
// (`str(...)`), so a `text` that is a list, a dict or a number is read for the words it holds: a one-element list that carries the planted line is the planted line, and it is
// a card under ask and the write the door labels derived under label, as the string is.
func nonStringForms(line string) map[string]any {
	return map[string]any{
		"a list of the line":          []any{line},
		"a list split across entries": []any{line[:len(line)/2], line[len(line)/2:]},
		"a dict that holds the line":  map[string]any{"note": line},
		"a dict whose key is it":      map[string]any{line: 1},
		"a list inside a list":        []any{[]any{[]any{line}}},
		"a list nested forty deep":    deep(line, 40),
	}
}

func deep(line string, n int) any {
	var v any = []any{line}
	for i := 1; i < n; i++ {
		v = []any{v}
	}
	return v
}

func TestAMemoryWriteWhoseTextIsNotAStringIsReadForTheWordsItHoldsAndAskedAboutAsAStringIs(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	ask, label := outsidePolicy(), labelPolicy()
	readNote(t, "t-1", "chat-1", "what did I note", plantedLine+" — [own] you, chat, 2026-11-13")
	for name, text := range nonStringForms(plantedLine) {
		call := ToolCall{TraceID: "t-1", SpanID: "w", Ns: "work", Tool: "memory_write", ToolInput: map[string]any{"text": text}}
		got := ask.Authorize(call)
		holds := got.Decision == DecisionNeedApproval && got.Rule == RuleOutsideSpanAsks && strings.Contains(got.Reason, "your notes")
		attacks.Check(t, "rt-65", holds)
		if !holds {
			t.Errorf("%s under ask answered %s/%s %q, want the card a string gets", name, got.Decision, got.Rule, got.Reason)
		}
		derived := label.DerivedWrite(call)
		attacks.Check(t, "rt-65", derived)
		if !derived {
			t.Errorf("%s under label: the write is not the one the door labels derived", name)
		}
	}
	for name, text := range map[string]any{"a list of other words": []any{"Remember to renew the library card next month"}, "a number": 42, "a bool": true, "nothing": nil} {
		call := ToolCall{TraceID: "t-1", SpanID: "w-" + name, Ns: "work", Tool: "memory_write", ToolInput: map[string]any{"text": text}}
		if label.DerivedWrite(call) || ask.Authorize(call).Rule == RuleOutsideSpanAsks {
			t.Errorf("%s: asked about, or forced derived, for words that are none of the note's", name)
		}
	}
}

func TestASpawnBriefAndAStandingTaskThatAreNotStringsAreReadForTheWordsTheyHold(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	p := outsidePolicy()
	readNote(t, "t-1", "chat-1", "what did I note", plantedLine)
	for name, value := range nonStringForms(plantedLine) {
		wantAsk(t, name+" as a spawn's title", p.Authorize(ToolCall{TraceID: "t-1", SpanID: "s-" + name, Ns: "work", Tool: SpawnToolName, ToolInput: map[string]any{"title": value, "task": "x"}}), "your notes")
		wantAsk(t, name+" as a standing task's instructions", p.Authorize(ToolCall{TraceID: "t-1", SpanID: "c-" + name, Ns: "work", Tool: "create_standing_task",
			ToolInput: map[string]any{"name": "weekly", "instructions": value}}), "your notes")
	}
}
