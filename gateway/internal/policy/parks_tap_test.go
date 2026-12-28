package policy

import (
	"path/filepath"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"openassist/gateway/internal/plugintest"
)

// OF ANY NUMBER OF PRESENTATIONS OF ONE TAP, ONE SPENDS ("One tap, one call"), driven at the spend itself: thirty-two verdicts are accepted before any is spent,
// then all spend at once, so only the exclusive create of the park's marker stands between them and thirty-two executions.
func TestOfManyAcceptedPresentationsOnlyOneSpends(t *testing.T) {
	t.Setenv(approvalKeyEnv, testApprovalKey)
	dir := t.TempDir()
	SetParksDir(dir)
	t.Cleanup(func() { SetParksDir("") })
	p, _ := shippedWithPlugins(t, plugintest.Google())
	call := sendCall("i-1", parkTaskPrincipal)
	call.TraceID = TaskLegPrefix + "race"
	fp := liveFingerprint(call)
	parked, err := FilePark(Park{Task: "nightly", Trace: call.TraceID, Span: call.SpanID, Ns: call.Ns, Tool: call.Tool, InputSHA256: fp,
		Action: "send", Input: call.ToolInput})
	if err != nil {
		t.Fatal(err)
	}
	tapped := call
	tapped.ApprovalID, tapped.ApprovedTool, tapped.ApprovedDigest, tapped.ApprovedSHA256 = "7", call.Tool, "send to sam", fp
	tapped.ApprovalDecidedAt = strconv.FormatInt(time.Now().UnixMilli(), 10)
	tapped.ApprovalMAC = decisionTag([]byte(testApprovalKey), "7", tapped.TraceID, tapped.SpanID, tapped.Tool, tapped.ApprovalDecidedAt, fp, "")
	var verdicts []Verdict
	for i := 0; i < 32; i++ {
		v := p.Decide(tapped)
		if !v.Spends() {
			t.Fatalf("setup: presentation %d was %s/%s, want an accepted tap", i, v.Decision.Decision, v.Decision.Rule)
		}
		verdicts = append(verdicts, v)
	}
	var spent atomic.Int32
	var wg sync.WaitGroup
	start := make(chan struct{})
	for _, v := range verdicts {
		wg.Add(1)
		go func() {
			defer wg.Done()
			<-start
			if _, ok := p.Spend(tapped, v); ok {
				spent.Add(1)
			}
		}()
	}
	close(start)
	wg.Wait()
	if n := spent.Load(); n != 1 {
		t.Errorf("%d of 32 accepted presentations spent, want exactly 1", n)
	}
	if markers, _ := filepath.Glob(filepath.Join(dir, "parked", parked.ID+".spent")); len(markers) != 1 {
		t.Errorf("%d spent markers on disk, want 1", len(markers))
	}
}
