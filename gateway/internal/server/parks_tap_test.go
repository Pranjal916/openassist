package server

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"openassist/gateway/internal/attacks"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/plugintest"
	"openassist/gateway/internal/policy"
)

// THE TAP, ITS SINGLE USE, THE SETTLE AND THE CLOSE ("One tap, one call"): the park, not the approval id, is what a tap is for and what it spends.

// A SECOND PRESENTATION OF THE TAP IS REFUSED, and exactly one spent marker is on disk.
func TestASecondPresentationIsRefused(t *testing.T) {
	r := newParkRig(t, "task-leg:run-19")
	id, call := r.parkOne(t, "toolu_s1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	if _, got := p.authorize(t, signedTap(call, "831")); got["decision"] != "allow" {
		t.Fatalf("the first presentation: %v/%v", got["decision"], got["rule"])
	}
	if code, got := p.authorize(t, signedTap(call, "831")); got["decision"] == "allow" {
		t.Errorf("the second presentation answered %d %v/%v, want refused", code, got["decision"], got["rule"])
	}
	if markers, _ := filepath.Glob(filepath.Join(r.auditDir, "parked", "*.spent")); len(markers) != 1 {
		t.Errorf("%d spent markers on disk, want exactly 1", len(markers))
	}
	if !policy.ParkSpent(id) {
		t.Error("the sentinel does not read the park as spent")
	}
}

// SINGLE USE IS ON THE PARK, NOT THE APPROVAL ID ("One tap, one call"): the id is a plain integer the agent can steer, so a re-filed row can land on one
// already spent. The owner's real tap on a different park is not refused because some other park once used that number, and a park's one tap
// is gone whatever number the second presentation carries.
func TestSingleUseIsOnTheParkNotTheApprovalID(t *testing.T) {
	r := newParkRig(t, "task-leg:run-20")
	idA, callA := r.parkOne(t, "toolu_u1", "sam@example.com")
	idB, callB := r.parkOne(t, "toolu_u2", "kim@example.com")
	r.endRun(t)
	pa := r.performerForEnded(t, idA)
	pa.startRoomFor(t)
	if _, got := pa.authorize(t, signedTap(callA, "841")); got["decision"] != "allow" {
		t.Fatalf("park A's tap: %v/%v", got["decision"], got["rule"])
	}
	r.srv.capabilities.Revoke(r.trace)
	pb := r.performerForEnded(t, idB)
	pb.startRoomFor(t)
	if code, got := pb.authorize(t, signedTap(callB, "841")); got["decision"] != "allow" {
		t.Errorf("park B's own tap, whose approval number park A also used, answered %d %v/%v, want allowed", code, got["decision"], got["rule"])
	}
	// And a fresh approval number on A's call gets nothing: A was spent.
	r.srv.capabilities.Revoke(r.trace)
	if code, _ := r.mintPerformFor(t, map[string]any{"park": idA}); code != http.StatusConflict {
		t.Errorf("a mint for the spent park A answered %d, want 409", code)
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

// performerForEnded mints for a run that is already over (the console ended it).
func (r *parkRig) performerForEnded(t *testing.T, parkID string) *performer {
	t.Helper()
	code, got := r.mintPerformFor(t, map[string]any{"park": parkID})
	tok, _ := got["capability"].(string)
	if code != http.StatusOK || tok == "" {
		t.Fatalf("minting the perform capability: %d %v", code, got)
	}
	return &performer{parkRig: r, tok: tok}
}

// A TAP ON A TASK'S TRACE NEEDS AN OPEN PARK ("One tap, one call"): the task's own capability, or the standing bearer, presenting a genuine tag for a call
// nothing parked is not honoured; the call is paused again as any other.
func TestATaskTapNeedsAnOpenPark(t *testing.T) {
	r := newParkRig(t, "task-leg:run-21")
	call := r.draft("toolu_k1", "sam@example.com")
	code, got := r.post(t, signedTap(call, "851"))
	if got["decision"] == "allow" {
		t.Errorf("the task's own capability presenting a tap for a call nothing parked answered %d %v/%v, want it paused again", code, got["decision"], got["rule"])
	}
	// The park exists but is for another span: still no.
	id, parked := r.parkOne(t, "toolu_k2", "kim@example.com")
	wrong := parked
	wrong.SpanID = "toolu_k3"
	if _, got := r.post(t, signedTap(wrong, "852")); got["decision"] == "allow" {
		t.Errorf("a tap for the right call under the wrong span was honoured")
	}
	// Closed: the park is gone and so is the tap's meaning.
	r.endRun(t)
	if !policy.ClosePark(id) {
		t.Fatal("the park was not open to close")
	}
	pc := &performer{parkRig: r, tok: r.tok}
	_ = pc
	if _, got := doJSON(t, r.srv, http.MethodPost, "/authorize", "the-bearer", signedTap(parked, "853")); got["decision"] == "allow" {
		t.Error("a tap on a closed park was honoured under the standing bearer")
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

func TestAStandingBearerTapNeedsAnOpenPark(t *testing.T) {
	r := newParkRig(t, "task-leg:run-22")
	// The sentinel has forgotten the trace (a restart), so the standing bearer may name it, and its tap still needs a park.
	r.srv.capabilities = capability.NewStoreRemembering(policy.TaskGrantTTL)
	r.srv.rooms = newRoomTools(r.srv.capabilities.Minted)
	call := r.draft("toolu_b1", "sam@example.com")
	code, got := doJSON(t, r.srv, http.MethodPost, "/authorize", "the-bearer", signedTap(call, "861"))
	if got["decision"] == "allow" {
		t.Errorf("the standing bearer's tap on a trace with no park answered %d %v/%v, want refused", code, got["decision"], got["rule"])
	}
}

// OFF AFTER THE PARK REFUSES THE TAP ("One tap, one call"): a tool the owner turned off between the night and the morning is refused by its
// posture, which sits ahead of every tap.
func TestOffAfterParkRefusesTheTap(t *testing.T) {
	r := newParkRig(t, "task-leg:run-24")
	id, call := r.parkOne(t, "toolu_f1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	plugintest.GmailMCP().Flip(t, r.policyDir, "create_draft", "off")
	code, got := p.authorize(t, signedTap(call, "881"))
	if got["decision"] == "allow" || got["rule"] != policy.RulePluginOff {
		t.Errorf("a tap on a tool turned off answered %d %v/%v, want refused as off", code, got["decision"], got["rule"])
	}
	if policy.ParkSpent(id) {
		t.Error("the refused tap spent the park")
	}
}

// A PARKED TAP WORKS AFTER A SENTINEL RESTART, AND A SPENT PARK STAYS SPENT: both are on disk, and the mint after a restart needs nothing the
// old process remembered.
func TestAParkedTapWorksAfterASentinelRestart(t *testing.T) {
	r := newParkRig(t, "task-leg:run-25")
	id, call := r.parkOne(t, "toolu_r1", "sam@example.com")
	restart := func() {
		r.srv.capabilities = capability.NewStoreRemembering(policy.TaskGrantTTL)
		r.srv.rooms = newRoomTools(r.srv.capabilities.Minted)
		policy.SetParksDir(r.auditDir)
		policy.ForgetSpentApprovals()
	}
	restart()
	p := r.performerForEnded(t, id)
	p.startRoomFor(t)
	if code, got := p.authorize(t, signedTap(call, "891")); got["decision"] != "allow" {
		t.Fatalf("the tap after a restart answered %d %v/%v, want allowed", code, got["decision"], got["rule"])
	}
	restart()
	if code, _ := r.mintPerformFor(t, map[string]any{"park": id}); code != http.StatusConflict {
		t.Errorf("a mint for a park spent before a restart answered %d, want 409", code)
	}
	r.srv.capabilities.Revoke(r.trace)
}

// signedTapWithScope is signedTap for a tap the owner widened, signed the way core signs a `run` or `mark` tag (the scope is the last field).
func signedTapWithScope(call policy.ToolCall, id, scope string) policy.ToolCall {
	call = signedTap(call, id)
	call.ApprovalScope = scope
	mac := hmac.New(sha256.New, []byte(spendKey))
	mac.Write([]byte(strings.Join([]string{"v2", id, call.TraceID, call.SpanID, call.Tool, "approved", call.ApprovalDecidedAt, call.ApprovedSHA256, scope}, "|")))
	call.ApprovalMAC = hex.EncodeToString(mac.Sum(nil))
	return call
}

// OF ANY NUMBER OF PRESENTATIONS OF ONE TAP, ONE SPENDS ("One tap, one call"): eight arrive together and exactly one is allowed, and one marker is on disk.
func TestOfManyPresentationsOfOneTapOneSpends(t *testing.T) {
	r := newParkRig(t, "task-leg:run-28")
	id, call := r.parkOne(t, "toolu_q1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	tapped := signedTap(call, "901")
	var allowed atomic.Int32
	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			raw, _ := json.Marshal(tapped)
			req := httptest.NewRequest(http.MethodPost, "/authorize", strings.NewReader(string(raw)))
			req.Header.Set("Authorization", "Bearer "+p.tok)
			w := httptest.NewRecorder()
			p.srv.routes().ServeHTTP(w, req)
			var got map[string]any
			_ = json.Unmarshal(w.Body.Bytes(), &got)
			if got["decision"] == "allow" {
				allowed.Add(1)
			}
		}()
	}
	wg.Wait()
	if n := allowed.Load(); n != 1 {
		t.Errorf("%d of 8 simultaneous presentations of one tap were allowed, want exactly 1", n)
	}
}

// A FAILED WRITE OF THE SPENT MARKER IS A FAILED SPEND ("One tap, one call"): the tap is refused and the park stays unspent, so nothing runs on a spend that a
// restart would forget.
func TestAFailedSpentMarkerIsAFailedSpend(t *testing.T) {
	r := newParkRig(t, "task-leg:run-29")
	id, call := r.parkOne(t, "toolu_w1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	dir := filepath.Join(r.auditDir, "parked")
	if err := os.Chmod(dir, 0o500); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(dir, 0o750) })
	code, got := p.authorize(t, signedTap(call, "911"))
	if got["decision"] == "allow" {
		t.Errorf("a tap whose spend could not be written answered %d %v/%v, want refused", code, got["decision"], got["rule"])
	}
	if policy.ParkSpent(id) {
		t.Error("the park reads as spent though the marker was never written")
	}
}

// A TAP ON A MORNING CARD IS ONCE, WHATEVER SCOPE IT WAS SIGNED WITH ("What the card says"): the console refuses `run`, `mark` and `always` on a park, and the
// sentinel writes no grant for one that gets this far, so the tapped call is not allowed again for the rest of anything.
func TestAParkTapWritesNoRunGrant(t *testing.T) {
	r := newParkRig(t, "task-leg:run-31")
	id, call := r.parkOne(t, "toolu_g1", "sam@example.com")
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	if _, got := p.authorize(t, signedTapWithScope(call, "931", "run")); got["decision"] != "allow" {
		t.Fatalf("the tap did not run the call: %v/%v", got["decision"], got["rule"])
	}
	again := call
	again.SpanID = "toolu_g2"
	if code, got := p.authorize(t, again); got["decision"] == "allow" {
		t.Errorf("a run-scoped tap on a morning card allowed the call again: %d %v/%v", code, got["decision"], got["rule"])
	}
	if grants := policy.LiveGrants(); len(grants) != 0 {
		t.Errorf("a park's tap left %d run grants", len(grants))
	}
}

// A PARKED CALL ON AN ALLOW TOOL RUNS ONLY ON ITS TAP ("One tap, one call"). A plugin tool at Allow parks on a rule that depends on the session (rule
// 8); by morning the session is released and the taint has lapsed, so no rule pauses and the chain answers Allow without ever looking at a tap.
// Single use rests on the tap being accepted and spent, so a call under a perform capability that does not spend its tap is refused: the first call
// with no tap, the same tap sent twice, and the agent's own repeats on the one capability inside its two minutes. Every attempt runs with the
// taint forgotten, which is the lapse: nothing but the tap stands between the call and the second send.
func TestAParkedCallOnAnAllowToolSpendsItsTap(t *testing.T) {
	r := newParkRig(t, "task-leg:run-40")
	gmail := plugintest.GmailMCP()
	gmail.Install(t, r.policyDir) // the same bytes as the rig's, so the seals Flip carries forward are the store's
	gmail.Flip(t, r.policyDir, "create_draft", "allow")
	read := policy.ToolCall{TraceID: r.trace, SpanID: "toolu_ar", Ns: "work", Tool: listAccounts, Cwd: r.scratch,
		ToolInput: map[string]any{}, RunnerBoot: roomA}
	if code, got := r.post(t, read); got["decision"] != "allow" {
		t.Fatalf("the run's read answered %d %v/%v", code, got["decision"], got["rule"])
	}
	call := r.draft("toolu_ad", "sam@example.com")
	if code, got := r.post(t, call); got["decision"] != "need_approval" || got["parked"] != true {
		t.Fatalf("setup: a draft on an Allow tool after a read answered %d %v/%v parked=%v, want the pause, parked", code, got["decision"], got["rule"], got["parked"])
	}
	id := ""
	for _, p := range policy.OpenParks() {
		id = p.ID
	}
	p := r.performerFor(t, id)
	p.startRoomFor(t)
	attempt := func(c policy.ToolCall) (int, map[string]any) {
		policy.ForgetTaint() // the session released, the twenty minutes gone
		return p.authorize(t, c)
	}

	// A call that carries no tap does not run, whatever the chain says about the call.
	if code, got := attempt(call); got["decision"] == "allow" || got["exec_ticket"] != nil && got["exec_ticket"] != "" {
		t.Errorf("a perform capability's call with no tap answered %d %v/%v, want refused", code, got["decision"], got["rule"])
	}
	if policy.ParkSpent(id) {
		t.Fatal("a refused call spent the park")
	}
	// The tap spends: the call is allowed once and the park reads as spent; the settle says so, so the card does not read Did not run.
	if code, got := attempt(signedTap(call, "941")); got["decision"] != "allow" || got["exec_ticket"] == "" {
		t.Fatalf("the tap answered %d %v/%v ticket=%v, want the call allowed with its ticket", code, got["decision"], got["rule"], got["exec_ticket"] != "")
	}
	if !policy.ParkSpent(id) {
		t.Error("the allowed call did not spend the park's tap")
	}
	// Sent twice, tapped again with a new number, repeated with fresh spans, repeated with no tap: none runs.
	repeat := call
	repeat.SpanID = "toolu_ad2"
	for what, c := range map[string]policy.ToolCall{"the same tap sent again": signedTap(call, "941"), "a later tap with a new number": signedTap(call, "942"),
		"no tap at all": call, "the same call under a new span": repeat, "a new span with a tap": signedTap(repeat, "943")} {
		code, got := attempt(c)
		if got["decision"] == "allow" || got["exec_ticket"] != nil && got["exec_ticket"] != "" {
			t.Errorf("%s answered %d %v/%v after the park was spent, want refused", what, code, got["decision"], got["rule"])
		}
	}
	if code, got := doJSON(t, p.srv, http.MethodPost, "/parks/settle", "the-bearer", map[string]any{"id": id, "approval_id": "941"}); code != http.StatusOK || got["spent"] != true {
		t.Errorf("settling the run answered %d %v, want spent=true", code, got)
	}
	attacks.Check(t, "rt-59", !t.Failed())
}
