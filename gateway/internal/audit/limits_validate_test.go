package audit

import (
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// A ceiling that does not clear the three reserved keys, or a depth that is not positive,
// stops the auditor from opening and names the policy key; a zero Limits is never a default.
func TestLimitsThatCannotRunTheQueuesRefuseAndNameTheKey(t *testing.T) {
	cases := []struct {
		l   Limits
		key string
	}{
		{Limits{}, "max_live_caller_keys"},
		{Limits{MaxLiveCallerKeys: BaseReservedKeys, PerCallerQueueDepth: 4}, "max_live_caller_keys"},
		{Limits{MaxLiveCallerKeys: 64}, "per_caller_queue_depth"},
	}
	for _, c := range cases {
		_, err := NewAuditor(t.TempDir(), c.l)
		if err == nil || !strings.Contains(err.Error(), c.key) {
			t.Errorf("NewAuditor(%+v) = %v, want a refusal naming %s", c.l, err, c.key)
		}
	}
}

// Key format: hashed, prefixed, never the raw trace.
func TestTheRootKeyIsHashedAndPrefixed(t *testing.T) {
	k := CallerKeyForRoot("a-root-trace")
	if !strings.HasPrefix(k, "cap:") || strings.Contains(k, "a-root-trace") {
		t.Errorf("key %q is not a hashed cap: key", k)
	}
	if k == CallerKeyForRoot("another-root") {
		t.Error("two roots hashed to one key")
	}
}

// The reserved keys are the three fixed ones plus one standing-bearer key per socket caller the
// hop table names. A ceiling that does not clear ALL of them refuses and names the key.
func TestTheReservedKeysIncludeOneBearerKeyPerSocketCaller(t *testing.T) {
	callers := []string{"agent", "console", "vault", "sentinel"}
	l := Limits{MaxLiveCallerKeys: 7, PerCallerQueueDepth: 4, Callers: callers}
	err := l.Validate()
	if err == nil || !strings.Contains(err.Error(), "max_live_caller_keys") ||
		!strings.Contains(err.Error(), "7 reserved") {
		t.Errorf("a ceiling of 7 under 7 reserved keys: got %v, want a refusal naming max_live_caller_keys", err)
	}
	l.MaxLiveCallerKeys = 8
	if err := l.Validate(); err != nil {
		t.Errorf("a ceiling of 8 over 7 reserved keys refused: %v", err)
	}
	if got := CallerForBearer(""); got != CallerTrustedBearer {
		t.Errorf("no socket caller: key %q, want %q", got, CallerTrustedBearer)
	}
	dup := Limits{MaxLiveCallerKeys: 64, PerCallerQueueDepth: 4, Callers: []string{"agent", "agent"}}
	if err := dup.Validate(); err == nil || !strings.Contains(err.Error(), "agent") {
		t.Errorf("a repeated caller name: got %v, want a refusal naming it", err)
	}
	bad := Limits{MaxLiveCallerKeys: 64, PerCallerQueueDepth: 4, Callers: []string{""}}
	if err := bad.Validate(); err == nil {
		t.Error("an empty caller name was accepted")
	}
}

// Every named socket caller gets a reserved queue of its own at start, so one caller's backlog
// refuses only that caller.
func TestOneSocketCallerFloodingDoesNotStarveAnother(t *testing.T) {
	lim := Limits{MaxLiveCallerKeys: 8, PerCallerQueueDepth: 2, Callers: []string{"agent", "console"}}
	a, _, releaseAll := stallingAuditorWith(t, lim, CallerInternal)
	shortenRecordDeadline(a)
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed}
	call := policy.ToolCall{Ns: "work", Tool: "Read"}

	fillQueue(t, a, CallerForBearer("agent"))
	if err := a.RecordAs(CallerForBearer("agent"), call, decision, 1); err != ErrAuditBacklog {
		t.Errorf("the flooding caller: got %v, want ErrAuditBacklog", err)
	}
	settleRecordDeadline(a) // the refusal is asserted; console's row now waits on the writer, not on a clock
	done := make(chan error, 1)
	go func() { done <- a.RecordAs(CallerForBearer("console"), call, decision, 1) }()
	if !queuedWithin(t, a, CallerForBearer("console"), a.recordDeadline/2) {
		t.Fatal("console's row did not queue on its own key while agent's queue was full")
	}
	releaseAll()
	if err := <-done; err != nil {
		t.Errorf("console's row after the sink resumed: %v", err)
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, k := range []string{"bearer:agent", "bearer:console"} {
		if cq, ok := a.callers[k]; !ok || !cq.reserved {
			t.Errorf("%s is not a reserved queue", k)
		}
	}
}

// A service called "trusted" would derive bearer:trusted and share the TCP queue; refused by name.
func TestACallerWhoseKeyIsAFixedReservedKeyIsRefused(t *testing.T) {
	for _, name := range []string{"trusted"} {
		l := Limits{MaxLiveCallerKeys: 64, PerCallerQueueDepth: 4, Callers: []string{"agent", name}}
		err := l.Validate()
		if err == nil || !strings.Contains(err.Error(), `"`+name+`"`) {
			t.Errorf("caller %q: got %v, want a refusal naming it", name, err)
		}
		if _, err := NewAuditor(t.TempDir(), l); err == nil {
			t.Errorf("an auditor opened with caller %q", name)
		}
	}
}
