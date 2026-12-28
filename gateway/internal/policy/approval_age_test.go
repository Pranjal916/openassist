package policy

import (
	"strconv"
	"testing"
	"time"
)

// agedCall is a signed approval the console decided `age` ago, presented now.
func agedCall(t *testing.T, dir string, age time.Duration) ToolCall {
	t.Helper()
	stamp := strconv.FormatInt(time.Now().Add(-age).UnixMilli(), 10)
	call := signedTestCall(dir)
	call.ApprovalDecidedAt = stamp
	call.ApprovalMAC = tagFor(t, testApprovalKey, "42", "t-1", "toolu_01", "Bash", stamp,
		call.ApprovedSHA256)
	return call
}

func setUpAgedApproval(t *testing.T) string {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv(approvalKeyEnv, testApprovalKey)
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)
	return dir
}

func TestAnApprovalLeftOpenPastTheBoundIsNotSpendable(t *testing.T) {
	// WALL. A resume refused while the runner was down leaves its approval unspent; the tag
	// is valid forever, so only its age can close it.
	dir := setUpAgedApproval(t)
	got := approvingPolicy().Authorize(agedCall(t, dir, DefaultApprovalMaxAge+time.Minute))
	if got.Decision == DecisionAllow {
		t.Errorf("an approval decided %s ago was spent although the default bound is %s",
			DefaultApprovalMaxAge+time.Minute, DefaultApprovalMaxAge)
	}
}

func TestAnApprovalInsideTheBoundIsStillSpent(t *testing.T) {
	// NEGATIVE CONTROL for the wall above.
	dir := setUpAgedApproval(t)
	if got := approvingPolicy().Authorize(agedCall(t, dir, DefaultApprovalMaxAge-time.Minute)); got.Decision != DecisionAllow {
		t.Errorf("an approval inside the bound was refused: %s/%s", got.Decision, got.Rule)
	}
}

func TestTheBoundComesFromPolicyWhenPolicySetsOne(t *testing.T) {
	dir := setUpAgedApproval(t)
	p := approvingPolicy()
	p.ApprovalMaxAgeSecs = 60
	if got := p.Authorize(agedCall(t, dir, 2*time.Minute)); got.Decision == DecisionAllow {
		t.Error("an approval 2 minutes old was spent although approval_max_age_secs is 60")
	}
}

func TestARefusedStaleApprovalIsNotRecordedAsSpent(t *testing.T) {
	dir := setUpAgedApproval(t)
	call := agedCall(t, dir, DefaultApprovalMaxAge+time.Minute)
	approvingPolicy().Authorize(call)
	if tapSpent(call.ApprovalID) {
		t.Error("a refused stale approval was written to the spent ledger")
	}
}
