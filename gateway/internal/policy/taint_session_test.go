package policy

import (
	"testing"
	"time"
)

// The session key holds the posture a session's reads raised, with no TTL, until the owner's
// Start clean releases it. Rule 8 reads it too (taint_chat_test.go).

func TestASessionsPostureOutlivesTheTraceEntryThatRaisedIt(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	start := time.Now()
	withClock(t, func() time.Time { return start })

	BindTraceSession("turn-1", "chat-1")
	recordTaint("turn-1", "web_fetch", "https://example.com/", "")
	recordTaint("turn-1", "memory_read", "notes/a.md", "")

	withClock(t, func() time.Time { return start.Add(TaintTTL() + time.Minute) })
	if memory, internet := PostureOf("turn-1"); memory || internet {
		t.Fatalf("the trace's own entries outlived TaintTTL: memory=%v internet=%v", memory, internet)
	}
	if memory, internet := SessionPostureOf("turn-1"); !memory || !internet {
		t.Errorf("the session lost its posture with the trace entry: memory=%v internet=%v", memory, internet)
	}
	BindTraceSession("turn-2", "chat-1")
	if _, internet := SessionPostureOf("turn-2"); !internet {
		t.Error("the session's next turn does not begin with its internet posture")
	}
	BindTraceSession("turn-3", "chat-2")
	if memory, internet := SessionPostureOf("turn-3"); memory || internet {
		t.Errorf("another session began with memory=%v internet=%v, want clean", memory, internet)
	}
}

func TestAMemoryOnlySessionIsNotInternetTainted(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)

	// An unbound trace raises no session, whatever it reads.
	recordTaint("turn-0", "memory_read", "notes/a.md", "")
	BindTraceSession("turn-1", "chat-1")
	if memory, internet := SessionPostureOf("turn-1"); memory || internet {
		t.Errorf("a session nobody read for has memory=%v internet=%v, want clean", memory, internet)
	}

	BindTraceSession("turn-2", "chat-2")
	recordTaint("turn-2", "memory_read", "notes/a.md", "")
	recordTaint("turn-2", "memory_search", "", "")
	BindTraceSession("turn-3", "chat-2")
	if memory, internet := SessionPostureOf("turn-3"); !memory || internet {
		t.Errorf("a notes-only session has memory=%v internet=%v, want memory only", memory, internet)
	}

	// sources/ holds synced mail, so reading it is an internet read.
	recordTaint("turn-3", "memory_read", "sources/mail/1.md", "")
	if memory, internet := SessionPostureOf("turn-3"); !memory || !internet {
		t.Errorf("a read of sources/ left memory=%v internet=%v, want both", memory, internet)
	}
}

func TestStartCleanReleasesTheSessionAndAReplayKeepsItReleased(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	BindTraceSession("turn-1", "chat-1")
	BindTraceSession("turn-9", "chat-9")
	if !recordTaint("turn-1", "web_fetch", "https://example.com/", "") ||
		!recordTaint("turn-9", "web_fetch", "https://example.com/", "") {
		t.Fatal("a read did not reach the ledger")
	}
	restartTaint(t)
	BindTraceSession("turn-2", "chat-1")
	if _, internet := SessionPostureOf("turn-2"); !internet {
		t.Fatal("a restart forgot the session's posture")
	}

	if released := ReleaseTaint([]string{SessionKey("chat-1")}); released != 1 {
		t.Fatalf("Start clean released %d, want 1", released)
	}
	if _, internet := SessionPostureOf("turn-2"); internet {
		t.Error("the session is still internet-tainted after Start clean")
	}
	if ReleaseTaint([]string{SessionKey("chat-1")}) != 0 {
		t.Error("releasing a clean session counted something")
	}
	restartTaint(t)
	BindTraceSession("turn-3", "chat-1")
	BindTraceSession("turn-10", "chat-9")
	if _, internet := SessionPostureOf("turn-3"); internet {
		t.Error("a restart brought back a released session's posture")
	}
	if _, internet := SessionPostureOf("turn-10"); !internet {
		t.Error("releasing one session cleared another's posture")
	}
}

func TestASessionWritesOneRowPerFlagNotPerRead(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })

	rows := 0
	appendTaintHook = func(r []taintLedgerRow) error {
		for _, row := range r {
			if row.Op == "session" {
				rows++
			}
		}
		return nil
	}
	BindTraceSession("turn-1", "chat-1")
	for i := 0; i < 20; i++ {
		recordTaint("turn-1", "web_fetch", "https://example.com/", "")
	}
	if rows != 1 {
		t.Errorf("twenty fetches wrote %d session rows, want 1", rows)
	}
}

func TestABindingKeepsItsSessionThroughAReMintThatNamesNone(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	BindTraceSession("turn-1", "chat-1")
	BindTraceSession("turn-1", "")
	if got := SessionOfTrace("turn-1"); got != "chat-1" {
		t.Errorf("a re-mint naming no session left the trace bound to %q, want chat-1", got)
	}
	BindTraceSession("turn-2", "")
	if got := SessionOfTrace("turn-2"); got != "" {
		t.Errorf("a trace that never named a session is bound to %q", got)
	}
}

func TestOldBindingsAreDropped(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)
	start := time.Now()
	withClock(t, func() time.Time { return start })
	BindTraceSession("old", "chat-1")
	withClock(t, func() time.Time { return start.Add(TaskGrantTTL + time.Minute) })
	BindTraceSession("new", "chat-1")
	if got := SessionOfTrace("old"); got != "" {
		t.Errorf("a binding older than TaskGrantTTL is still held, bound to %q", got)
	}
}

func TestAForkStartsUnderItsParentsPostureAndOnlyStartCleanLowersIt(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)

	BindTraceSession("turn-1", "parent")
	recordTaintLegs("turn-1", "mcp__mail__read", "inbox", "", true)
	recordTaint("turn-1", "web_fetch", "https://example.com/", "")
	recordTaint("turn-1", "memory_read", "notes/a.md", "")
	if !InheritSessionPosture(SessionKey("parent"), SessionKey("fork")) {
		t.Fatal("the posture was not carried to the fork")
	}
	BindTraceSession("turn-2", "fork")
	if memory, internet := SessionPostureOf("turn-2"); !memory || !internet {
		t.Errorf("the fork began clean: memory=%v internet=%v, want its parent's posture", memory, internet)
	}
	if plugins, _ := pluginsRead("turn-2"); len(plugins) != 1 || plugins[0] != "mail" {
		t.Errorf("the fork did not inherit the plugins its parent read: %v", plugins)
	}

	// The parent is unchanged, and the fork's own reads do not flow back.
	recordTaint("turn-2", "memory_read", "notes/b.md", "")
	BindTraceSession("turn-3", "parent")
	if _, held := sessionPosture[SessionKey("parent")]; !held {
		t.Error("the parent lost its posture")
	}

	// Start clean on the fork lowers the fork alone.
	ReleaseTaint([]string{SessionKey("fork")})
	BindTraceSession("turn-4", "fork")
	if memory, internet := SessionPostureOf("turn-4"); memory || internet {
		t.Errorf("Start clean did not lower the fork: memory=%v internet=%v", memory, internet)
	}
	BindTraceSession("turn-5", "parent")
	if _, internet := SessionPostureOf("turn-5"); !internet {
		t.Error("Start clean on the fork lowered its parent")
	}
}

func TestAParentThatReadNothingLeavesTheForkCleanAndASessionCannotInheritItself(t *testing.T) {
	ForgetTaint()
	t.Cleanup(ForgetTaint)

	if !InheritSessionPosture(SessionKey("quiet"), SessionKey("fork")) {
		t.Fatal("a clean parent was refused")
	}
	if _, held := sessionPosture[SessionKey("fork")]; held {
		t.Error("a clean parent wrote a posture row for its fork")
	}
	if InheritSessionPosture(SessionKey("a"), SessionKey("a")) || InheritSessionPosture("", SessionKey("a")) ||
		InheritSessionPosture(SessionKey("a"), "") {
		t.Error("a missing or identical key was accepted")
	}
}
