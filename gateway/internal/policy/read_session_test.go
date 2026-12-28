package policy

import (
	"strings"
	"testing"
	"time"
)

// WHAT A READ LEAVES BEHIND ENDS WHERE THE SESSION DOES, AND FOLLOWS A FORK (docs/specs/read-leak.md, "Interactions"). Start clean releases the session's key and
// everything under it; a fork begins under the same prints, the same bit and the same gap, and under none of the parent's grants.

// START CLEAN DELETES THE PRINTS AND THE COUNTED BIT, so there is no gap: the next turn's context is dropped and nothing is left to carry.
func TestPrintsAndCountedDieAtStartClean(t *testing.T) {
	freshTaintScope(t)
	SetTaintLedgerDir(t.TempDir())
	t.Cleanup(func() { SetTaintLedgerDir("") })
	BindTraceSession("sc-1", "sc-chat")
	sawBash(t, "sc-1", "b1")
	if _, err := postShell("sc-1", "b1", warranty); err != nil {
		t.Fatal(err)
	}
	// A job's run with no session, released by its own trace.
	sawBash(t, "sc-job", "b1")
	if _, err := postShell("sc-job", "b1", warranty); err != nil {
		t.Fatal(err)
	}
	if !carried("sc-1", "the fan warranty ends on friday") || !readSnapshotOf("sc-1").counted {
		t.Fatal("the read is not recorded before Start clean")
	}

	ReleaseTaint([]string{SessionKey("sc-chat"), "sc-job"})
	for _, trace := range []string{"sc-1", "sc-job"} {
		snap := readSnapshotOf(trace)
		if carried(trace, "the fan warranty ends on friday") || snap.counted || snap.gap {
			t.Errorf("%s: after Start clean the session still holds %s", trace, snap.describe())
		}
	}
	if len(readStores) != 0 {
		t.Errorf("the released keys still hold %d stores", len(readStores))
	}
	// A restart does not bring the bit back: the release is in the ledger.
	restartTaint(t)
	BindTraceSession("sc-1", "sc-chat")
	if ReadsUnchecked("sc-1") || readSnapshotOf("sc-1").counted {
		t.Error("a restart after Start clean put the counted bit back")
	}
	// Control: a read after Start clean is counted and printed again.
	sawBash(t, "sc-1", "b2")
	if _, err := postShell("sc-1", "b2", warranty); err != nil || !carried("sc-1", "the fan warranty ends on friday") || ReadsUnchecked("sc-1") {
		t.Error("the session does not read again after Start clean")
	}
}

// A FORK TAKES THE PRINTS AND THE COUNTED BIT AND NO GRANT (docs/specs/read-leak.md, "Interactions"): a fork is never a way to a clean session, and a tap on the parent's read is not
// the fork's. The copy goes ahead of both early returns of InheritSessionPosture, so a fork that already holds the parent's flags is not left
// without the prints.
func TestAForkTakesPrintsAndCountedNotGrants(t *testing.T) {
	readSession(t, "fk-parent", "fk-parent-chat")
	BindTraceSession("fk-fork", "fk-fork-chat")
	BindTraceSession("fk-same", "fk-same-chat")
	sawBash(t, "fk-parent", "b1")
	if _, err := postShell("fk-parent", "b1", warranty); err != nil {
		t.Fatal(err)
	}
	// The parent has a grant on a read, as a tap would write it; it is keyed by the parent's trace.
	grantForRun("fk-parent", readGrantName(0, "html.duckduckgo.com"), time.Hour, grantShown{}, "9")
	// "fk-same" already holds the parent's flags (it read the same kind of thing), so InheritSessionPosture joins nothing new.
	sawBash(t, "fk-same", "other")
	if _, err := postShell("fk-same", "other", "an unrelated read with enough words to make runs"); err != nil {
		t.Fatal(err)
	}

	for _, fork := range []string{"fk-fork", "fk-same"} {
		session := SessionOfTrace(fork)
		if !InheritSessionPosture(SessionKey("fk-parent-chat"), SessionKey(session)) {
			t.Fatalf("%s: the posture did not carry over", fork)
		}
		if !carried(fork, "the fan warranty ends on friday") {
			t.Errorf("%s: the fork did not take the parent's prints (%s)", fork, readSnapshotOf(fork).describe())
		}
		if !readSnapshotOf(fork).counted {
			t.Errorf("%s: the fork did not take the counted bit", fork)
		}
		if grantedForRun(fork, readGrantName(0, "html.duckduckgo.com")) || grantedForRun(session, readGrantName(0, "html.duckduckgo.com")) {
			t.Errorf("%s: the fork took the parent's grant", fork)
		}
	}
	if !carried("fk-same", "an unrelated read with enough words") {
		t.Error("the fork that already held a store lost its own prints to the copy")
	}
	if !grantedForRun("fk-parent", readGrantName(0, "html.duckduckgo.com")) {
		t.Error("the parent lost its own grant")
	}
	// The fork's later reads are its own: nothing flows back.
	sawBash(t, "fk-fork", "b9")
	if _, err := postShell("fk-fork", "b9", "a line only the fork read, with enough words to count"); err != nil {
		t.Fatal(err)
	}
	if carried("fk-parent", "a line only the fork read with enough") {
		t.Error("a fork's read reached its parent")
	}
}

// A PARENT WITH COUNTED AND NO PRINTS GIVES A FORK THE GAP, by the bit it inherited; a parent that read nothing gives it nothing.
func TestAForkOfALostParentIsInGap(t *testing.T) {
	freshTaintScope(t)
	SetTaintLedgerDir(t.TempDir())
	t.Cleanup(func() { SetTaintLedgerDir("") })
	BindTraceSession("lp-parent", "lp-parent-chat")
	sawBash(t, "lp-parent", "b1")
	if _, err := postShell("lp-parent", "b1", warranty); err != nil {
		t.Fatal(err)
	}
	restartTaint(t)
	BindTraceSession("lp-fork", "lp-fork-chat")
	BindTraceSession("lp-clean", "lp-clean-chat")
	BindTraceSession("lp-nothing", "lp-nothing-chat")
	if !InheritSessionPosture(SessionKey("lp-parent-chat"), SessionKey("lp-fork-chat")) {
		t.Fatal("the posture did not carry over")
	}
	if !ReadsUnchecked("lp-fork") {
		t.Errorf("a fork of a session that lost its prints is clean: %s", readSnapshotOf("lp-fork").describe())
	}
	if !InheritSessionPosture(SessionKey("lp-nothing-chat"), SessionKey("lp-clean-chat")) || ReadsUnchecked("lp-clean") || strings.Contains(readSnapshotOf("lp-clean").describe(), "counted=true") {
		t.Error("a parent that read nothing marked its fork")
	}
}
