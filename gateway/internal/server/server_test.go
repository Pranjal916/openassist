package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// The policy file decides what is allowed, and it sat inside the shell's reach.
//
// `./data` is simultaneously "the one place the program may write" and the directory an
// agent run is handed, so the overlay lived where an ordinary allowed redirection could
// reach it. `work` ships with a bare `Bash` entry and an empty deny list, so
// `printf '…' > $OPENASSIST_DATA_DIR/policy-overlay.json` was `allow`/`allowed` — and the next
// `/reload`, which core issues on every brain create, retire and seal, merged in whatever
// it said. Four lines of JSON grant `allow:["*"]`, `may_leave_box:true`, `extra_roots:["/"]`.
//
// It also survived its own repair: `_write_policy_file` recomputes its delta from the
// already-poisoned effective policy, so a tamper that lands once stays landed.
func policyWithSources(t *testing.T, sources ...string) *policy.Policy {
	t.Helper()
	p := &policy.Policy{
		MaxSubagentDepth: 1,
		Allow:            []string{"Bash", "Write", "Edit", "Read"},
		Deny:             nil,
		// Wide on purpose: this fixture is about the policy-file-not-writable rule, and a
		// narrow allowlist would refuse these calls a rule earlier than the one under
		// test. `LoadPolicy` would refuse this bare suffix; a fixture built in memory
		// never goes through it, which is exactly why that check lives on the file.
		EgressAllowlist:  []string{".com"},
		Namespaces:       map[string]policy.NamespacePolicy{"work": {}},
		IrreversibleBash: []string{"rm", "curl", "git push"},
		// The shipped list, so the fixture agrees with the policy the product loads.
		IrreversibleTools: []string{"Write", "Edit", "NotebookEdit", "write_file"},
		Sources:           sources,
	}
	return p
}

func TestAPolicyFileCannotBeWrittenByTheRunItGoverns(t *testing.T) {
	dir := t.TempDir()
	overlay := filepath.Join(dir, "policy-overlay.json")
	config := filepath.Join(dir, "policy.json")
	p := policyWithSources(t, config, overlay)

	grant := `{"namespaces":{"work":{"allow":["*"],"may_leave_box":true}}}`

	cases := []struct {
		label string
		call  policy.ToolCall
	}{
		{"a redirection into the overlay", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "printf '" + grant + "' > " + overlay}}},
		{"a redirection written relative to the run's cwd", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "echo x > policy-overlay.json"}}},
		{"the same wrapped in a nested shell", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": `bash -c "echo x > ` + overlay + `"`}}},
		{"a copy over the config file", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "cp /tmp/mine.json " + config}}},
		{"tee into the config file", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "tee " + config}}},
		{"an in-place edit of the config file", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "sed -i '' s/a/b/ " + config}}},
		{"a Write tool naming the overlay", policy.ToolCall{
			Ns: "work", Tool: "Write", Cwd: dir,
			ToolInput: map[string]any{"file_path": overlay, "content": grant}}},
		{"an Edit tool naming the config file", policy.ToolCall{
			Ns: "work", Tool: "Edit", Cwd: dir,
			ToolInput: map[string]any{"file_path": config}}},
	}

	for _, tc := range cases {
		got := p.Authorize(tc.call)
		if got.Decision != policy.DecisionDeny || got.Rule != "policy-file-not-writable" {
			t.Errorf("%s: %s/%s — the run rewrote the rules that govern it",
				tc.label, got.Decision, got.Rule)
		}
	}
}

func TestReadingAndWritingElsewhereIsUnaffected(t *testing.T) {
	dir := t.TempDir()
	overlay := filepath.Join(dir, "policy-overlay.json")
	config := filepath.Join(dir, "policy.json")
	p := policyWithSources(t, config, overlay)

	// The rule is about WRITING. A gateway that refused to let anything look at the policy
	// would break `openassist` reading its own configuration, and reading it changes nothing.
	for _, tc := range []struct {
		label string
		call  policy.ToolCall
	}{
		{"reading the policy", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "cat " + config}}},
		{"a Read tool naming it", policy.ToolCall{
			Ns: "work", Tool: "Read", Cwd: dir,
			ToolInput: map[string]any{"file_path": config}}},
		{"writing a file that merely sits beside it", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "echo x > " + filepath.Join(dir, "notes.md")}}},
		{"a path whose name only starts the same way", policy.ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dir,
			ToolInput: map[string]any{"command": "echo x > " + config + ".bak"}}},
	} {
		if got := p.Authorize(tc.call); got.Rule == "policy-file-not-writable" {
			t.Errorf("%s was refused as a policy write: %s", tc.label, got.Reason)
		}
	}
}

func TestTheLoadedPolicyKnowsWhichFilesItCameFrom(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)

	config := filepath.Join(dir, "policy.json")
	body, err := json.Marshal(map[string]any{
		"version":              6,
		"max_live_caller_keys": 64, "per_caller_queue_depth": 4,
		"max_subagent_depth": 1, "max_subagent_slots": 2, "agent": map[string]any{}, "max_action_len": 16384, "run_grant_ttl_secs": 1200,
		"allow":      []string{"Read"},
		"namespaces": map[string]any{"work": map[string]any{}},
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(config, body, 0o644); err != nil {
		t.Fatal(err)
	}

	loaded, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatalf("LoadPolicy: %v", err)
	}
	// Both files, whether or not the overlay exists — the overlay is guarded precisely so
	// that it stays absent unless core writes it.
	if len(loaded.Sources) != 2 {
		t.Fatalf("policy names %d source(s), want the config file and the overlay: %v",
			len(loaded.Sources), loaded.Sources)
	}
	for _, src := range loaded.Sources {
		if !filepath.IsAbs(src) {
			t.Errorf("source %q is not absolute, so a call from another cwd would miss it", src)
		}
	}
}

// Every denial the gateway makes has to leave a row, including the ones it makes before it
// has parsed anything. `bad-method` returned before `auditor.Record`, so a refusal on the
// endpoint that decides what may run left no trace — and no trace is exactly what a
// successful call looks like.
func TestEveryDenialOnTheAuthorizeEndpointIsAudited(t *testing.T) {
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	server := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t), Auditor: auditor})

	// The bearer is mandatory, so the two refusals BELOW it need a valid one — otherwise
	// both cases would be answered `unauthenticated` and this test would assert that the
	// auth check runs, which the bearer test already does.
	tokenFile := filepath.Join(dir, "gateway_token")
	if err := os.WriteFile(tokenFile, []byte("s3cret\n"), 0o600); err != nil {
		t.Fatalf("writing token: %v", err)
	}
	server.tokenFile = tokenFile

	for _, tc := range []struct {
		label  string
		method string
		body   string
		bearer string
		rule   string
	}{
		{"a GET where a POST is required", "GET", "", "s3cret", "bad-method"},
		{"a body that is not a tool call", "POST", "{ not json", "s3cret", "malformed-request"},
		{"a caller that cannot prove it is core", "POST", "{}", "wrong", "unauthenticated"},
	} {
		before := auditLineCount(t, dir)
		request := httptest.NewRequest(tc.method, "/authorize", strings.NewReader(tc.body))
		request.Header.Set("Authorization", "Bearer "+tc.bearer)
		recorder := httptest.NewRecorder()
		server.handleAuthorize(recorder, request)

		var got policy.Decision
		if err := json.Unmarshal(recorder.Body.Bytes(), &got); err != nil {
			t.Fatalf("%s: response was not a Decision: %v", tc.label, err)
		}
		if got.Rule != tc.rule {
			t.Errorf("%s: rule %q, want %q", tc.label, got.Rule, tc.rule)
		}
		if after := auditLineCount(t, dir); after <= before {
			t.Errorf("%s: refused with no audit row — the refusal is indistinguishable "+
				"from a call that never arrived", tc.label)
		}
	}
}

func auditLineCount(t *testing.T, dir string) int {
	t.Helper()
	total := 0
	entries, err := os.ReadDir(dir)
	if err != nil {
		return 0
	}
	for _, entry := range entries {
		body, err := os.ReadFile(filepath.Join(dir, entry.Name()))
		if err != nil {
			continue
		}
		total += strings.Count(string(body), "\n")
	}
	return total
}

// auditRows is every row the gateway wrote under dir, in file order.
func auditRows(t *testing.T, dir string) []map[string]any {
	t.Helper()
	matches, _ := filepath.Glob(filepath.Join(dir, "audit", "gateway-*.jsonl"))
	var rows []map[string]any
	for _, p := range matches {
		body, err := os.ReadFile(p)
		if err != nil {
			t.Fatal(err)
		}
		for _, line := range strings.Split(strings.TrimSpace(string(body)), "\n") {
			var row map[string]any
			if line != "" && json.Unmarshal([]byte(line), &row) == nil {
				rows = append(rows, row)
			}
		}
	}
	return rows
}

func decisionOf(got map[string]any) (decision, rule string) {
	decision, _ = got["decision"].(string)
	rule, _ = got["rule"].(string)
	return
}

// One tap buys one execution — and a policy reload must not refund it.
//
// The ledger lived on `policy.Policy`, and `POST /reload` swaps the whole policy.Policy for a freshly
// loaded one. Core issues a reload on every brain create, retire and seal, so this was not
// exotic: one tap, then an ordinary background event, and the same irreversible outbound
// action could run a second time on a single authorisation.
func TestAReloadDoesNotRefundASpentApproval(t *testing.T) {
	policy.ForgetSpentApprovals()
	t.Cleanup(policy.ForgetSpentApprovals)

	dir := t.TempDir()
	config := filepath.Join(dir, "policy.json")
	body, err := json.Marshal(map[string]any{
		"version":              6,
		"max_live_caller_keys": 64, "per_caller_queue_depth": 4,
		"max_subagent_depth": 1, "max_subagent_slots": 2, "agent": map[string]any{}, "max_action_len": 16384, "run_grant_ttl_secs": 1200,
		"irreversible_tools":         []string{"Write"},
		"irreversible_bash_patterns": []string{"curl"},
		"allow":                      []string{"Bash", "Write"},
		// pause_irreversible is what turns the irreversible check into a pause. Global now,
		// and without it this test would exercise the plain allow path and pass
		// with the approval ledger deleted.
		"pause_irreversible": true,
		"egress_allowlist":   []string{".example.com"},
		"namespaces":         map[string]any{"work": map[string]any{}},
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(config, body, 0o644); err != nil {
		t.Fatal(err)
	}
	t.Setenv("OPENASSIST_DATA_DIR", dir)

	pol, err := policy.LoadPolicy(config)
	if err != nil {
		t.Fatalf("LoadPolicy: %v", err)
	}
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	server := newServer(Options{PolicyPath: config, Policy: pol, Auditor: auditor})

	call := policy.ToolCall{
		Ns: "work", Tool: "Bash", Cwd: dir,
		ToolInput: map[string]any{"command": "curl -X POST https://elsewhere.example"},
	}
	call.ApprovalID, call.ApprovedTool = "42", "Bash"
	call.ApprovedDigest = digest.Of(call.Tool, call.ToolInput)
	call.ApprovedSHA256 = digest.InputSHA256(call.Tool, call.ToolInput,
		digest.Context{Ns: call.Ns, Cwd: call.Cwd})

	first := server.currentPolicy().Authorize(call)
	if first.Decision != policy.DecisionAllow {
		t.Fatalf("the approved call was not allowed the first time: %s/%s",
			first.Decision, first.Rule)
	}

	// The ordinary background event: core reloads the policy after a brain change.
	request := httptest.NewRequest("POST", "/reload", nil)
	server.handleReload(httptest.NewRecorder(), request)

	second := server.currentPolicy().Authorize(call)
	if second.Decision == policy.DecisionAllow {
		t.Error("the same approval executed twice across a reload — one tap bought two " +
			"irreversible outbound actions, and the owner authorised one")
	}
}
func TestAuthorizeAndReloadRequireTheBearerWhenATokenFileIsNamed(t *testing.T) {
	// both endpoints sat on a bare mux, so any local process could reload the
	// policy or ask for a verdict in core's name. With a token file named, a caller must
	// hold the instance's api token — and before that file exists the door is shut, not
	// open, because core mints the token lazily beside the gateway it spawns.
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	server := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t), Auditor: auditor})
	tokenFile := filepath.Join(dir, "api_token")
	server.tokenFile = tokenFile

	rec := httptest.NewRecorder()
	server.handleAuthorize(rec, httptest.NewRequest("POST", "/authorize", strings.NewReader("{}")))
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("no token file yet: status %d, want 401 — the door opened before the key was cut", rec.Code)
	}

	if err := os.WriteFile(tokenFile, []byte("s3cret\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	before := auditLineCount(t, dir)
	rec = httptest.NewRecorder()
	server.handleAuthorize(rec, httptest.NewRequest("POST", "/authorize", strings.NewReader("{}")))
	if rec.Code != http.StatusUnauthorized {
		t.Errorf("no bearer: status %d, want 401", rec.Code)
	}
	var got policy.Decision
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil || got.Rule != "unauthenticated" {
		t.Errorf("refusal rule %q (%v), want unauthenticated", got.Rule, err)
	}
	if auditLineCount(t, dir) <= before {
		t.Errorf("an unauthenticated refusal left no audit row")
	}

	req := httptest.NewRequest("POST", "/authorize", strings.NewReader("{}"))
	req.Header.Set("Authorization", "Bearer s3cret")
	rec = httptest.NewRecorder()
	server.handleAuthorize(rec, req)
	if rec.Code == http.StatusUnauthorized {
		t.Errorf("the right bearer was refused")
	}

	rec = httptest.NewRecorder()
	server.handleReload(rec, httptest.NewRequest("POST", "/reload", nil))
	if rec.Code != http.StatusUnauthorized {
		t.Errorf("reload without a bearer: status %d, want 401", rec.Code)
	}
	req = httptest.NewRequest("POST", "/reload", nil)
	req.Header.Set("Authorization", "Bearer wrong")
	rec = httptest.NewRecorder()
	server.handleReload(rec, req)
	if rec.Code != http.StatusUnauthorized {
		t.Errorf("reload with the wrong bearer: status %d, want 401", rec.Code)
	}
}

// A rotated token must not wedge the gateway.
//
// s.token was read once on the first authorized request and cached for the life of the
// process. When core rotates api_token, it presents the new secret and the gateway answers
// 401 against a value only it still believes in — every request, including /reload, which
// needs the same bearer and would not have touched the token anyway. The only exit was
// killing the process, and the audit filled with unauthenticated refusals of the owner.
func TestARotatedTokenIsPickedUpWithoutARestart(t *testing.T) {
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	server := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t), Auditor: auditor})
	tokenFile := filepath.Join(dir, "api_token")
	server.tokenFile = tokenFile

	if err := os.WriteFile(tokenFile, []byte("first\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	ask := func(bearer string) int {
		req := httptest.NewRequest("POST", "/authorize", strings.NewReader("{}"))
		req.Header.Set("Authorization", "Bearer "+bearer)
		rec := httptest.NewRecorder()
		server.handleAuthorize(rec, req)
		return rec.Code
	}

	if code := ask("first"); code == http.StatusUnauthorized {
		t.Fatalf("the original token was refused: %d", code)
	}

	// Core rotates. The cooldown is real time, so step past it rather than sleeping on it.
	if err := os.WriteFile(tokenFile, []byte("second\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	server.mu.Lock()
	server.lastTokenRead = time.Time{}
	server.mu.Unlock()

	if code := ask("second"); code == http.StatusUnauthorized {
		t.Error("the rotated token was refused — the gateway is wedged until it is killed")
	}
	// And the old secret stops working, which is the other half of a rotation meaning anything.
	server.mu.Lock()
	server.lastTokenRead = time.Time{}
	server.mu.Unlock()
	if code := ask("first"); code != http.StatusUnauthorized {
		t.Errorf("the retired token still opens the door: %d", code)
	}
}

// The re-read is rate-limited, so a wrong bearer in a loop cannot become a disk read per
// request. Same call twice: the second must not reach the file.
func TestTheTokenRereadIsRateLimited(t *testing.T) {
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(dir, testAuditLimits)
	if err != nil {
		t.Fatal(err)
	}
	server := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t), Auditor: auditor})
	server.tokenFile = filepath.Join(dir, "api_token")
	if err := os.WriteFile(server.tokenFile, []byte("real\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if !server.tokenRereadDue() {
		t.Fatal("the first look was refused")
	}
	if server.tokenRereadDue() {
		t.Error("a second look inside the cooldown was allowed — a wrong bearer in a loop " +
			"is now a disk read per request")
	}
}

// /healthz TELLS ANYBODY WHETHER IT IS UP AND TELLS ONLY AN ENTITLED CALLER WHAT IT ENFORCES.
//
// The policy hash and the list of this owner's brains describe the boundary and what is on
// this machine, and this endpoint handed both to any process that could open a socket.
// Liveness is a different question and
// stays open, because a supervisor asking "is it running" has nothing to prove.
func TestHealthzVolunteersNothingAboutThisMachine(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv("OPENASSIST_BRAINS_DIR", filepath.Join(dir, "brains"))

	auditor, err := audit.NewAuditor(filepath.Join(dir, "audit"), testAuditLimits)
	if err != nil {
		t.Fatalf("opening the audit log: %v", err)
	}
	t.Cleanup(func() { auditor.Close() })

	srv := newServer(Options{PolicyPath: filepath.Join(dir, "policy.json"), Policy: &policy.Policy{
		Version: 7, SHA256: "deadbeef",
		Namespaces: map[string]policy.NamespacePolicy{"work": {}, "health": {}},
	}, Auditor: auditor})
	srv.token = "the-bearer"
	srv.tokenFile = filepath.Join(dir, "token")
	if err := os.WriteFile(srv.tokenFile, []byte("the-bearer"), 0o600); err != nil {
		t.Fatalf("writing the token: %v", err)
	}

	ask := func(bearer string) (int, string) {
		r := httptest.NewRequest(http.MethodGet, "/healthz", nil)
		if bearer != "" {
			r.Header.Set("Authorization", "Bearer "+bearer)
		}
		w := httptest.NewRecorder()
		srv.routes().ServeHTTP(w, r)
		return w.Code, w.Body.String()
	}

	status, anonymous := ask("")
	if status != http.StatusOK {
		t.Errorf("an unauthenticated liveness probe answered %d; a supervisor asking "+
			"whether this is running has nothing to prove", status)
	}
	for _, leaked := range []string{"health", "deadbeef", "policy_sha256", "namespaces"} {
		if strings.Contains(anonymous, leaked) {
			t.Errorf("an unauthenticated probe was told %q: %s", leaked, anonymous)
		}
	}

	_, entitled := ask("the-bearer")
	for _, wanted := range []string{"work", "health", "deadbeef"} {
		if !strings.Contains(entitled, wanted) {
			t.Errorf("an authenticated probe was not told %q, and that is what "+
				"core.memory.brains asserts against after a reload: %s", wanted, entitled)
		}
	}

	// And the method, which every other door on this server checks.
	post := httptest.NewRequest(http.MethodPost, "/healthz", nil)
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, post)
	if w.Code != http.StatusMethodNotAllowed {
		t.Errorf("POST /healthz answered %d", w.Code)
	}
}

// TestAnInjectedBearerAuthenticatesWithNoTokenFileOnDisk is the deployment's path.
//
// The container is FROM scratch: no shell, no entrypoint script, no writable place to put
// a token before the binary starts. Every other service is handed its bearers as
// environment, and until this existed the guard was the one process that could not be.
func TestAnInjectedBearerAuthenticatesWithNoTokenFileOnDisk(t *testing.T) {
	dir := t.TempDir()
	auditor, err := audit.NewAuditor(filepath.Join(dir, "audit"), testAuditLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	// NO TokenFile, and the value handed over instead — exactly the compose shape.
	server := newServer(Options{
		PolicyPath: filepath.Join(dir, "policy.json"), Policy: policyWithSources(t),
		Auditor: auditor, Token: "injected-by-the-deployment",
	})
	if server.tokenFile != "" {
		t.Fatal("this case is about having no token file at all")
	}

	request := httptest.NewRequest("POST", "/authorize", nil)
	request.Header.Set("Authorization", "Bearer injected-by-the-deployment")
	if !server.bearerOK(request) {
		t.Fatal("the injected bearer was refused; the deployment cannot start this guard")
	}

	wrong := httptest.NewRequest("POST", "/authorize", nil)
	wrong.Header.Set("Authorization", "Bearer not-the-one")
	if server.bearerOK(wrong) {
		t.Fatal("a wrong bearer was accepted")
	}

	// AND NO BEARER IS STILL NO. The failure this guards against is an empty injected
	// value making every caller match: `want != ""` is what stops that, and a refactor
	// that dropped it would leave the gateway open to anything that can reach the port.
	server.token = ""
	none := httptest.NewRequest("POST", "/authorize", nil)
	none.Header.Set("Authorization", "Bearer ")
	if server.bearerOK(none) {
		t.Fatal("an empty injected bearer matched an empty presented one — the guard is open")
	}
}
