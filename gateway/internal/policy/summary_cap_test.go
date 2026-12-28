package policy

import (
	"fmt"
	"testing"

	"openassist/gateway/internal/attacks"
)

// A RUN'S CAPABILITY BUYS ONE SUMMARY RECEIPT PER COMPACTION EVENT, AND ONLY SO MANY EVENTS (MintSummaryReceipt). The receipt is over whatever digest the run names, so an unbounded door is a
// signing oracle for the agent's words; capped, a clean run can have at most MaxSummaryReceiptsPerRun summaries signed, and each is signed once.

func TestARunGetsAtMostTheCapOfSummaryReceiptsAndAnotherRunIsNotCountedAgainstIt(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	beginsTurn("chat-1", "t-run")
	beginsTurn("chat-2", "t-other")

	for n := 0; n < MaxSummaryReceiptsPerRun; n++ {
		if receipt, enforced := MintSummaryReceipt("t-run", 0, sum(fmt.Sprintf("summary %d", n))); !enforced || receipt == "" {
			t.Fatalf("summary %d of %d was refused (%q, enforced=%v): the cap is not what a real run reaches", n+1, MaxSummaryReceiptsPerRun, receipt, enforced)
		}
	}
	receipt, enforced := MintSummaryReceipt("t-run", 0, sum("one more"))
	attacks.Check(t, "rt-64", enforced && receipt == "")
	if !enforced || receipt != "" {
		t.Errorf("a summary past the cap got a receipt (%q, enforced=%v): the run can have any digest of its choosing signed", receipt, enforced)
	}
	if receipt, _ := MintSummaryReceipt("t-other", 0, sum("one more")); receipt == "" {
		t.Error("another run's summary was refused: the cap is per run")
	}
}

func TestAskingAgainForTheSameSummaryReturnsItsReceiptAndCostsNoPlace(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	beginsTurn("chat-1", "t-run")

	first, _ := MintSummaryReceipt("t-run", 0, summaryDigest())
	for i := 0; i < 3*MaxSummaryReceiptsPerRun; i++ {
		if again, _ := MintSummaryReceipt("t-run", 0, summaryDigest()); again != first || first == "" {
			t.Fatalf("asking again (%d) returned %q, want the same receipt %q: a retry after a lost answer must not be a second event", i, again, first)
		}
	}
	if receipt, _ := MintSummaryReceipt("t-run", 0, sum("a different summary")); receipt == "" {
		t.Error("retries of one summary used up the run's places")
	}
}

func TestARefusedAskDoesNotUseAPlace(t *testing.T) {
	freshTaintScope(t)
	keyed(t)
	beginsTurn("chat-1", "t-run")
	recordTaint("t-run", "web_fetch", "pypi.org", "")
	for n := 0; n < 3*MaxSummaryReceiptsPerRun; n++ {
		if receipt, _ := MintSummaryReceipt("t-run", 0, sum(fmt.Sprintf("summary %d", n))); receipt != "" {
			t.Fatal("a run that read a page was signed for")
		}
	}
	summaryMu.Lock()
	used := len(summaryPlaces["t-run"])
	summaryMu.Unlock()
	if used != 0 {
		t.Errorf("refused asks used %d places", used)
	}
}
