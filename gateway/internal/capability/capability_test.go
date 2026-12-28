package capability

import (
	"errors"
	"fmt"
	"openassist/gateway/internal/attacks"
	"sync"
	"testing"
	"time"
)

func store(t *testing.T) (*Store, func(time.Duration)) {
	t.Helper()
	now := time.Unix(1_700_000_000, 0)
	s := NewStore()
	s.clock = func() time.Time { return now }
	return s, func(d time.Duration) { now = now.Add(d) }
}

// A FRESH CAPABILITY OPENS ITS OWN TRACE AND NO OTHER.
func TestABeginCapabilityChecksLiveForItsOwnTrace(t *testing.T) {
	s, _ := store(t)
	tok, expiresMs, err := s.Begin("trace-1", "", "", 0, time.Minute)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	if tok == "" {
		t.Fatal("Begin minted an empty token")
	}
	if expiresMs == 0 {
		t.Error("Begin reported no expiry")
	}
	trace, parent, _, _, _, ok := s.Check(tok, 0)
	if !ok || trace != "trace-1" || parent != "" {
		t.Errorf("Check(%q) = %q, %q, %v; want trace-1, \"\", true", tok, trace, parent, ok)
	}
	if _, _, _, _, _, ok := s.Check("not-a-real-token", 0); ok {
		t.Error("an unminted token checked live")
	}
}

// CHECK REPORTS THE PARENT A CAPABILITY WAS MINTED UNDER — what the gateway binds a
// presented call's own `parent_trace_id` to, never the caller's own say-so.
func TestCheckReportsTheMintedParent(t *testing.T) {
	s, _ := store(t)
	tok, _, _ := s.Begin("child", "parent", "", 0, time.Minute)
	trace, parent, _, _, _, ok := s.Check(tok, 0)
	if !ok || trace != "child" || parent != "parent" {
		t.Errorf("Check(%q) = %q, %q, %v; want child, parent, true", tok, trace, parent, ok)
	}
}

// MINTING AGAIN FOR A TRACE ENDS THE EARLIER CAPABILITY — the resume path, where a second
// turn never existed for the trace to have two live bearers at once.
func TestBeginAgainForALiveTraceEndsTheEarlierCapability(t *testing.T) {
	s, _ := store(t)
	first, _, err := s.Begin("trace-1", "", "", 0, time.Minute)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	second, _, err := s.Begin("trace-1", "", "", 0, time.Minute)
	if err != nil {
		t.Fatalf("Begin again: %v", err)
	}
	if _, _, _, _, _, ok := s.Check(first, 0); ok {
		t.Error("the first capability is still live after a second mint for the same trace")
	}
	if _, _, _, _, _, ok := s.Check(second, 0); !ok {
		t.Error("the second capability is not live")
	}
}

// A CAPABILITY EXPIRES ON ITS OWN TTL, even with no /turns/end at all — a turn that never
// settled does not hold its bearer open for ever.
func TestACapabilityExpiresOnItsOwnTTLWithNoEndAtAll(t *testing.T) {
	s, advance := store(t)
	tok, _, _ := s.Begin("trace-1", "", "", 0, time.Minute)
	advance(time.Minute - time.Second)
	if _, _, _, _, _, ok := s.Check(tok, 0); !ok {
		t.Fatal("expired before its TTL")
	}
	advance(2 * time.Second)
	if _, _, _, _, _, ok := s.Check(tok, 0); ok {
		t.Error("a capability past its TTL still checks live")
	}
}

// /turns/end STARTS A GRACE WINDOW RATHER THAN REFUSING AT ONCE — a call already in
// flight when the turn settles must still be able to land.
func TestEndKeepsTheCapabilityLiveThroughItsGraceAndRefusesPastIt(t *testing.T) {
	s, advance := store(t)
	tok, _, _ := s.Begin("trace-1", "", "", 0, time.Hour)
	grace := 2 * time.Second

	if !s.End("trace-1") {
		t.Fatal("End reported nothing touched")
	}
	if _, _, _, _, _, ok := s.Check(tok, grace); !ok {
		t.Error("refused inside its own grace window")
	}
	advance(grace + time.Second)
	if _, _, _, _, _, ok := s.Check(tok, grace); ok {
		t.Error("still live past its grace window")
	}
}

// ENDING A TRACE DOES NOT CASCADE TO ITS CHILDREN — a background task outlives the leg
// that spawned it on purpose, and its own capability ends only when its own run settles
// (core.subagents wires that, not the gateway).
func TestEndingATraceDoesNotEndItsChildren(t *testing.T) {
	s, _ := store(t)
	parentTok, _, _ := s.Begin("parent", "", "", 0, time.Hour)
	childTok, _, _ := s.Begin("child", "parent", "", 0, time.Hour)
	grandchildTok, _, _ := s.Begin("grandchild", "child", "", 0, time.Hour)

	if !s.End("parent") {
		t.Fatal("End reported nothing touched for a live trace")
	}
	if _, _, _, ok := s.CheckLive(parentTok); ok {
		t.Error("the parent's own capability is still CheckLive right after End")
	}
	for _, tok := range []string{childTok, grandchildTok} {
		if _, _, _, ok := s.CheckLive(tok); !ok {
			t.Errorf("token %q was ended by its parent's own /turns/end", tok)
		}
	}
}

// ENDING TWICE IS A NO-OP THE SECOND TIME.
func TestEndingAnAlreadyEndedTraceReportsNothing(t *testing.T) {
	s, _ := store(t)
	s.Begin("trace-1", "", "", 0, time.Hour)
	if !s.End("trace-1") {
		t.Fatal("the first End reported nothing touched")
	}
	if s.End("trace-1") {
		t.Error("the second End reported something touched")
	}
}

// A TRACE NOBODY MINTED FOR ENDS NOTHING, rather than panicking or inventing an entry.
func TestEndingAnUnknownTraceReportsNothing(t *testing.T) {
	s, _ := store(t)
	if s.End("never-minted") {
		t.Error("End(never-minted) reported something touched")
	}
}

// CHECKLIVE REFUSES AN ENDED CAPABILITY EVEN INSIDE ITS GRACE — minting a child is new
// work, not a call already in flight, so /turns/child must not accept it.
func TestCheckLiveRefusesAnEndedCapabilityEvenInsideItsGrace(t *testing.T) {
	s, _ := store(t)
	tok, _, _ := s.Begin("trace-1", "", "", 0, time.Hour)
	if _, _, _, ok := s.CheckLive(tok); !ok {
		t.Fatal("a fresh capability is not CheckLive")
	}
	s.End("trace-1")
	if _, _, _, ok := s.CheckLive(tok); ok {
		t.Error("an ended capability is still CheckLive inside its grace")
	}
	// Check (the grace-aware one) still answers OK for the same token.
	if _, _, _, _, _, ok := s.Check(tok, time.Minute); !ok {
		t.Error("Check refused inside its own grace window")
	}
}

// A TRACE STAYS KNOWN FOR A WHILE AFTER ITS CAPABILITY IS GONE — Known is what /turns/child
// asks before minting, specifically so a trace cannot be reclaimed the moment its real
// capability expires or is swept.
func TestKnownOutlivesTheCapabilityItself(t *testing.T) {
	s, advance := store(t)
	if s.Known("trace-1") {
		t.Fatal("an unminted trace is already known")
	}
	s.Begin("trace-1", "", "", 0, time.Minute)
	if !s.Known("trace-1") {
		t.Error("a freshly minted trace is not known")
	}
	advance(2 * time.Minute) // past the short capability TTL
	if !s.Known("trace-1") {
		t.Error("the trace stopped being known once its short-lived capability expired")
	}
	advance(DefaultTTL)
	if s.Known("trace-1") {
		t.Error("a trace is known forever")
	}
}

// BEGIN SWEEPS EXPIRED ENTRIES, bounding the store's size to roughly what was minted in
// the last TTL rather than growing for the gateway's whole lifetime.
func TestBeginSweepsExpiredEntries(t *testing.T) {
	s, advance := store(t)
	s.Begin("old", "", "", 0, time.Minute)
	advance(2 * time.Minute)
	s.Begin("new", "", "", 0, time.Minute)
	if s.Live() != 1 {
		t.Errorf("Live() = %d after a sweep, want 1 (only the fresh entry)", s.Live())
	}
}

// BEGINFRESH RECORDS THE SPAWNING SPAN AND DERIVES DEPTH FROM THE PARENT — a root's depth
// (0) plus 1, read back off the parent's own trace under BeginFresh's own lock.
func TestBeginFreshRecordsTheSpanAndDerivesDepthFromItsParent(t *testing.T) {
	s, _ := store(t)
	s.Begin("parent", "", "", 0, time.Hour)

	tok, _, fresh, err := s.BeginFresh("child", "parent", "span-1", noCeiling, time.Hour)
	if err != nil {
		t.Fatalf("BeginFresh: %v", err)
	}
	if !fresh {
		t.Fatal("BeginFresh reported a fresh trace as not fresh")
	}
	trace, parent, parentSpan, depth, _, ok := s.Check(tok, 0)
	if !ok || trace != "child" || parent != "parent" || parentSpan != "span-1" || depth != 1 {
		t.Errorf("Check(%q) = %q, %q, %q, %d, true; want child, parent, span-1, 1, true",
			tok, trace, parent, parentSpan, depth)
	}
}

// DEPTH KEEPS GOING DOWN: a grandchild's depth is its own parent's (the child's) depth
// plus 1, not a bare 1 for every subagent regardless of how deep it sits.
func TestBeginFreshsDepthCompoundsAcrossGenerations(t *testing.T) {
	s, _ := store(t)
	s.Begin("root", "", "", 0, time.Hour)
	s.BeginFresh("child", "root", "span-root", noCeiling, time.Hour)
	grandchildTok, _, fresh, err := s.BeginFresh("grandchild", "child", "span-child", noCeiling, time.Hour)
	if err != nil {
		t.Fatalf("BeginFresh: %v", err)
	}
	if !fresh {
		t.Fatal("BeginFresh reported a fresh trace as not fresh")
	}
	_, _, _, depth, _, ok := s.Check(grandchildTok, 0)
	if !ok || depth != 2 {
		t.Errorf("the grandchild's own depth = %d, ok=%v; want 2, true", depth, ok)
	}
}

// THE DEPTH CEILING REFUSES UNDER THE SAME LOCK AS THE MINT, not just at /turns/child's own
// early check off CheckLive's depth (`handleTurnsChild`'s real gate) — BeginFresh enforces
// it for itself, for any caller, against the PARENT's own recorded depth.
func TestBeginFreshRefusesWhenTheParentIsAtTheDepthCeiling(t *testing.T) {
	s, _ := store(t)
	s.Begin("root", "", "", 0, time.Hour)
	s.BeginFresh("child", "root", "span-root", 1, time.Hour) // child's own depth: 1

	tok, expiresMs, fresh, err := s.BeginFresh("grandchild", "child", "span-child", 1, time.Hour)
	if !errors.Is(err, ErrDepthCeiling) {
		t.Fatalf("BeginFresh past the ceiling: err=%v, want ErrDepthCeiling", err)
	}
	if fresh || tok != "" || expiresMs != 0 {
		t.Errorf("BeginFresh(grandchild) = %q, %d, fresh=%v; want \"\", 0, false", tok, expiresMs, fresh)
	}
	// MINTED NOTHING: a later call for the same trace still sees it as fresh.
	if s.Known("grandchild") {
		t.Error("a refused BeginFresh left \"grandchild\" known")
	}
}

// BEGINFRESH REFUSES AN ALREADY-KNOWN TRACE, minting nothing — the same hole
// `Known`/`Begin` being two separate calls left open, now closed by folding the check and
// the mint into this one locked method.
func TestBeginFreshRefusesAnAlreadyKnownTrace(t *testing.T) {
	s, _ := store(t)
	s.Begin("victim", "", "", 0, time.Hour)

	tok, expiresMs, fresh, err := s.BeginFresh("victim", "attacker", "span-x", noCeiling, time.Hour)
	if err != nil {
		t.Fatalf("BeginFresh: %v", err)
	}
	if fresh || tok != "" || expiresMs != 0 {
		t.Errorf("BeginFresh(victim) = %q, %d, fresh=%v; want \"\", 0, false", tok, expiresMs, fresh)
	}
}

// A RESUME RECALLS THE LINEAGE ITS FIRST MINT CARRIED: a subagent's own re-mint (plain
// Begin, the trusted resume path) keeps the parent span and depth BeginFresh gave it,
// rather than starting the trace over as an unparented root — which would refuse every
// one of its own calls afterward as trace-not-yours against the SPAN it was really
// spawned under.
func TestBeginRecallsTheLineageBeginFreshRecorded(t *testing.T) {
	s, _ := store(t)
	s.Begin("parent", "", "", 0, time.Hour)
	s.BeginFresh("child", "parent", "span-1", noCeiling, time.Hour)

	resumed, _, err := s.Begin("child", "parent", "", 0, time.Hour)
	if err != nil {
		t.Fatalf("Begin (resume): %v", err)
	}
	_, _, parentSpan, depth, _, ok := s.Check(resumed, 0)
	if !ok || parentSpan != "span-1" || depth != 1 {
		t.Errorf("the resumed capability's lineage = span %q depth %d; want span-1, 1",
			parentSpan, depth)
	}
}

// BEGIN STORES THE LINEAGE IT IS GIVEN, even on a store that has never heard of the trace
// at all — a gateway restart, where `known` carries nothing for any trace still being
// resumed. The trusted caller's own say (read off its run row) is what a re-mint across a
// restart, or past `known`'s own DefaultTTL window, has to work from; recalling from
// `known` is the fallback for a caller that sends neither, not the only source.
func TestBeginOnAFreshStoreStoresTheLineageItIsGiven(t *testing.T) {
	s, _ := store(t) // a FRESH store: no prior Begin/BeginFresh for "child" at all
	tok, _, err := s.Begin("child", "parent", "span-1", 1, time.Hour)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	trace, parent, parentSpan, depth, _, ok := s.Check(tok, 0)
	if !ok || trace != "child" || parent != "parent" || parentSpan != "span-1" || depth != 1 {
		t.Errorf("Check(%q) = %q, %q, %q, %d, true; want child, parent, span-1, 1, true",
			tok, trace, parent, parentSpan, depth)
	}
}

// A TRACE MINTED FOR THE FIRST TIME BY Begin (never BeginFresh) IS A ROOT: depth 0, no
// parent span — the ordinary case, a fresh conversation.
func TestBeginOnATrulyFreshTraceIsARootWithNoSpan(t *testing.T) {
	s, _ := store(t)
	tok, _, err := s.Begin("root", "", "", 0, time.Hour)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	_, _, parentSpan, depth, _, ok := s.Check(tok, 0)
	if !ok || parentSpan != "" || depth != 0 {
		t.Errorf("a fresh root's lineage = span %q depth %d; want \"\", 0", parentSpan, depth)
	}
}

// THE LOCK IS HELD CONTINUOUSLY FROM THE CHECK TO THE MINT, proven directly rather than
// raced for. `afterFreshnessCheck` is a test-only seam BeginFresh calls once, still inside
// its own `s.mu.Lock()`, right after `knownLocked` passes; this swaps it for a function
// that tries the store's OWN mutex from a second goroutine and reports whether that
// succeeded. It must not: a two-lock regression (`Known`, released, THEN a separate
// `s.mu.Lock()` for the mint) would have already given the lock up by the time its own
// version of this moment arrived, and the probe would catch the gap. No sleeps, no
// goroutine count to tune — the answer is the same every run, because `sync.Mutex` makes
// it one.
func TestBeginFreshHoldsItsLockContinuouslyAcrossTheCheckAndTheMint(t *testing.T) {
	s, _ := store(t)
	s.Begin("parent", "", "", 0, time.Hour)

	tookTheLock := false
	s.afterFreshnessCheck = func() {
		done := make(chan bool, 1)
		go func() { done <- s.mu.TryLock() }()
		tookTheLock = <-done
		if tookTheLock {
			s.mu.Unlock() // do not leave this store deadlocked under a failing test
		}
	}

	_, _, fresh, err := s.BeginFresh("child", "parent", "span-1", noCeiling, time.Hour)
	if err != nil || !fresh {
		t.Fatalf("BeginFresh: fresh=%v err=%v", fresh, err)
	}
	if tookTheLock {
		t.Error("a second goroutine took the store's lock between BeginFresh's freshness " +
			"check and its mint — the two are not one continuously locked operation")
	}
}

// A SECOND, INDEPENDENT GUARD: many concurrent BeginFresh calls racing the SAME
// never-before-seen trace, of which exactly one may see it fresh and mint. Kept beside the
// deterministic test above as a real-contention sanity check, not the regression proof —
// a bare `go func` loop here let a deliberately reintroduced two-lock version through about
// as often as it failed it, because the gap the bug reopens is too small for `racers`
// goroutines to reliably land in without a shared release point. A STARTING GATE closes
// that: every goroutine blocks on the same unbuffered receive until it closes, releasing
// all of them at effectively the same instant, which is what gives the store's mutex real
// contention to arbitrate.
func TestBeginFreshUnderConcurrentCallsExactlyOneWins(t *testing.T) {
	s, _ := store(t)
	s.Begin("parent", "", "", 0, time.Hour)

	const racers = 200
	gate := make(chan struct{})
	var wg sync.WaitGroup
	wins := make([]bool, racers)
	wg.Add(racers)
	for i := 0; i < racers; i++ {
		go func(i int) {
			defer wg.Done()
			<-gate
			_, _, fresh, err := s.BeginFresh("contested", "parent", "span-1", noCeiling, time.Hour)
			if err != nil {
				t.Errorf("BeginFresh: %v", err)
			}
			wins[i] = fresh
		}(i)
	}
	close(gate) // every goroutine was already blocked on this; releases them all at once
	wg.Wait()

	won := 0
	for _, fresh := range wins {
		if fresh {
			won++
		}
	}
	if won != 1 {
		t.Errorf("%d of %d concurrent BeginFresh calls for the same trace won, want exactly 1",
			won, racers)
	}
}

// THE ROOT IS THE ORIGINAL TASK, RECORDED AT MINT: a root is its own root, and a child's is
// its parent's RECORDED root however deep it sits — looked up under the store's lock, never
// named by a caller. Two roots stay distinct.
func TestRootIsTheOriginalTaskAtEveryDepth(t *testing.T) {
	s, _ := store(t)
	rootTok, _, _ := s.Begin("root-a", "", "", 0, time.Hour)
	otherTok, _, _ := s.Begin("root-b", "", "", 0, time.Hour)
	childTok, _, _, _ := s.BeginFresh("child", "root-a", "sp-1", noCeiling, time.Hour)
	grandTok, _, _, _ := s.BeginFresh("grand", "child", "sp-2", noCeiling, time.Hour)

	want := map[string]string{rootTok: "root-a", childTok: "root-a", grandTok: "root-a", otherTok: "root-b"}
	for tok, root := range want {
		if got, ok := s.Root(tok, 0); !ok || got != root {
			t.Errorf("Root = %q, %v; want %q, true", got, ok, root)
		}
	}
	if _, ok := s.Root("not-a-real-token", 0); ok {
		t.Error("Root answered for a token that was never minted")
	}
}

// A LIVE ROOT'S CHILDREN KEEP ITS ROOT PAST DefaultTTL. Both real root minters ask for a
// capability longer than DefaultTTL (the scheduler 30 minutes), so the parent's lineage
// record must not be the only place its root is read from: 25 minutes in, every child must
// still be filed under the root, not become a root of its own and refill the table.
func TestAChildOfALongLivedRootKeepsItsRoot(t *testing.T) {
	s, advance := store(t)
	s.Begin("root-a", "", "", 0, 30*time.Minute)
	advance(25 * time.Minute)
	holds := true
	for i := 0; i < 5; i++ {
		tr := fmt.Sprintf("child-%d", i)
		tok, _, fresh, err := s.BeginFresh(tr, "root-a", "sp-"+tr, noCeiling, time.Hour)
		if err != nil || !fresh {
			t.Fatalf("BeginFresh(%s): fresh=%v err=%v", tr, fresh, err)
		}
		if got, ok := s.Root(tok, 0); !ok || got != "root-a" {
			t.Errorf("%s: Root = %q, %v; want root-a", tr, got, ok)
			holds = false
		}
	}
	attacks.Check(t, "gh-675", holds)
}

// A CHILD WHOSE PARENT THE STORE HAS NO RECORD OF IS REFUSED: only the console and the
// scheduler mint roots, and a child that cannot prove a lineage must neither borrow a name
// nor become a root of its own (a flood of those is the table-filling attack again). Nothing
// is minted.
func TestABeginFreshWithAnUnknownParentIsRefused(t *testing.T) {
	s, _ := store(t)
	tok, _, fresh, err := s.BeginFresh("orphan", "a-parent-nobody-minted", "sp", noCeiling, time.Hour)
	if !errors.Is(err, ErrUnknownParent) || fresh || tok != "" {
		t.Errorf("BeginFresh = %q, fresh=%v, %v; want ErrUnknownParent and no token", tok, fresh, err)
	}
	if s.Live() != 0 || s.Known("orphan") {
		t.Error("a refused mint left a capability or a lineage record behind")
	}
	attacks.Check(t, "gh-675", errors.Is(err, ErrUnknownParent) && !fresh && s.Live() == 0)
}

// A trusted re-mint of a known trace (a resume) keeps the root it was first recorded with.
func TestAReMintKeepsTheRecordedRoot(t *testing.T) {
	s, _ := store(t)
	s.Begin("root-a", "", "", 0, time.Hour)
	s.BeginFresh("child", "root-a", "sp", noCeiling, time.Hour)
	tok, _, err := s.Begin("child", "root-a", "sp", 1, time.Hour)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	if got, ok := s.Root(tok, 0); !ok || got != "root-a" {
		t.Errorf("Root after a re-mint = %q, %v; want root-a", got, ok)
	}
}

// Root answers only where Check does: an expired capability has no root to key by.
func TestRootIsRefusedWhereCheckIsRefused(t *testing.T) {
	s, advance := store(t)
	tok, _, _ := s.Begin("root-a", "", "", 0, time.Minute)
	advance(2 * time.Minute)
	if _, ok := s.Root(tok, 0); ok {
		t.Error("Root answered for an expired capability")
	}
}

// A RE-MINT KEEPS THE FIRST ROOT even when the lineage record has aged out and the caller
// names a different parent: the root is the original task's, not whatever the re-mint says.
func TestAReMintPastTheLineageRecordKeepsTheFirstRoot(t *testing.T) {
	s, advance := store(t)
	s.Begin("root-a", "", "", 0, 3*time.Hour)
	s.BeginFresh("c", "root-a", "sp", noCeiling, time.Hour)
	advance(DefaultTTL + time.Minute)
	tok, _, err := s.Begin("c", "", "", 1, time.Hour)
	if err != nil {
		t.Fatalf("Begin: %v", err)
	}
	if got, ok := s.Root(tok, 0); !ok || got != "root-a" {
		t.Errorf("Root after a re-mint past the record = %q, %v; want root-a", got, ok)
	}
}

// noCeiling is a depth ceiling no test lineage reaches; 0 is not "none", it refuses.
const noCeiling = 1 << 20

func TestBeginFreshRefusesEveryChildUnderAZeroCeiling(t *testing.T) {
	s := NewStore()
	if _, _, err := s.Begin("root", "", "", 0, time.Hour); err != nil {
		t.Fatal(err)
	}
	for _, ceiling := range []int{0, -1} {
		tok, _, fresh, err := s.BeginFresh("child", "root", "span", ceiling, time.Hour)
		if !errors.Is(err, ErrDepthCeiling) || tok != "" || fresh {
			t.Errorf("BeginFresh under ceiling %d = %q, fresh=%v, err=%v; want ErrDepthCeiling",
				ceiling, tok, fresh, err)
		}
	}
}

// MINTED REMEMBERS A TRACE FOR THE STORE'S OWN WINDOW, live or ended, and forgets it after.
func TestMintedRemembersAMintedTraceForTheWindow(t *testing.T) {
	s, advance := store(t)
	s.mintedWindow = time.Hour
	if s.Minted("t") {
		t.Fatal("a never-minted trace reads as minted")
	}
	if _, _, err := s.Begin("t", "", "", 0, time.Minute); err != nil {
		t.Fatal(err)
	}
	s.End("t")
	advance(DefaultTTL + time.Minute)
	if !s.Minted("t") {
		t.Error("a minted trace was forgotten before the window closed")
	}
	if s.Minted("other") {
		t.Error("an unrelated trace reads as minted")
	}
	advance(time.Hour)
	if s.Minted("t") {
		t.Error("a minted trace is remembered past the window")
	}
}

// A GRANT TAPPED LATE IN A CAPABILITY'S LIFE lasts the window from the tap, so the trace stays
// remembered until the capability's expiry plus the window, not the mint plus the window.
func TestMintedOutlastsAGrantTappedLateInTheCapabilitysLife(t *testing.T) {
	s, advance := store(t)
	s.mintedWindow = time.Hour
	if _, _, err := s.Begin("t", "", "", 0, 10*time.Minute); err != nil {
		t.Fatal(err)
	}
	advance(9 * time.Minute) // the tap, one minute before the capability expires
	advance(time.Hour + 30*time.Second)
	if !s.Minted("t") {
		t.Error("a grant tapped late in the capability's life outlived the memory of its trace")
	}
	advance(time.Minute)
	if s.Minted("t") {
		t.Error("the trace is remembered past the capability's expiry plus the window")
	}
}
