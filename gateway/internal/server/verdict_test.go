package server

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

func askVerdict(t *testing.T, srv *gatewayServer, bearer, body string) (int, verdictResponse) {
	t.Helper()
	r := httptest.NewRequest(http.MethodPost, "/verdict", strings.NewReader(body))
	if bearer != "" {
		r.Header.Set("Authorization", "Bearer "+bearer)
	}
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got verdictResponse
	_ = json.Unmarshal(w.Body.Bytes(), &got)
	return w.Code, got
}

// A MODE'S CARD ASKS WHAT THE SENTINEL WOULD DO, and the asking changes nothing: an ordinary line and an irreversible one are told
// apart, the answer is signed over the call's fingerprint, and no audit row is written for it. No bearer is refused.
func TestVerdictTellsAnOrdinaryLineFromAnIrreversibleOneAndRecordsNothing(t *testing.T) {
	srv, dir, _ := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1, Allow: []string{"Bash(*)"},
		IrreversibleBash: []string{"git push"}, PauseIrreversible: true})
	if code, _ := askVerdict(t, srv, "", `{"tool":"Bash"}`); code != http.StatusUnauthorized {
		t.Errorf("no bearer answered %d, want 401", code)
	}
	before := len(auditRows(t, dir))
	for _, c := range []struct {
		command      string
		irreversible bool
		decision     string
	}{{"ls -la", false, policy.DecisionAllow}, {"git push origin main", true, policy.DecisionNeedApproval}} {
		body := `{"trace_id":"t-verdict","span_id":"s-1","ns":"work","tool":"Bash","tool_input":{"command":"` + c.command + `"}}`
		code, got := askVerdict(t, srv, "the-bearer", body)
		if code != http.StatusOK || got.Irreversible != c.irreversible || got.Decision != c.decision {
			t.Errorf("%s: HTTP %d %+v, want irreversible=%v %s", c.command, code, got, c.irreversible, c.decision)
		}
		v := policy.Preview{Decision: got.Decision, Rule: got.Rule, Irreversible: got.Irreversible}
		if got.MAC == "" || got.MAC != policy.VerdictMAC("t-verdict", "s-1", "Bash", got.Fingerprint, v) {
			t.Errorf("%s: the answer's tag %q is not the guard's over it", c.command, got.MAC)
		}
	}
	if after := len(auditRows(t, dir)); after != before {
		t.Errorf("asking wrote %d audit rows; a verdict records nothing", after-before)
	}
}

// A MODE'S CARD IS THE HELD CALL'S CARD (gate 4, defect 6): an Ask chat's card was the console's own rendering of the arguments, raw JSON
// for a write and no working folder for a shell line, while the same call held in Act showed this gateway's rendering. /verdict answers
// with the very record a hold spools (action, fingerprint, tag), so the console draws both from one rendering.
func TestVerdictCarriesTheCardTheSameCallGetsWhenHeld(t *testing.T) {
	srv, dir, _ := grantsServer(t, &policy.Policy{Version: 1, MaxSubagentDepth: 1, Allow: []string{"Bash(*)"},
		IrreversibleBash: []string{"rm -rf"}, PauseIrreversible: true})
	call := policy.ToolCall{TraceID: "t-held", SpanID: "s-held", Ns: "work", Tool: "Bash", Cwd: "/workspace",
		ToolInput: map[string]any{"command": "rm -rf /workspace/tmp"}}
	body, _ := json.Marshal(call)
	_, got := askVerdict(t, srv, "the-bearer", string(body))
	if len(got.Held) == 0 {
		t.Fatalf("the verdict carries no card for a call the gateway holds: %+v", got)
	}
	if _, decided := post(t, srv, "/authorize", call); decided.Decision != policy.DecisionNeedApproval {
		t.Fatalf("the call was not held: %+v", decided)
	}
	raw, err := os.ReadFile(filepath.Join(dir, "audit", "held", "s-held.json"))
	if err != nil {
		t.Fatalf("the hold spooled no card: %v", err)
	}
	var spooled, answered map[string]any
	_ = json.Unmarshal(raw, &spooled)
	_ = json.Unmarshal(got.Held, &answered)
	delete(spooled, "ts_ms")
	delete(answered, "ts_ms")
	if !reflect.DeepEqual(spooled, answered) {
		t.Errorf("the mode's card is not the held call's:\n held   %v\n answer %v", spooled, answered)
	}
	if !strings.Contains(fmt.Sprint(answered["action"]), "rm -rf /workspace/tmp") || answered["preview_mac"] == "" {
		t.Errorf("the card names no command or carries no tag: %v", answered)
	}
}
