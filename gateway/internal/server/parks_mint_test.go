package server

import (
	"net/http"
	"openassist/gateway/internal/attacks"
	"os"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// RUNNING ONE PARKED CALL, THE MINT (docs/specs/park-resume.md, "One tap, one call"): the tap on a morning card mints a perform capability, from the park's own file.

// endRun is the console ending the run's capability when the run settles, as it does through /turns/end.
func (r *taskRig) endRun(t *testing.T) {
	t.Helper()
	if code, got := doJSON(t, r.srv, http.MethodPost, "/turns/end", "the-bearer", v1.TurnEndRequest{TraceID: r.trace}); code != http.StatusOK {
		t.Fatalf("ending the run: %d %v", code, got)
	}
}

// parkOne is a draft the run parks, and the park's id.
func (r *parkRig) parkOne(t *testing.T, span, to string) (string, policy.ToolCall) {
	t.Helper()
	call := r.draft(span, to)
	if _, got := r.post(t, call); got["parked"] != true {
		t.Fatalf("the draft %s answered %v/%v, want parked", span, got["decision"], got["rule"])
	}
	for _, p := range policy.OpenParks() {
		if p.Span == span {
			return p.ID, call
		}
	}
	t.Fatalf("no park was filed for %s", span)
	return "", call
}

// mintPerformFor is the console's mint after the owner's tap.
func (r *parkRig) mintPerformFor(t *testing.T, body map[string]any) (int, map[string]any) {
	t.Helper()
	return doJSON(t, r.srv, http.MethodPost, "/turns/begin", "the-bearer", body)
}

// performer is a perform capability the console pushed to the agent for one park, with the room started.
type performer struct {
	*parkRig
	tok string
}

func (r *parkRig) performerFor(t *testing.T, parkID string) *performer {
	t.Helper()
	r.endRun(t)
	code, got := r.mintPerformFor(t, map[string]any{"park": parkID})
	tok, _ := got["capability"].(string)
	if code != http.StatusOK || tok == "" {
		t.Fatalf("minting the perform capability: %d %v", code, got)
	}
	return &performer{parkRig: r, tok: tok}
}

func (p *performer) startRoomFor(t *testing.T) {
	t.Helper()
	p.startRoom(t, p.trace, p.tok, "gmail-mcp", "create_draft")
}

func (p *performer) authorize(t *testing.T, c policy.ToolCall) (int, map[string]any) {
	t.Helper()
	return doJSON(t, p.srv, http.MethodPost, "/authorize", p.tok, c)
}

// A PERFORM MINT TAKES EVERYTHING FROM THE FILE ("One tap, one call"): the trace, the task and the call's fingerprint are the park's own, and a body that
// tries to supply or change any of them is refused, as is an id nobody filed.
func TestAParkMintTakesEverythingFromTheFile(t *testing.T) {
	r := newParkRig(t, "task-leg:run-10")
	id, call := r.parkOne(t, "toolu_m1", "sam@example.com")
	r.endRun(t)

	for what, body := range map[string]map[string]any{
		"a trace of its own":  {"park": id, "trace_id": "task-leg:other"},
		"a task":              {"park": id, "task": "quiet"},
		"a job":               {"park": id, "job": "verify-chain"},
		"a scope":             {"park": id, "scope": "anything"},
		"a lineage":           {"park": id, "parent_trace_id": "p", "parent_span_id": "s", "depth": 1},
		"a ttl":               {"park": id, "ttl_s": 3600},
		"words, a session":    {"park": id, "owner_text": "send it", "session_id": "chat-1"},
		"an id nobody filed":  {"park": "park-00000000000000000000"},
		"the span for an id":  {"park": "toolu_m1"},
		"a path for an id":    {"park": "../../etc/passwd"},
		"an empty-looking id": {"park": " "},
	} {
		if code, got := r.mintPerformFor(t, body); code == http.StatusOK || got["capability"] != nil {
			t.Errorf("a mint with %s answered %d %v, want it refused", what, code, got)
		}
	}
	if r.srv.capabilities.HoldsLive("task-leg:other") || r.srv.capabilities.Known("task-leg:other") {
		t.Error("a refused mint left a capability behind")
	}

	// The mint that is right: the trace in the body is the file's own or absent.
	code, got := r.mintPerformFor(t, map[string]any{"park": id, "trace_id": "task-leg:run-10"})
	tok, _ := got["capability"].(string)
	if code != http.StatusOK || tok == "" {
		t.Fatalf("the right mint answered %d %v", code, got)
	}
	g, live := r.srv.capabilities.Grant(tok, r.srv.turnGrace)
	wantOnly := policy.Fingerprint(call)
	if !live || g.Principal != "task:nightly" || g.Kind != "perform" || g.Only != wantOnly {
		t.Errorf("the perform capability holds %+v, want task:nightly confined to %s", g, wantOnly)
	}
	if exp, _ := got["expires_ms"].(float64); exp <= 0 || time.UnixMilli(int64(exp)).Sub(time.Now()) > PerformTTL+5*time.Second {
		t.Errorf("the perform capability expires at %v, want within %v", got["expires_ms"], PerformTTL)
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

// THE MINT COMES BEFORE THE DECISION AND REFUSES WHILE THE RUN IS LIVE ("One tap, one call"): a /turns/begin replaces a live capability, so a tap during a live run
// would cut that run's. A second mint while one perform capability lives is refused too.
func TestAParkMintIsRefusedWhileTheRunIsLive(t *testing.T) {
	r := newParkRig(t, "task-leg:run-11")
	id, _ := r.parkOne(t, "toolu_l1", "sam@example.com")
	code, got := r.mintPerformFor(t, map[string]any{"park": id})
	if code != http.StatusConflict || got["capability"] != nil {
		t.Fatalf("a mint during the live run answered %d %v, want 409", code, got)
	}
	// The run's own capability is untouched by the refusal.
	if c, out := r.post(t, r.draft("toolu_l2", "kim@example.com")); c != http.StatusOK || out["parked"] != true {
		t.Errorf("the run's own capability was cut by a refused mint: %d %v", c, out)
	}
	r.endRun(t)
	if code, got := r.mintPerformFor(t, map[string]any{"park": id}); code != http.StatusOK {
		t.Fatalf("a mint after the run ended answered %d %v", code, got)
	}
	if code, got := r.mintPerformFor(t, map[string]any{"park": id}); code != http.StatusConflict {
		t.Errorf("a second mint while the first lives answered %d %v, want 409", code, got)
	}
}

// NO TERMS, NO MINT ("One tap, one call"): a task the owner removed has nothing for the tap to run as.
func TestAParkMintIsRefusedWithNoTerms(t *testing.T) {
	r := newParkRig(t, "task-leg:run-12")
	id, _ := r.parkOne(t, "toolu_t1", "sam@example.com")
	r.endRun(t)
	if err := os.WriteFile(r.srv.currentPolicy().TaskTerms.Path, []byte(`{"tasks":[]}`), 0o600); err != nil {
		t.Fatal(err)
	}
	policy.ForgetTaskTermsForTest()
	code, got := r.mintPerformFor(t, map[string]any{"park": id})
	if code != http.StatusConflict || got["capability"] != nil {
		t.Errorf("a mint for a task with no terms answered %d %v, want 409 and no capability", code, got)
	}
}

// THE WORDS OF A REFUSED MINT ARE TRUE: a run that parks two steps has the first step's perform capability live when the second card is
// tapped within seconds, and that is not "the run is still going" (it ended hours ago); a task whose terms cannot be read is still there, and the owner
// is not told it was removed. The console maps the needles below to its words (`core/security/turn.py::_PERFORM_WORDS`).
func TestARefusedMintSaysWhatIsTrue(t *testing.T) {
	refusal := func(t *testing.T, r *parkRig, id string) string {
		t.Helper()
		code, got := r.mintPerformFor(t, map[string]any{"park": id})
		why, _ := got["error"].(string)
		if code != http.StatusConflict || got["capability"] != nil || why == "" {
			t.Fatalf("the mint answered %d %v, want a 409 and a reason", code, got)
		}
		return why
	}
	t.Run("a second step tapped while the first is being run", func(t *testing.T) {
		r := newParkRig(t, "task-leg:run-41")
		first, _ := r.parkOne(t, "toolu_w1", "sam@example.com")
		second, _ := r.parkOne(t, "toolu_w2", "kim@example.com")
		if why := refusal(t, r, first); !strings.Contains(why, "still going") {
			t.Errorf("a tap on a run that is live says %q, want the run is still going", why)
		}
		r.endRun(t)
		r.performerForEnded(t, first)
		why := refusal(t, r, second)
		if !strings.Contains(why, "another step") || strings.Contains(why, "still going") {
			t.Errorf("the second card tapped while the first is run says %q, want another step is being run and not that the run is going", why)
		}
	})
	t.Run("terms that cannot be read are not a removed task", func(t *testing.T) {
		for what, terms := range map[string]string{
			"an entry that cannot load": `{"tasks":[{"name":"nightly","instructions":"x","pre_allows":[{"send":true}]}]}`,
			"a file that is not JSON":   `not json at all`,
			"a file that is an array":   `["nightly"]`,
		} {
			r := newParkRig(t, "task-leg:run-42")
			id, _ := r.parkOne(t, "toolu_u1", "sam@example.com")
			r.endRun(t)
			if err := os.WriteFile(r.srv.currentPolicy().TaskTerms.Path, []byte(terms), 0o600); err != nil {
				t.Fatal(err)
			}
			policy.ForgetTaskTermsForTest()
			if why := refusal(t, r, id); !strings.Contains(why, "terms can no longer be read") || strings.Contains(why, "removed") {
				t.Errorf("%s: the refusal says %q, want that the terms cannot be read and not that the task was removed", what, why)
			}
		}
	})
	t.Run("a task the terms no longer name was removed", func(t *testing.T) {
		r := newParkRig(t, "task-leg:run-43")
		id, _ := r.parkOne(t, "toolu_v1", "sam@example.com")
		r.endRun(t)
		if err := os.WriteFile(r.srv.currentPolicy().TaskTerms.Path, []byte(`{"tasks":[]}`), 0o600); err != nil {
			t.Fatal(err)
		}
		policy.ForgetTaskTermsForTest()
		if why := refusal(t, r, id); !strings.Contains(why, "task was removed") {
			t.Errorf("a removed task says %q", why)
		}
	})
}

// A PARK THAT NAMES NO CALL IS NOT FILED, so a mint can never be confined to nothing.
func TestAParkMintWithNoDigestIsAnError(t *testing.T) {
	r := newParkRig(t, "task-leg:run-13")
	if _, err := policy.FilePark(policy.Park{Task: "nightly", Trace: r.trace, Span: "s", Tool: createDraft}); err == nil {
		t.Error("a park with no fingerprint was filed")
	}
	if n := len(policy.OpenParks()); n != 0 {
		t.Errorf("%d parks are open after a refused filing", n)
	}
}

// A TASK'S OCCURRENCE CANNOT BE RESUMED ("One tap, one call"): a mint of a task-leg: trace that names no task is a stray, and the store would have re-minted it as
// svc:trusted with an empty scope. It is refused, a live run's capability is not replaced by one, and naming the task still mints.
func TestATaskLegWithoutItsTaskMintsNothing(t *testing.T) {
	r := newParkRig(t, "task-leg:run-27")
	for what, body := range map[string]v1.TurnBeginRequest{
		"no task":      {TraceID: "task-leg:stray"},
		"a job":        {TraceID: "task-leg:stray", Job: "verify-chain"},
		"the live run": {TraceID: r.trace},
	} {
		if code, got := doJSON(t, r.srv, http.MethodPost, "/turns/begin", "the-bearer", body); code != http.StatusConflict || got["capability"] != nil {
			t.Errorf("a mint of a task-leg trace with %s answered %d %v, want 409", what, code, got)
		}
	}
	if g, live := r.srv.capabilities.Grant(r.tok, r.srv.turnGrace); !live || g.Principal != "task:nightly" {
		t.Errorf("a refused mint disturbed the live run's capability: %+v live=%v", g, live)
	}
	if code, got := beginTask(t, r.srv, v1.TurnBeginRequest{TraceID: "task-leg:fresh", Task: "nightly"}); code != http.StatusOK || got["capability"] == nil {
		t.Errorf("naming the task did not mint: %d %v", code, got)
	}
}
