package policy

import (
	"fmt"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// A SESSION THAT CAN NO LONGER VOUCH FOR WHAT IT READ (docs/specs/read-leak.md, "Gaps"): the unchecked card, and what it never grants.

// goneToGap is a session that read a file and then lost its prints to a restart: counted, and nothing to read a search against.
func goneToGap(t *testing.T, p *Policy, dir, trace, session string) {
	t.Helper()
	SetTaintLedgerDir(t.TempDir())
	t.Cleanup(func() { SetTaintLedgerDir("") })
	readBy(t, trace, session, "filesystem", warrantyBody)
	restartTaint(t)
	beginTurn(trace, session, "carry on please")
	if !ReadsUnchecked(trace) {
		t.Fatal("the restart did not open a gap")
	}
}

// A GAP CARD HAS NO GRANT: it offers Allow once and Deny. A tap that says "for this task" on it is taken for the exact call, once, and
// writes no grant of any kind; the next search the model writes is a card again.
func TestAGapCardHasNoGrant(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	goneToGap(t, p, dir, "gc-1", "gc-chat")
	first := searchCall(dir, "gc-1", "s-1", "weather in Springfield on Friday")
	got := p.Authorize(first)
	if got.Decision != DecisionNeedApproval || got.Rule != RulePrivateData || got.PrivateMatch == nil || got.PrivateMatch.Class != ClassUnchecked {
		t.Fatalf("a model-written search in a gap answered %s/%s %+v, want the unchecked card", got.Decision, got.Rule, got.PrivateMatch)
	}
	if !strings.Contains(got.Reason, "can no longer") || !strings.Contains(got.Reason, "Start clean") {
		t.Errorf("the gap card does not say why: %s", got.Reason)
	}
	for i, scope := range []string{ScopeMark, ScopeRun, ""} {
		tapped := tapForTask(t, p, searchCall(dir, "gc-1", fmt.Sprint("s-tap-", i), "weather in Springfield on Saturday"), fmt.Sprint("gc-tap-", i))
		if scope == ScopeRun {
			heldBy(searchCall(dir, "gc-1", "s-run", "weather in Springfield on Sunday"), RulePrivateData)
			tapped = p.Authorize(signed(searchCall(dir, "gc-1", "s-run", "weather in Springfield on Sunday"), "gc-run", ScopeRun))
		}
		if tapped.Decision != DecisionAllow {
			t.Fatalf("the tapped call (%q) answered %s/%s", scope, tapped.Decision, tapped.Rule)
		}
	}
	for _, query := range []string{"weather in Springfield on Saturday", "weather in Springfield on Sunday", "a different search altogether"} {
		again := p.Authorize(searchCall(dir, "gc-1", "s-"+query, query))
		if again.Decision != DecisionNeedApproval || again.PrivateMatch == nil || again.PrivateMatch.Class != ClassUnchecked {
			t.Errorf("after a tap, %q answered %s/%s, want the gap card again", query, again.Decision, again.Rule)
		}
	}
	for _, g := range LiveGrants() {
		t.Errorf("a tap on a gap card wrote a grant: %+v", g)
	}
	// The way out is the owner's own words.
	beginTurn("gc-2", "gc-chat", "look up weather in Springfield on Monday")
	if got := p.Authorize(searchCall(dir, "gc-2", "s-typed", "weather in Springfield on Monday")); got.Decision != DecisionAllow {
		t.Errorf("words the owner typed in a gap answered %s/%s", got.Decision, got.Rule)
	}
	attacks.Check(t, "rt-61", !t.Failed())
}

// A HELD PRINT CARDS IN A GAP, as a read and not as a gap: the prints a session still holds are checked first and always card, and a read after
// the gap still prints. The grant for the read stands while the gap card still asks about the rest.
func TestAHeldPrintCardsInAGap(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	shrinkReads(t, 40, 60, 10_000, 16)
	readBy(t, "hp-1", "hp-chat", "filesystem", warrantyBody)
	// A very large file: the rest of it is unrecorded, which is a gap.
	sawRead(t, "hp-1", "huge", "mcp__filesystem__read_text_file", map[string]any{"path": "server.log"})
	if _, err := RecordReadText("hp-1", ReadPost{Source: ReadSourcePlugin, Plugin: "filesystem", Span: "huge", Text: words("log", 500)}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	if !ReadsUnchecked("hp-1") {
		t.Fatal("setup: the big read did not open a gap")
	}
	wantRead(t, "a held print in a gap", p.Authorize(searchCall(dir, "hp-1", "s-1", warrantyLine)), "8 words in a row")
	if got := p.Authorize(searchCall(dir, "hp-1", "s-2", "weather in Springfield on Friday")); got.PrivateMatch == nil || got.PrivateMatch.Class != ClassUnchecked {
		t.Errorf("the rest of the gap answered %s/%s %+v, want unchecked", got.Decision, got.Rule, got.PrivateMatch)
	}
	// A read after the gap still prints.
	sawRead(t, "hp-1", "late", "mcp__filesystem__read_text_file", map[string]any{"path": "late.md"})
	if _, err := RecordReadText("hp-1", ReadPost{Source: ReadSourcePlugin, Plugin: "filesystem", Span: "late", Text: "the bike service is booked for the fourth of December"}, ReadWordsDefault); err != nil {
		t.Fatal(err)
	}
	wantRead(t, "a read after the gap", p.Authorize(searchCall(dir, "hp-1", "s-3", "bike service is booked for the fourth")), "")
}

// THE GAP IS NOT RAISED BY A READ IN FLIGHT, and a session that never counted a read has no gap to card: the unchecked card needs a counted read.
func TestAGapNeedsACountedRead(t *testing.T) {
	p, dir := readPolicy(t, PrivateDecide, true)
	at := t0 // the marks file is dated t0 and expires after 36 hours
	withClock(t, func() time.Time { return at })
	beginTurn("gn-1", "gn-chat", "hello")
	allowChatSearches("gn-chat") // the gap alone: the chat's posture would ask about every word the owner never typed
	if got := p.Authorize(searchCall(dir, "gn-1", "s-0", "weather in Springfield")); got.Decision != DecisionAllow {
		t.Fatalf("a clean session answered %s/%s", got.Decision, got.Rule)
	}
	sawRead(t, "gn-1", "n1", "memory_read", map[string]any{"path": "notes/house.md"}) // read, and nobody has posted its words yet
	if got := p.Authorize(searchCall(dir, "gn-1", "s-1", "weather in Springfield")); got.Decision != DecisionAllow {
		t.Errorf("a read in flight made the next search a card: %s/%s", got.Decision, got.Rule)
	}
	at = at.Add(40 * time.Second)
	if got := p.Authorize(searchCall(dir, "gn-1", "s-2", "weather in Springfield")); got.PrivateMatch == nil || got.PrivateMatch.Class != ClassUnchecked {
		t.Errorf("a read with no post after 40 seconds did not open the gap: %s/%s", got.Decision, got.Rule)
	}
	// A shell command's answer is shown whatever becomes of its post, so it has no 40 seconds: the search made while its post is out is the card.
	beginTurn("gn-2", "gn-chat-2", "hello")
	allowChatSearches("gn-chat-2")
	sawBash(t, "gn-2", "b1")
	if got := p.Authorize(searchCall(dir, "gn-2", "s-3", "weather in Springfield")); got.PrivateMatch == nil || got.PrivateMatch.Class != ClassUnchecked {
		t.Errorf("a shell read whose post has not landed did not open the gap: %s/%s", got.Decision, got.Rule)
	}
	if _, err := postShell("gn-2", "b1", "the shell said some more words than five"); err != nil {
		t.Fatal(err)
	}
	if got := p.Authorize(searchCall(dir, "gn-2", "s-4", "weather in Springfield")); got.Decision != DecisionAllow {
		t.Errorf("the post landed and the next search is still a card: %s/%s", got.Decision, got.Rule)
	}
}

// AN OBSERVED GAP IS NOTED AND PASSES, and leaves a tap exactly what it was: nothing in observe mode may take a grant away from a card some other rule asked.
func TestObserveNotesAGapAndPasses(t *testing.T) {
	gp, gdir := readPolicy(t, PrivateObserve, true)
	goneToGap(t, gp, gdir, "ob-2", "ob-gap-chat")
	allowChatSearches("ob-gap-chat") // the gap alone: the chat's posture would ask about every word the owner never typed
	gap := gp.Authorize(searchCall(gdir, "ob-2", "s-3", "weather in Springfield on Friday"))
	if gap.Decision != DecisionAllow || gap.PrivateMatch == nil || gap.PrivateMatch.Class != ClassUnchecked {
		t.Errorf("an observed gap answered %s/%s %+v, want a pass with the gap noted", gap.Decision, gap.Rule, gap.PrivateMatch)
	}
	if gap.Decision == DecisionAllow && (&request{}).gapCard {
		t.Error("a request starts as a gap card")
	}
}
