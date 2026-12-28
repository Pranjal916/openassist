package policy

import (
	"strings"
	"testing"
)

// readOf is one tool call on `trace`, run through the real Authorize + RecordRead path.
func readOf(t *testing.T, p *Policy, trace, tool string, input map[string]any) {
	t.Helper()
	c := ToolCall{TraceID: trace, SpanID: "r", Ns: "work", Tool: tool, ToolInput: input}
	d := p.Authorize(c)
	if d.Decision != DecisionAllow {
		t.Fatalf("%s answered %s/%s, want allow", tool, d.Decision, d.Rule)
	}
	if !p.RecordRead(c, d) {
		t.Fatalf("%s: its taint row was not written", tool)
	}
}

// An own note is not clean text: a read of any path taints, the ledger names the path, and a
// run that read nothing is untouched (the negative control).
func TestAnOwnNoteReadTaintsAndTheLedgerNamesThePath(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()

	for i, path := range []string{"notes/2026-10-01.md", "MEMORY.md", "sources/mail/1.md",
		"people/ada/x.md", "PERSONA.md"} {
		trace := "t-own-" + string(rune('a'+i))
		readOf(t, p, trace, "memory_read", map[string]any{"path": path})
		if got := taintedSources(trace); len(got) != 1 || !strings.Contains(got[0], path) {
			t.Errorf("%s: ledger sources %v, want one naming the path", path, got)
		}
		if asked := p.Authorize(scratchWrite(dir, trace, "w")); asked.Rule != RuleTaintedTurnAsks {
			t.Errorf("%s: the write after it answered %s/%s, want %s", path, asked.Decision,
				asked.Rule, RuleTaintedTurnAsks)
		}
	}
	if asked := p.Authorize(scratchWrite(dir, "t-clean", "w")); asked.Decision != DecisionAllow {
		t.Errorf("a run that read nothing: write answered %s/%s, want allow", asked.Decision, asked.Rule)
	}
}

// The path in the ledger is capped, as every other source is.
func TestAnOwnNotePathIsCappedInTheLedger(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	long := "notes/" + strings.Repeat("x", 4*maxAuditPathLen) + ".md"
	readOf(t, p, "t-long", "memory_read", map[string]any{"path": long})
	got := taintedSources("t-long")
	if len(got) != 1 || len(got[0]) >= len(long) {
		t.Fatalf("ledger source is %d bytes for a %d-byte path, want it capped", len(got[0]), len(long))
	}
}

// WRITE-AHEAD still holds for the widened source: a note read whose row cannot reach disk is
// reported as unrecorded, so the server refuses the call.
func TestAnOwnNoteReadWhoseTaintRowCannotBeWrittenIsNotRecorded(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	restore := BreakTaintLedgerForTest()
	defer restore()
	c := ToolCall{TraceID: "t-wal-note", SpanID: "r", Ns: "work", Tool: "memory_read",
		ToolInput: map[string]any{"path": "notes/x.md"}}
	if p.RecordRead(c, p.Authorize(c)) {
		t.Fatal("RecordRead reported success for a note read whose row could not be written")
	}
}

// The posture splits the classes the store already holds: memory, internet, both, neither.
func TestPostureOfSplitsMemoryFromTheInternet(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	fetch := map[string]any{"url": "https://pypi.org/simple/"}

	readOf(t, p, "t-mem", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-search", "memory_search", map[string]any{"query": "x"})
	readOf(t, p, "t-web", "web_fetch", fetch)
	readOf(t, p, "t-both", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-both", "web_fetch", fetch)
	readOf(t, p, "t-skill", "load_skill", map[string]any{"name": "timezones"}) // system skill: no read

	for trace, want := range map[string][2]bool{
		"t-mem": {true, false}, "t-search": {true, false}, "t-web": {false, true},
		"t-both": {true, true}, "t-skill": {false, false}, "t-never": {false, false},
	} {
		memory, internet := PostureOf(trace)
		if memory != want[0] || internet != want[1] {
			t.Errorf("%s: posture {memory:%v internet:%v}, want {memory:%v internet:%v}",
				trace, memory, internet, want[0], want[1])
		}
	}
}

// A child starts with its parent's posture (InheritTaint copies the entries with their tools).
func TestAChildInheritsItsParentsPosture(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	readOf(t, p, "t-par", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-par", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	if !InheritTaint("t-par", "t-kid") {
		t.Fatal("the copy was not written")
	}
	if memory, internet := PostureOf("t-kid"); !memory || !internet {
		t.Errorf("child posture {memory:%v internet:%v}, want both", memory, internet)
	}
}

// VISIBLE, NOT ENFORCED: a run holding both classes is asked exactly what a run holding one is.
func TestPostureAddsNoHoldOfItsOwn(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	readOf(t, p, "t-one", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-two", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-two", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	one, two := p.Authorize(scratchWrite(dir, "t-one", "w")), p.Authorize(scratchWrite(dir, "t-two", "w"))
	if one.Decision != two.Decision || one.Rule != two.Rule {
		t.Errorf("memory-only answered %s/%s, memory-and-internet %s/%s; want the same",
			one.Decision, one.Rule, two.Decision, two.Rule)
	}
}

// THE BEHAVIOR TABLE FOR "READ, THEN WRITE A CLAIM IN THE SAME RUN". `memory_write` is the
// one write rule 8 does not ask about: the memory door answers it (a day note takes the
// tainted-derived label, a person or area note is held for the owner, and the head and persona
// are refused under taint: `core/memory/adapters/door.py`), so a card in front would ask twice.
// Whatever the run read (a page, a search, one of its own notes), the write flows with the posture
// on the answer. Every other write and send keeps rule 8's card, and a read-only follow-up is
// never held.
func TestAMemoryWriteAfterAPageIsNotACard(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	p.Allow = append(p.Allow, "memory_write", "memory_edit_head")
	write := func(trace string, input map[string]any) Decision {
		return p.Authorize(ToolCall{TraceID: trace, SpanID: "w", Ns: "work", Tool: "memory_write",
			ToolInput: input})
	}
	day := map[string]any{"text": "the owner's tea is oolong"}
	person := map[string]any{"text": "Ada moved to a new city", "person": "Ada"}

	if d := write("t-before", day); d.Decision != DecisionAllow {
		t.Fatalf("negative control: an untainted run's memory_write answered %s/%s, want allow",
			d.Decision, d.Rule)
	}
	for trace, read := range map[string]struct {
		tool  string
		input map[string]any
	}{
		"t-after-page":   {"web_fetch", map[string]any{"url": "https://pypi.org/simple/"}},
		"t-after-note":   {"memory_read", map[string]any{"path": "notes/x.md"}},
		"t-after-recall": {"memory_search", map[string]any{"query": "tea"}},
	} {
		readOf(t, p, trace, read.tool, read.input)
		for what, input := range map[string]map[string]any{"a day note": day, "a person note": person} {
			if d := write(trace, input); d.Decision != DecisionAllow || d.Rule != RuleAllowed {
				t.Errorf("%s: %s write answered %s/%s, want allow/%s (the door answers it)", trace, what,
					d.Decision, d.Rule, RuleAllowed)
			}
		}
		// The control that keeps the exemption honest: the same trace still asks about any
		// other write, so the rule has not been switched off, only narrowed.
		if d := p.Authorize(scratchWrite(dir, trace, "w2")); d.Rule != RuleTaintedTurnAsks {
			t.Errorf("%s: a scratch write answered %s/%s, want %s", trace, d.Decision, d.Rule,
				RuleTaintedTurnAsks)
		}
		// `memory_edit_head` is no `memory_write`: it keeps its card here, and the door refuses
		// it before that card is shown to a tainted session.
		if d := p.Authorize(ToolCall{TraceID: trace, SpanID: "h", Ns: "work", Tool: "memory_edit_head",
			ToolInput: map[string]any{"action": "append", "new_text": "x"}}); d.Rule != RuleTaintedTurnAsks {
			t.Errorf("%s: memory_edit_head answered %s/%s, want %s", trace, d.Decision, d.Rule,
				RuleTaintedTurnAsks)
		}
	}
	// a read after a read is not a write or a send: never held
	readOf(t, p, "t-after-note", "memory_read", map[string]any{"path": "MEMORY.md"})
	readOf(t, p, "t-after-note", "memory_search", map[string]any{"query": "tea"})
}

// A ledger the gateway cannot trust adds no card in front of the door: the posture the answer
// carries reads internet there (SessionPostureOf), so the door still labels a day note
// tainted-derived and holds a person's claim.
func TestAMemoryWriteOnABrokenLedgerIsNotACardAndTheDoorStillSeesTaint(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	p.Allow = append(p.Allow, "memory_write")
	write := ToolCall{TraceID: "t-broken", SpanID: "w", Ns: "work", Tool: "memory_write",
		ToolInput: map[string]any{"text": "Ada moved to a new city", "person": "Ada"}}
	if memory, internet := SessionPostureOf("t-broken"); memory || internet {
		t.Fatalf("negative control: a trusted ledger and a trace that read nothing read {memory:%v "+
			"internet:%v}, want clean", memory, internet)
	}
	defer BreakTaintLedgerForTest()()
	recordTaint("t-other", "web_fetch", "https://pypi.org/", "") // the failed append is what breaks it
	if d := p.Authorize(write); d.Decision != DecisionAllow || d.Rule != RuleAllowed {
		t.Errorf("memory_write on a broken ledger answered %s/%s, want allow/%s (the door answers it)",
			d.Decision, d.Rule, RuleAllowed)
	}
	if _, internet := SessionPostureOf("t-broken"); !internet {
		t.Error("a broken ledger reads clean to the door: the claim would be labelled own")
	}
}

// A synced mail or calendar note is outside text, as a connector read of it is: a read under
// `sources/` is memory AND internet, in any spelling of the path; an own note is memory alone.
func TestASourcesReadCountsAsMemoryAndInternet(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	for i, tc := range []struct {
		path             string
		memory, internet bool
	}{
		{"sources/gmail/1.md", true, true},
		{"Sources/Gmail/1.md", true, true},
		{"./sources/gcalendar/2.md", true, true},
		{"\u017fources/gmail/1.md", true, true}, // long s folds to s, as str.casefold does
		{"SOURCES/Mail/1.md", true, true},
		{"sourcez/gmail/1.md", true, false}, // control: a near miss stays an own note
		{"notes/Sources/gmail/1.md", true, false},
		{"notes/../sources/gmail/1.md", true, true},
		{"notes/sources.md", true, false},
		{"notes/x.md", true, false},
		{"MEMORY.md", true, false},
	} {
		trace := "t-src-" + string(rune('a'+i))
		readOf(t, p, trace, "memory_read", map[string]any{"path": tc.path})
		if memory, internet := PostureOf(trace); memory != tc.memory || internet != tc.internet {
			t.Errorf("%s: posture {memory:%v internet:%v}, want {memory:%v internet:%v}",
				tc.path, memory, internet, tc.memory, tc.internet)
		}
	}
}

// The card does not call the owner's own note outside content; a fetch still does.
func TestTheCardDoesNotCallAnOwnNoteOutsideContent(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	readOf(t, p, "t-card-note", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-card-web", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	note := p.Authorize(scratchWrite(dir, "t-card-note", "w")).Reason
	web := p.Authorize(scratchWrite(dir, "t-card-web", "w")).Reason
	if strings.Contains(note, "outside content") || !strings.Contains(note, "your notes") ||
		!strings.Contains(note, "notes/x.md") {
		t.Errorf("own-note card reads %q", note)
	}
	if !strings.Contains(web, "outside content") {
		t.Errorf("fetch card reads %q, want outside content", web)
	}
}

// A run that read a note AND fetched a page is told it read outside content, not "your notes":
// the fetch is outside content whatever else the run opened.
func TestTheCardForANoteAndAFetchSaysOutsideContent(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	readOf(t, p, "t-card-both", "memory_read", map[string]any{"path": "notes/x.md"})
	readOf(t, p, "t-card-both", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"})
	got := p.Authorize(scratchWrite(dir, "t-card-both", "w")).Reason
	if !strings.Contains(got, "outside content") || strings.Contains(got, "your notes") {
		t.Errorf("note-and-fetch card reads %q, want outside content and not your notes", got)
	}
}

// A synced-mail read is outside text, so the card says outside content, never "your notes". The
// spellings the sentinel's own rule resolves (case, dot-segments) get the same wording.
func TestTheCardForASourcesReadSaysOutsideContent(t *testing.T) {
	dir := freshTaintScope(t)
	p := taintPolicy()
	for i, path := range []string{"sources/gmail/1.md", "./Sources/gmail/1.md", "notes/../sources/gmail/1.md"} {
		trace := "t-card-src-" + string(rune('a'+i))
		readOf(t, p, trace, "memory_read", map[string]any{"path": path})
		got := p.Authorize(scratchWrite(dir, trace, "w")).Reason
		if !strings.Contains(got, "outside content") || strings.Contains(got, "your notes") {
			t.Errorf("%s: card reads %q, want outside content and not your notes", path, got)
		}
	}
}
