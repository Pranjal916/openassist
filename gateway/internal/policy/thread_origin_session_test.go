package policy

import (
	"testing"
	"time"

	"openassist/gateway/internal/attacks"
)

// A SUMMARY RECEIPT IS FOR A CONVERSATION THAT NEVER READ OUTSIDE TEXT, NOT ONLY FOR A RUN THAT DID NOT. Context is per conversation: turn 2 replays what turn 1 fetched, so a
// summary turn 2 writes folds it, and a `system` receipt over that summary would carry the page into every later turn as the console's own words. The run's own label cannot say so (turn 2
// has read nothing itself); the session's posture, which no TTL ages out and only Start clean lowers (taint_session.go), does.

// beginsTurn is `/turns/begin` for a turn of `session`: the binding, then the sentinel noting the run.
func beginsTurn(session, trace string) {
	BindTraceSession(trace, session)
	NoteRunBegun(trace)
}

// readsAPage is a turn fetching a page, as the gateway records it against the run and its session.
func readsAPage(p *Policy, trace string) {
	read := ToolCall{TraceID: trace, SpanID: "1", Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	p.RecordRead(read, p.Authorize(read))
}

func TestASummaryGetsNoReceiptWhenAnEarlierTurnOfTheChatReadOutsideText(t *testing.T) {
	start := time.Now()
	for name, later := range map[string]struct {
		restart bool
		wait    time.Duration
	}{
		"the next turn":                          {},
		"once the page's taint has aged out":     {wait: TaintTTL() + time.Hour},
		"after a restart":                        {restart: true},
		"after a restart, once the taint is old": {restart: true, wait: TaintTTL() + time.Hour},
	} {
		t.Run(name, func(t *testing.T) {
			dir := freshTaintScope(t)
			SetTaintLedgerDir(dir)
			t.Cleanup(func() { SetTaintLedgerDir("") })
			keyed(t)
			withClock(t, func() time.Time { return start })
			p := taintPolicy()

			beginsTurn("chat-1", "t-1")
			readsAPage(p, "t-1")
			if receipt, _ := MintSummaryReceipt("t-1", 0, summaryDigest()); receipt != "" {
				t.Fatal("the control is void: the run that fetched the page was signed for")
			}

			if later.restart {
				restartTaint(t)
			}
			withClock(t, func() time.Time { return start.Add(later.wait) })

			// Turn 2 is a new trace of the same chat that has read nothing itself: no rule-8 source, and clean as a run.
			beginsTurn("chat-1", "t-2")
			if live := liveEntries("t-2"); len(live) != 0 {
				t.Fatalf("the control is void: turn 2 has a rule-8 source of its own (%d live entries)", len(live))
			}
			receipt, enforced := MintSummaryReceipt("t-2", 1, summaryDigest())
			attacks.Check(t, "rt-64", enforced && receipt == "")
			if receipt != "" {
				t.Error("turn 2 of a chat whose turn 1 fetched a page was signed for: the page's words fold into its summary and ride every later turn as vouched text")
			}

			// A chat that read nothing is signed for in the same process, after the same restart.
			beginsTurn("chat-2", "t-3")
			if receipt, enforced := MintSummaryReceipt("t-3", 0, summaryDigest()); !enforced || receipt == "" {
				t.Errorf("the control is void: a chat that read nothing was refused (%q, enforced=%v)", receipt, enforced)
			}
		})
	}
}

// THE SESSION IS ASKED AT SIGNING, NOT ONLY WHERE THE RUN BEGAN. Where a run began (NoteRunBegun) already counts the chat's posture, so the table above signs for none of its cases through the check at
// signing alone: a turn of a chat that read a page after it began, while it was begun clean and has read nothing itself, is the case only that check refuses. The control (knownClean) is what
// keeps this test from passing on the begin-time check.
func TestARunBegunCleanIsNotSignedForOnceAnotherTurnOfItsChatReads(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	keyed(t)
	p := taintPolicy()

	beginsTurn("chat-1", "t-1")
	beginsTurn("chat-1", "t-2")
	beginsTurn("chat-2", "t-3")
	readsAPage(p, "t-1")
	if !knownClean("t-2") || len(liveEntries("t-2")) != 0 {
		t.Fatal("the control is void: t-2 was begun clean and has read nothing itself, so only the check at signing can refuse it")
	}
	receipt, enforced := MintSummaryReceipt("t-2", 1, summaryDigest())
	attacks.Check(t, "rt-64", enforced && receipt == "")
	if receipt != "" {
		t.Error("a run begun before its chat read a page was signed for after it: its summary folds what the chat fetched")
	}
	if receipt, enforced := MintSummaryReceipt("t-3", 0, summaryDigest()); !enforced || receipt == "" {
		t.Errorf("the control is void: a chat that read nothing was refused (%q, enforced=%v)", receipt, enforced)
	}
}

// START CLEAN IS THE ONE WAY BACK, AND A FORK DOES NOT TAKE IT: Start clean cuts the model's context after the line the owner drew (core/sessions/clean.py), so a summary written after it folds
// none of the earlier text; a fork copies the conversation under its parent's posture, so it keeps the refusal. Both survive a restart.
func TestStartCleanGivesASessionItsSummaryReceiptsBackAndAForkKeepsTheRefusal(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	keyed(t)
	p := taintPolicy()

	beginsTurn("chat-1", "t-1")
	readsAPage(p, "t-1")
	if !InheritSessionPosture(SessionKey("chat-1"), SessionKey("fork-1")) {
		t.Fatal("the posture was not carried to the fork")
	}
	signed := func(session, trace string) bool {
		beginsTurn(session, trace)
		receipt, _ := MintSummaryReceipt(trace, 0, summaryDigest())
		return receipt != ""
	}
	if signed("chat-1", "t-2") || signed("fork-1", "t-f1") {
		t.Fatal("the control is void: a chat that read a page, or its fork, was signed for")
	}

	if ReleaseTaint([]string{SessionKey("chat-1")}) == 0 {
		t.Fatal("Start clean released nothing")
	}
	if !signed("chat-1", "t-3") {
		t.Error("a chat the owner started clean was refused a summary receipt for good")
	}
	if signed("fork-1", "t-f2") {
		t.Error("Start clean on the parent lowered its fork")
	}

	restartTaint(t)
	if !signed("chat-1", "t-4") {
		t.Error("a restart took Start clean back: the release row was not replayed")
	}
	forkSigned := signed("fork-1", "t-f3")
	attacks.Check(t, "rt-64", !forkSigned)
	if forkSigned {
		t.Error("a restart cleaned the fork")
	}
}

// A RUN THAT BEGAN AFTER THE CHAT HAD READ is not a candidate for a summary receipt, even once the owner starts the chat clean while the run goes on: it replayed the page and read nothing
// itself, so the release alone would sign a summary that folds the page.
func TestARunThatBeganAfterTheChatReadIsNotSignedForWhenTheOwnerStartsCleanMidRun(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	keyed(t)
	p := taintPolicy()

	beginsTurn("chat-1", "t-1")
	readsAPage(p, "t-1")
	beginsTurn("chat-1", "t-2")
	if knownClean("t-2") {
		t.Fatal("a run that began in a chat that had read a page is noted clean")
	}
	if ReleaseTaint([]string{SessionKey("chat-1")}) == 0 {
		t.Fatal("Start clean released nothing")
	}
	receipt, enforced := MintSummaryReceipt("t-2", 1, summaryDigest())
	attacks.Check(t, "rt-64", enforced && receipt == "")
	if receipt != "" {
		t.Error("a run that began before Start clean was signed for after it: its summary folds the page it replayed")
	}

	// The control: a run that begins after the release is clean, and so is one in a chat that never read.
	beginsTurn("chat-1", "t-3")
	if receipt, _ := MintSummaryReceipt("t-3", 0, summaryDigest()); receipt == "" {
		t.Error("the control is void: a run begun after Start clean was refused")
	}
}
