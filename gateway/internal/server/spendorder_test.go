package server

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// THE TAP IS SPENT LAST ON /execute: decide, record, hold, arm, then the spend, then the
// dispatch. Every test here runs with the approval key set, which is the deployment the
// ordering exists for.

const spendKey = "a-test-approval-key-not-a-real-one"

// signedTap is the call as a resumed run presents it: the owner's tap, signed the way
// core/security/decision_mac signs it (spelled out, so a change to the string has to be made
// here by somebody who has read both).
func signedTap(call policy.ToolCall, id string) policy.ToolCall {
	call.ApprovalID, call.ApprovedTool = id, call.Tool
	call.ApprovedDigest = digest.Of(call.Tool, call.ToolInput)
	call.ApprovedSHA256 = digest.InputSHA256(call.Tool, call.ToolInput,
		digest.Context{Ns: call.Ns, Cwd: call.Cwd})
	call.ApprovalDecidedAt = decidedNow
	mac := hmac.New(sha256.New, []byte(spendKey))
	mac.Write([]byte(strings.Join([]string{"v2", id, call.TraceID, call.SpanID, call.Tool,
		"approved", call.ApprovalDecidedAt, call.ApprovedSHA256}, "|")))
	call.ApprovalMAC = hex.EncodeToString(mac.Sum(nil))
	return call
}

func pausingPolicy(scratch string) *policy.Policy {
	return &policy.Policy{
		Version:           1,
		Allow:             []string{"Bash", "Write"},
		IrreversibleBash:  []string{"rm"},
		PauseIrreversible: true,
		Namespaces: map[string]policy.NamespacePolicy{
			"work": {ExtraRoots: []string{scratch}}},
	}
}

func spendServer(t *testing.T) (*gatewayServer, string) {
	t.Helper()
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	t.Cleanup(policy.ForgetSpentApprovals)
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, pausingPolicy(scratch), true)
	return srv, scratch
}

func shellCall(scratch string) policy.ToolCall {
	return policy.ToolCall{
		TraceID: "t-1", SpanID: "toolu_1", ToolUseID: "toolu_1", Ns: "work", Tool: "Bash",
		Cwd: scratch, ToolInput: map[string]any{"command": "rm -rf " + filepath.Join(scratch, "build")},
	}
}

// selfAsk is the pause that records a hold: this gateway answering need_approval.
func selfAsk(t *testing.T, srv *gatewayServer, call policy.ToolCall) {
	t.Helper()
	if _, got := post(t, srv, "/execute", call); got.Decision != policy.DecisionNeedApproval {
		t.Fatalf("the ask answered %s/%s; it has to pause for a hold to exist", got.Decision,
			got.Rule)
	}
}

// A GENUINE TAP IS SPENT EXACTLY ONCE ON THE SHELL ARM. Nothing forks for a shell here — the
// room performs it — but this allow is its permission, so the verdict that authorises it is
// the one that burns the tap, and a second presentation is asked again.
func TestAGenuineTapIsSpentOnceOnTheShellArm(t *testing.T) {
	srv, scratch := spendServer(t)
	call := shellCall(scratch)
	selfAsk(t, srv, call)

	_, got := post(t, srv, "/execute", signedTap(call, "101"))
	if got.Decision != policy.DecisionAllow || got.Rule != policy.RuleApproved ||
		got.NotRun != string(v1.NotPerformedHere) {
		t.Fatalf("the tapped shell answered %s/%s not_run=%q", got.Decision, got.Rule, got.NotRun)
	}
	_, again := post(t, srv, "/execute", signedTap(call, "101"))
	if again.Decision == policy.DecisionAllow {
		t.Fatalf("one tap authorised the shell twice: %s/%s", again.Decision, again.Rule)
	}
}

// NO HOLD, NO SPEND. A tap presented where this gateway never asked is answered without being
// burned, so the owner's tap still works once the pause really happens.
func TestATapIsNotSpentWhereThisGatewayNeverAsked(t *testing.T) {
	srv, scratch := spendServer(t)
	call := shellCall(scratch)
	call.SpanID, call.ToolUseID = "toolu_2", "toolu_2"
	call.ToolInput = map[string]any{"command": "rm -rf " + filepath.Join(scratch, "nohold")}

	_, got := post(t, srv, "/execute", signedTap(call, "102"))
	if got.Decision != policy.DecisionAllow || !strings.Contains(got.Note, "never asked") {
		t.Fatalf("a tap with no hold answered %s/%s: %q", got.Decision, got.Rule, got.Note)
	}
	selfAsk(t, srv, call)
	_, after := post(t, srv, "/execute", signedTap(call, "102"))
	if after.Rule != policy.RuleApproved || !strings.Contains(after.Note, "shell runs in the room") {
		t.Fatalf("the tap was burned by the presentation that had no hold: %s/%s %q",
			after.Decision, after.Rule, after.Note)
	}
}

// NOTHING HERE PERFORMS IT, SO NOTHING IS SPENT — and `/authorize` keeps spending on its
// own answer, once.
func TestATapIsNotSpentOnACallThisGatewayCannotPerformAndAuthorizeStillSpendsIt(t *testing.T) {
	srv, scratch := spendServer(t)
	outside := filepath.Join(t.TempDir(), "elsewhere.txt")
	call := policy.ToolCall{TraceID: "t-1", SpanID: "toolu_3", ToolUseID: "toolu_3", Ns: "work",
		Tool: "Write", Cwd: scratch,
		ToolInput: map[string]any{"file_path": outside, "content": "x"}}
	selfAsk(t, srv, call)

	_, got := post(t, srv, "/execute", signedTap(call, "103"))
	if got.Decision != policy.DecisionAllow || got.NotRun != string(v1.NotPerformedHere) ||
		strings.Contains(got.Note, "shell") {
		t.Fatalf("a write answered %s/%s not_run=%q %q", got.Decision, got.Rule, got.NotRun,
			got.Note)
	}
	_, first := post(t, srv, "/authorize", signedTap(call, "103"))
	if first.Rule != policy.RuleApproved {
		t.Fatalf("/authorize found the tap already spent (%s/%s): the call nothing performed "+
			"burned it", first.Decision, first.Rule)
	}
	_, second := post(t, srv, "/authorize", signedTap(call, "103"))
	if second.Decision == policy.DecisionAllow {
		t.Fatalf("/authorize spent one tap twice: %s/%s", second.Decision, second.Rule)
	}
}

// TWO PRESENTATIONS OF ONE TAP AT ONCE: EXACTLY ONE IS ALLOWED. Both can pass the decision —
// neither has spent it yet — so the spend is where one of them has to lose.
func TestConcurrentPresentationsOfOneTapSpendItOnce(t *testing.T) {
	srv, scratch := spendServer(t)
	call := shellCall(scratch)
	call.SpanID, call.ToolUseID = "toolu_4", "toolu_4"
	selfAsk(t, srv, call)
	body, err := json.Marshal(signedTap(call, "104"))
	if err != nil {
		t.Fatal(err)
	}

	const racers = 8
	var wg sync.WaitGroup
	answers := make([]reply, racers)
	start := make(chan struct{})
	for i := 0; i < racers; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			<-start
			r := httptest.NewRequest(http.MethodPost, "/execute", bytes.NewReader(body))
			r.Header.Set("Authorization", "Bearer the-bearer")
			w := httptest.NewRecorder()
			srv.routes().ServeHTTP(w, r)
			_ = json.Unmarshal(w.Body.Bytes(), &answers[i])
		}(i)
	}
	close(start)
	wg.Wait()

	allowed := 0
	for _, a := range answers {
		if a.Decision == policy.DecisionAllow {
			allowed++
		} else if a.Decision != policy.DecisionNeedApproval {
			t.Errorf("a losing presentation answered %s/%s; it should be asked again",
				a.Decision, a.Rule)
		}
	}
	if allowed != 1 {
		t.Fatalf("%d of %d concurrent presentations of one tap were allowed", allowed, racers)
	}
}

// THE ATTACK, ON THE DOOR THAT ACTS: a genuine tuple lifted off the owner's tap, arguments the
// caller chose with their fingerprint computed by the caller, and a hold for them from asking
// once. Refused by the tag, which now covers the fingerprint this gateway recomputes; the
// genuine call then runs once.
func TestTheGenuineTupleWithTheCallersOwnArgumentsIsRefusedOnExecute(t *testing.T) {
	srv, scratch := spendServer(t)
	genuine := shellCall(scratch)
	genuine.SpanID, genuine.ToolUseID = "toolu_5", "toolu_5"
	selfAsk(t, srv, genuine)
	tap := signedTap(genuine, "105")

	attack := genuine
	attack.ToolInput = map[string]any{"command": "rm -rf /memory"}
	selfAsk(t, srv, attack)
	forged := tap
	forged.ToolInput = attack.ToolInput
	forged.ApprovedDigest = digest.Of(attack.Tool, attack.ToolInput)
	forged.ApprovedSHA256 = digest.InputSHA256(attack.Tool, attack.ToolInput,
		digest.Context{Ns: attack.Ns, Cwd: attack.Cwd})

	_, got := post(t, srv, "/execute", forged)
	if got.Decision == policy.DecisionAllow {
		t.Fatalf("the genuine tap was spent on the caller's arguments: %s/%s", got.Decision,
			got.Rule)
	}
	if got.Rule != policy.RuleApprovalUnverified {
		t.Errorf("refused by %q, want the tag's rule %q", got.Rule, policy.RuleApprovalUnverified)
	}
	if _, ran := post(t, srv, "/execute", tap); ran.Rule != policy.RuleApproved {
		t.Fatalf("the genuine call answered %s/%s after the attempt", ran.Decision, ran.Rule)
	}
	if _, again := post(t, srv, "/execute", tap); again.Decision == policy.DecisionAllow {
		t.Fatalf("the genuine tap was spent twice: %s/%s", again.Decision, again.Rule)
	}
}
