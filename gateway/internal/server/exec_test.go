package server

import (
	"bytes"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/exectoken"
	"openassist/gateway/internal/policy"
)

// intPtr is ExecOutcomeRequest.Exit's pointer field, from a literal a test can read directly.
func intPtr(n int) *int { return &n }

// runnerBootForTests stands in for the runner's own boot id (`core.runner.ticket.BOOT_ID`):
// every call below that expects `execTicketFor` to actually mint names one, the way
// `core.agent.gate` does for a real bash call, so these tests exercise the binding rather
// than tripping the "no runner_boot at all" refusal `TestAShellExecWithNoRunnerBootMintsNoTicket`
// is the one test for.
const runnerBootForTests = "runner-boot-for-tests"

// execTicketServer is executeServer's twin, with a signing key so execTicketFor actually
// mints — most of the gateway's own suite runs with none, which is the state a deployment
// with no OPENASSIST_EXEC_SIGNING_KEY is in and must not crash in.
func execTicketServer(t *testing.T, dir string, pol *policy.Policy) *gatewayServer {
	t.Helper()
	srv, _ := executeServer(t, dir, pol, false)
	_, key, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatalf("generating a test signing key: %v", err)
	}
	srv.execKey = key
	return srv
}

func authorizeFor(t *testing.T, srv *gatewayServer, call policy.ToolCall) (int, v1.Response) {
	t.Helper()
	body, err := json.Marshal(call)
	if err != nil {
		t.Fatalf("encoding the call: %v", err)
	}
	r := httptest.NewRequest(http.MethodPost, "/authorize", bytes.NewReader(body))
	r.Header.Set("Authorization", "Bearer the-bearer")
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.Response
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("decoding %q: %v", w.Body.String(), err)
	}
	return w.Code, got
}

func reportOutcome(t *testing.T, srv *gatewayServer, body v1.ExecOutcomeRequest) (int, v1.ExecOutcomeResponse) {
	t.Helper()
	return reportOutcomeAs(t, srv, "the-bearer", body)
}

// reportOutcomeAs is reportOutcome with the bearer named explicitly, for a capability
// rather than the standing token.
func reportOutcomeAs(t *testing.T, srv *gatewayServer, bearer string,
	body v1.ExecOutcomeRequest) (int, v1.ExecOutcomeResponse) {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatalf("encoding the outcome: %v", err)
	}
	r := httptest.NewRequest(http.MethodPost, "/exec/outcome", bytes.NewReader(raw))
	r.Header.Set("Authorization", "Bearer "+bearer)
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)
	var got v1.ExecOutcomeResponse
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("decoding %q: %v", w.Body.String(), err)
	}
	return w.Code, got
}

func TestAnAllowedShellCallIsMintedASignedExecTicket(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	status, got := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	if status != http.StatusOK || got.Decision.Decision != policy.DecisionAllow {
		t.Fatalf("an allowed shell call answered %d %s/%s", status, got.Decision.Decision, got.Rule)
	}
	if got.ExecTicket == "" {
		t.Fatal("no exec_ticket came back, so the runner has nothing to verify and refuses " +
			"the command fail-closed")
	}
	if got.Ticket != "" {
		t.Error("the connector ticket field was set by a shell call — the two are distinct")
	}

	// THE DECISION ROW NAMES THE BINDING ITS OWN TICKET IS AGAINST: the allow carries
	// its cwd, which the ticket's own claim is checked against on the runner's side.
	if !auditMentions(t, data, scratch) {
		t.Error("the allow row does not mention its own cwd — a reader cannot confirm the " +
			"ticket matched this call rather than another one allowed nearby")
	}
}

// A TICKET SAYS `approved` ONLY FOR A SHELL COMMAND A HUMAN TAPPED. The runner locks PATH and the other watched names for every command (core/runner/protocol.py)
// and unlocks the one the owner was shown and said yes to: an approved `source .venv/bin/activate && pytest`. The tap, or the "Allow for this task" a tap gave
// for the same call, is the whole of it; an allow nobody saw, a plugin's ticket and a refusal are not.
func TestOnlyACommandAHumanTappedIsMintedAnApprovedTicket(t *testing.T) {
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	policy.ForgetRunGrants()
	t.Cleanup(policy.ForgetSpentApprovals)
	t.Cleanup(policy.ForgetRunGrants)
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.IrreversibleBash, pol.PauseIrreversible = []string{"source"}, true
	srv := execTicketServer(t, data, pol)
	call := func(span, command string) policy.ToolCall {
		return policy.ToolCall{Ns: "work", Tool: "Bash", SpanID: span, TraceID: "t-approved", Cwd: scratch,
			ToolInput: map[string]any{"command": command}, RunnerBoot: runnerBootForTests}
	}
	const sourced = "source .venv/bin/activate && pytest"
	approved := func(name string, c policy.ToolCall) bool {
		t.Helper()
		_, got := authorizeFor(t, srv, c)
		if got.Decision.Decision != policy.DecisionAllow || got.ExecTicket == "" {
			t.Fatalf("%s: answered %s/%s with ticket %q, want an allow with one", name, got.Decision.Decision, got.Rule, got.ExecTicket)
		}
		return claimsFromTicket(t, got.ExecTicket).Approved
	}

	// Nobody saw it: an ordinary allow carries no flag.
	if approved("an unattended command", call("s1", "echo hi")) {
		t.Error("a command nobody was asked about was minted an approved ticket")
	}
	// The line is held until it is tapped, and the tapped one is the first with the flag.
	if _, got := authorizeFor(t, srv, call("s2", sourced)); got.Decision.Decision != policy.DecisionNeedApproval || got.ExecTicket != "" {
		t.Fatalf("the sourced line answered %s/%s with ticket %q, want a pause and no ticket", got.Decision.Decision, got.Rule, got.ExecTicket)
	}
	tapped := runTap(call("s2", sourced), "71")
	if !approved("the tapped command", tapped) {
		t.Error("the command a human tapped was minted a ticket with no approved claim, so the runner locks the PATH its own activate sets")
	}
	// "Allow for this task" on it: the same exact command again is a grant, and still a human's yes.
	if !approved("the same command again under the grant", call("s3", sourced)) {
		t.Error("the same command under the run grant was minted a ticket with no approved claim")
	}
	// Another command in the same run is nobody's yes.
	if approved("another command in the run", call("s4", "echo again")) {
		t.Error("a grant for one command made another command's ticket approved")
	}
}

// ONE LIST OF SHELL SPELLINGS, not two: `execTicketFor` and the audit allow-row's own
// fingerprint both read `shell.IsTool`, the same canonical list `internal/effects` derives
// exec effects from ("Bash", "bash", "sh", "shell", "run_command" and "execute_command" —
// pinned one-list-only by `gateway/internal/effects/derive_test.go`'s
// `TestEverySpellingOfAShellIsDerivedAsOne`). A call spelled one of the non-capital ways is
// authorized as an exec effect and allowed, so it must also mint a ticket and carry its
// cwd/input_sha256 on the allow row — a narrower list here would leave the runner refusing
// `no_ticket` despite the gateway having just allowed it.
func TestEveryShellSpellingIsMintedATicket(t *testing.T) {
	for _, tool := range []string{"sh", "run_command"} {
		t.Run(tool, func(t *testing.T) {
			data, scratch := runScratch(t)
			// ADMITS STAY EXACT (`internal/policy/match.go`): an allow list only grants the
			// spelling it names, on purpose, so this names every spelling rather than relying
			// on `shellPolicy`'s bare "Bash" to widen on its own — the opposite asymmetry from
			// a deny list, which would.
			pol := shellPolicy(t, scratch)
			pol.Allow = []string{"Bash", "sh", "run_command"}
			srv := execTicketServer(t, data, pol)

			status, got := authorizeFor(t, srv, policy.ToolCall{
				Ns: "work", Tool: tool, SpanID: "s1", TraceID: "t1", Cwd: scratch,
				ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
			if status != http.StatusOK || got.Decision.Decision != policy.DecisionAllow {
				t.Fatalf("%q answered %d %s/%s", tool, status, got.Decision.Decision, got.Rule)
			}
			if got.ExecTicket == "" {
				t.Fatalf("%q was allowed but minted no exec ticket — the runner refuses it "+
					"no_ticket despite the allow", tool)
			}
			if !auditMentions(t, data, scratch) {
				t.Errorf("%q's allow row does not mention its own cwd", tool)
			}
		})
	}
}

func TestNoSigningKeyMintsNoExecTicketAndStillAnswers(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, shellPolicy(t, scratch), false) // no execKey at all

	status, got := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}})
	if status != http.StatusOK || got.Decision.Decision != policy.DecisionAllow {
		t.Fatalf("answered %d %s/%s", status, got.Decision.Decision, got.Rule)
	}
	if got.ExecTicket != "" {
		t.Fatal("a ticket was minted with no signing key configured")
	}
}

func TestADeniedOrNonShellCallIsMintedNoExecTicket(t *testing.T) {
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.Deny = []string{"Bash"}
	srv := execTicketServer(t, data, pol)

	status, denied := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}})
	if status != http.StatusOK || denied.Decision.Decision != policy.DecisionDeny {
		t.Fatalf("expected a denial, got %d %s/%s", status, denied.Decision.Decision, denied.Rule)
	}
	if denied.ExecTicket != "" {
		t.Error("a denied call was minted a ticket for the runner to honour")
	}
}

func TestExecOutcomeAcceptsOneReportPerMintedTicketAndRefusesTheRest(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	// THE NONCE IS THE TICKET'S OWN CLAIM, not something a caller reads off the HTTP
	// response in production either — it only ever round-trips through the runner. Decoded
	// here (never verified: that needs the public key and is the runner's job, pinned by
	// the lockstep fixture) so this test can drive /exec/outcome the way the agent actually
	// would.
	nonce := nonceFromTicket(t, authorized.ExecTicket)

	status, said := reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t1", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0),
		BytesOut: 12, DurationMs: 40})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("the first report for a minted nonce answered %d %+v", status, said)
	}
	if !auditMentions(t, data, "runner-exec") {
		t.Error("the executed row does not carry rule runner-exec")
	}

	status, said = reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t1", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0)})
	if status != http.StatusConflict || said.OK {
		t.Fatalf("a second report for the same nonce answered %d %+v, want 409", status, said)
	}

	status, said = reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t1", SpanID: "s1", Nonce: "a-nonce-nobody-minted", Status: "ok"})
	if status != http.StatusConflict || said.OK {
		t.Fatalf("a nonce this gateway never minted answered %d %+v, want 409", status, said)
	}
}

func TestExecOutcomeWithNoNonceRecordsARefusalBoundToTheTrace(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	status, said := reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t-refused", SpanID: "s1", Status: "refused", Reason: "no_ticket"})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("a refusal report (no nonce — nothing was ever minted for it) answered "+
			"%d %+v, want 200/ok: a refusal is a fact this gateway still has to write down",
			status, said)
	}
	if !auditMentions(t, data, "runner-refused-unsigned") {
		t.Error("the refusal was not recorded under runner-refused-unsigned")
	}
	if !auditMentions(t, data, "no_ticket") {
		t.Error("the refusal row does not carry the runner's own reason")
	}
}

// EVERY FIELD IS CHECKED before this handler touches the nonce ledger or the audit log — a
// bearer buys authentication, not a free pass to write whatever shape it likes into either.
// Each case below answers 400, naming the field that is wrong.
func TestExecOutcomeValidatesEveryField(t *testing.T) {
	for name, body := range map[string]v1.ExecOutcomeRequest{
		"empty trace_id": {
			SpanID: "s1", Status: "refused", Reason: "no_ticket"},
		"empty span_id": {
			TraceID: "t1", Status: "refused", Reason: "no_ticket"},
		"unknown status": {
			TraceID: "t1", SpanID: "s1", Status: "sideways"},
		"negative bytes_out": {
			TraceID: "t1", SpanID: "s1", Status: "ok", Nonce: "n1", BytesOut: -1},
		"negative duration_ms": {
			TraceID: "t1", SpanID: "s1", Status: "ok", Nonce: "n1", DurationMs: -1},
		"nonce on a refusal": {
			TraceID: "t1", SpanID: "s1", Status: "refused", Nonce: "n1", Reason: "no_ticket"},
		"no nonce on an ok": {
			TraceID: "t1", SpanID: "s1", Status: "ok"},
		"no reason on a refusal": {
			TraceID: "t1", SpanID: "s1", Status: "refused"},
		"no reason on an exception": {
			TraceID: "t1", SpanID: "s1", Status: "exception", Nonce: "n1"},
		"a reason on an ok": {
			TraceID: "t1", SpanID: "s1", Status: "ok", Nonce: "n1", Reason: "should not be here"},
		"a reason on a timeout": {
			TraceID: "t1", SpanID: "s1", Status: "timeout", Nonce: "n1",
			Reason: "should not be here"},
	} {
		t.Run(name, func(t *testing.T) {
			data, scratch := runScratch(t)
			srv := execTicketServer(t, data, shellPolicy(t, scratch))
			status, said := reportOutcome(t, srv, body)
			if status != http.StatusBadRequest || said.Error == "" {
				t.Errorf("%+v answered %d %+v, want 400 naming the bad field", body, status, said)
			}
		})
	}
}

// A NEGATIVE EXIT IS NOT MALFORMED INPUT. `core/runner/protocol.run_shell`'s own `returncode`
// is negative exactly when a signal killed the command (Python's own convention), and that
// report must reach the ledger like any other "ok" outcome — rejecting it would turn the one
// case most worth a row (something killed the command) into a 400 instead.
func TestANegativeExitCodeFromASignalKilledCommandIsAccepted(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t-killed", Cwd: scratch,
		ToolInput: map[string]any{"command": "kill -9 $$"}, RunnerBoot: runnerBootForTests})
	nonce := nonceFromTicket(t, authorized.ExecTicket)

	status, said := reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t-killed", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(-9)})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("a negative (signal-killed) exit code answered %d %+v, want 200/ok", status, said)
	}
	if !auditMentions(t, data, `"exit_code":-9`) {
		t.Error("the signal-killed exit code -9 does not appear in the ledger row")
	}
}

// Suggestion turned up alongside the blocking finding above: a report whose status has no
// real exit code (a refusal, a timeout, a start exception) must leave NO `exit_code` key in
// the ledger at all — Exit's pointer carries that absence through from the wire to the row,
// rather than the same zero a clean `exit 0` would decode to without one.
func TestARefusalLeavesNoExitCodeKeyInTheLedger(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	status, said := reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t-noexit", SpanID: "s1", Status: "refused", Reason: "no_ticket"})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("answered %d %+v", status, said)
	}
	if auditMentions(t, data, `"exit_code"`) {
		t.Error(`a refusal with no exit code left an "exit_code" key in the ledger — it reads ` +
			"as a clean exit 0 rather than as nothing having run")
	}
}

// THE NONCE IS RESERVED, NOT PERMANENTLY BURNED, by a Consume whose row then fails to write:
// Release undoes the claim, so a legitimate retry is not refused 409 for a row that was
// never actually written.
func TestAFailedAuditWriteReleasesTheNonceRatherThanBurningIt(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	nonce := nonceFromTicket(t, authorized.ExecTicket)

	// WEDGE THE AUDITOR exactly like TestACallThatCannotBeRecordedIsRefused: closing its
	// file makes every write fail, which is what a full disk produces without needing one.
	if err := srv.auditor.Close(); err != nil {
		t.Fatalf("closing the auditor: %v", err)
	}

	status, said := reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "t1", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0)})
	if status != http.StatusServiceUnavailable || said.OK {
		t.Fatalf("a report whose row could not be written answered %d %+v, want 503",
			status, said)
	}

	// THE NONCE IS NOT PERMANENTLY BURNED: Consume (bypassing the broken HTTP handler, the
	// same way a retry would reach it) must still succeed, proving Release undid the
	// reservation rather than leaving it claimed for a row that was never actually written.
	if err := srv.execOutcomes.Consume(nonce, "t1", "s1"); err != nil {
		t.Errorf("the nonce was still reserved after its row failed to write: %v", err)
	}
}

// claimsFromTicket decodes a minted ticket's own body into its claims, the way the runner
// would after verifying the signature — these tests skip the signature check on purpose,
// since Mint/Verify is exectoken's and the lockstep fixture's to pin, not this file's.
func claimsFromTicket(t *testing.T, ticket string) exectoken.Claims {
	t.Helper()
	parts := bytes.SplitN([]byte(ticket), []byte("."), 2)
	if len(parts) != 2 {
		t.Fatalf("not a body.signature ticket: %q", ticket)
	}
	body, err := base64.RawURLEncoding.DecodeString(string(parts[0]))
	if err != nil {
		t.Fatalf("decoding the ticket body: %v", err)
	}
	var claims exectoken.Claims
	if err := json.Unmarshal(body, &claims); err != nil {
		t.Fatalf("parsing the ticket body: %v", err)
	}
	return claims
}

// nonceFromTicket reads the nonce out of a minted ticket's own body.
func nonceFromTicket(t *testing.T, ticket string) string {
	t.Helper()
	return claimsFromTicket(t, ticket).Nonce
}

// A SHELL CALL NAMING NO runner_boot AT ALL MINTS NOTHING, same as a denial or a missing
// signing key: a ticket this gateway cannot bind to a runner is a ticket that would still
// verify after that runner's next restart, which is the one property the exec ticket exists to refuse.
func TestAShellExecWithNoRunnerBootMintsNoTicket(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	status, got := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}})
	if status != http.StatusOK || got.Decision.Decision != policy.DecisionAllow {
		t.Fatalf("an allowed shell call answered %d %s/%s", status, got.Decision.Decision, got.Rule)
	}
	if got.ExecTicket != "" {
		t.Fatal("a ticket was minted for a call naming no runner_boot at all — the runner " +
			"has no way to tell it apart from one signed before its own last restart")
	}
	attacks.Check(t, "gh-580", got.ExecTicket == "")
}

// A MINTED TICKET'S CLAIMS CARRY THE GIVEN runner_boot, byte for byte — the field the
// caller presented at /authorize is the one `core/runner/ticket.py` will check its own
// boot id against, not a value this gateway invents or normalises.
func TestAMintedTicketsClaimsCarryTheGivenRunnerBoot(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: "a-specific-boot-id"})
	if authorized.ExecTicket == "" {
		t.Fatal("no exec_ticket came back for a call that named a runner_boot")
	}
	got := claimsFromTicket(t, authorized.ExecTicket).RunnerBoot
	if got != "a-specific-boot-id" {
		t.Fatalf("the ticket's own runner_boot claim is %q, want %q", got, "a-specific-boot-id")
	}
	attacks.Check(t, "gh-580", got == "a-specific-boot-id")
}

// ROUND-1 REVIEW FINDING: a nonce used to be tracked only until the ticket's own, short
// verification expiry (Budget() + ExpirySkew, at most 60s here — no timeout_s reaches
// /authorize for a shell call) — so the outcome report for any command running longer than
// about a minute found its nonce already swept, 409'd as unknown, and left no executed row.
func TestExecTicketsNonceOutlivesItsOwnVerificationExpiry(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	before := time.Now()
	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	nonce := nonceFromTicket(t, authorized.ExecTicket)

	expiresAt, tracked := srv.execOutcomes.ExpiresAt(nonce)
	if !tracked {
		t.Fatal("the minted nonce is not tracked at all")
	}
	// THE TICKET'S OWN VERIFICATION WINDOW is at most Budget() (<=30s here, the default
	// with no timeout_s) + ExpirySkew (30s) = 60s past mint. With no max_bash_seconds in the
	// policy the window is the 10-minute default, so it has to
	// outlive that — checked at a much shorter bound (9 minutes) than the promised 10 to
	// leave room for this test's own wall-clock cost.
	if expiresAt.Before(before.Add(9 * time.Minute)) {
		t.Fatalf("the nonce's outcome window (%s, %s after mint) does not outlive a "+
			"long-running command; it is tracked only to the ticket's own short "+
			"verification expiry", expiresAt, expiresAt.Sub(before))
	}
}

// /exec/outcome IS BOUND TO A CAPABILITY'S TRACE THE SAME WAY /authorize AND /execute ARE,
// wired in once the runner's own signed-ticket lane landed: a capability presenting its own
// trace is accepted...
func TestExecOutcomeUnderACapabilityAcceptsItsOwnTrace(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	nonce := nonceFromTicket(t, authorized.ExecTicket)
	cap := begin(t, srv, "the-bearer", "t1")

	status, said := reportOutcomeAs(t, srv, cap, v1.ExecOutcomeRequest{
		TraceID: "t1", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0)})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("an outcome for the capability's own trace answered %d %+v", status, said)
	}
}

// ...BUT ONE NAMING ANOTHER TRACE IS REFUSED trace-not-yours, and crucially the nonce IS
// NOT BURNED BY THE REFUSAL: the rightful caller (the standing bearer, or that trace's own
// capability) can still consume it. The check runs before the nonce ledger is ever touched.
func TestExecOutcomeUnderACapabilityRefusesAnotherTraceAndTheNonceStaysConsumable(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "victim", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	nonce := nonceFromTicket(t, authorized.ExecTicket)
	attacker := begin(t, srv, "the-bearer", "attacker")

	status, said := reportOutcomeAs(t, srv, attacker, v1.ExecOutcomeRequest{
		TraceID: "victim", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0)})
	if status != http.StatusForbidden || said.Error == "" {
		t.Fatalf("a capability minted for 'attacker' reporting an outcome for 'victim' "+
			"answered %d %+v, want 403 naming trace-not-yours", status, said)
	}
	if auditMentions(t, data, "runner-exec") {
		t.Error("the refused report still wrote an executed row")
	}

	// THE NONCE WAS NEVER TOUCHED: the rightful trace's own report still spends it.
	status, said = reportOutcome(t, srv, v1.ExecOutcomeRequest{
		TraceID: "victim", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0)})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("the nonce was burned by the refused report instead of its rightful "+
			"caller's: second attempt answered %d %+v", status, said)
	}
}

// THE STANDING BEARER IS STILL ACCEPTED: /exec/outcome's capability binding is additive,
// not a replacement for the deployment's own token (the fallback this lane leaves standing).
func TestExecOutcomeStillAcceptsTheStandingBearer(t *testing.T) {
	data, scratch := runScratch(t)
	srv := execTicketServer(t, data, shellPolicy(t, scratch))

	_, authorized := authorizeFor(t, srv, policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	nonce := nonceFromTicket(t, authorized.ExecTicket)

	status, said := reportOutcomeAs(t, srv, "the-bearer", v1.ExecOutcomeRequest{
		TraceID: "t1", SpanID: "s1", Nonce: nonce, Status: "ok", Exit: intPtr(0)})
	if status != http.StatusOK || !said.OK {
		t.Fatalf("the standing bearer was refused: %d %+v", status, said)
	}
}

// A policy that lets a command run an hour keeps its nonce past 30 minutes; the absent-key
// default (the control) does not.
func TestOutcomeWindowFollowsThePolicysBashBound(t *testing.T) {
	for _, tc := range []struct {
		name     string
		bound    int
		retained bool
	}{{"bound 3600", 3600, true}, {"key absent", 0, false}} {
		t.Run(tc.name, func(t *testing.T) {
			data, scratch := runScratch(t)
			pol := shellPolicy(t, scratch)
			pol.MaxBashSeconds = tc.bound
			srv := execTicketServer(t, data, pol)
			before := time.Now()
			_, authorized := authorizeFor(t, srv, policy.ToolCall{
				Ns: "work", Tool: "Bash", SpanID: "s1", TraceID: "t1", Cwd: scratch,
				ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
			expiresAt, ok := srv.execOutcomes.ExpiresAt(nonceFromTicket(t, authorized.ExecTicket))
			if !ok {
				t.Fatal("nonce not tracked")
			}
			got := expiresAt.After(before.Add(30 * time.Minute))
			if got != tc.retained {
				t.Fatalf("retained past 30 minutes = %v, want %v (window %s)", got, tc.retained, expiresAt.Sub(before))
			}
		})
	}
}

// THE ALLOW ROW SAYS WHETHER A TICKET WAS MINTED FOR IT, so a reader of the log (the Overview) can tell a call that went to an outside performer with a signed
// permit from one that did not, without holding the ticket. It does not say a call stayed in: a fetch the gateway performs itself carries none. The field is on the
// decision row of an allow and only where a ticket really went out: a shell command with no runner boot, a build with no signing key and a refusal all leave it off.
func allowRowTicket(t *testing.T, dir, span string) (found, ticket bool) {
	t.Helper()
	for _, row := range auditRows(t, dir) {
		if row["span_id"] == span && row["decision"] == "allow" {
			return true, row["ticket"] == true
		}
	}
	return false, false
}

func TestTheAllowRowSaysATicketWasMintedAndOnlyThen(t *testing.T) {
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	srv := execTicketServer(t, data, pol)
	shell := func(span, boot string) policy.ToolCall {
		return policy.ToolCall{Ns: "work", Tool: "Bash", SpanID: span, TraceID: "t1", Cwd: scratch,
			ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: boot}
	}
	authorizeFor(t, srv, shell("with-ticket", runnerBootForTests))
	authorizeFor(t, srv, shell("no-boot", ""))

	if found, ticket := allowRowTicket(t, data, "with-ticket"); !found || !ticket {
		t.Errorf("the allow row of a call that was minted a ticket: found %v, ticket %v, want true and true", found, ticket)
	}
	if found, ticket := allowRowTicket(t, data, "no-boot"); !found || ticket {
		t.Errorf("a shell call with no runner boot got no ticket, and its allow row: found %v, ticket %v, want true and false", found, ticket)
	}
}

func TestABuildWithNoSigningKeyAndARefusalWriteNoTicketField(t *testing.T) {
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.Deny = []string{"sh"}
	srv, _ := executeServer(t, data, pol, false)
	for _, tool := range []string{"Bash", "sh"} {
		authorizeFor(t, srv, policy.ToolCall{Ns: "work", Tool: tool, SpanID: "s-" + tool, TraceID: "t1", Cwd: scratch,
			ToolInput: map[string]any{"command": "echo hi"}, RunnerBoot: runnerBootForTests})
	}
	rows := auditRows(t, data)
	if len(rows) < 2 {
		t.Fatalf("expected a row for each call, found %d", len(rows))
	}
	for _, row := range rows {
		if _, present := row["ticket"]; present {
			t.Errorf("a %v row with no ticket minted carries a ticket field: %v", row["decision"], row)
		}
	}
}

// THE PLACES THE SENTINEL JUDGED INSIDE THE WORKSPACE ARE SIGNED INTO THE TICKET. It placed them on its own disk, the runner checks them
// on its own (core/runner/protocol.py, `escaping`), and only the signed body says what to check, so whoever carries the ticket cannot drop one:
// a body without the claim does not verify. A command a human tapped is the line they were shown and carries none, as it carries no lock.
func TestTheWorkspacePlacesAnAllowJudgedAreSignedIntoItsTicket(t *testing.T) {
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetSpentApprovals()
	policy.ForgetRunGrants()
	t.Cleanup(policy.ForgetSpentApprovals)
	t.Cleanup(policy.ForgetRunGrants)
	data, scratch := runScratch(t)
	t.Setenv("OPENASSIST_WORKSPACE", scratch)
	pol := shellPolicy(t, scratch)
	pol.Allow = append(pol.Allow, "bash")
	srv := execTicketServer(t, data, pol)
	call := func(span, command string) policy.ToolCall {
		return policy.ToolCall{Ns: "work", Tool: "bash", SpanID: span, TraceID: "t-contained", Cwd: scratch,
			ToolInput: map[string]any{"command": command}, RunnerBoot: runnerBootForTests}
	}
	const extract = "cd link && tar -xf a.tar"
	_, got := authorizeFor(t, srv, call("s1", extract))
	if got.Decision.Decision != policy.DecisionAllow || got.ExecTicket == "" {
		t.Fatalf("%q answered %s/%s with ticket %q, want an allow with one", extract, got.Decision.Decision, got.Rule, got.ExecTicket)
	}
	claims := claimsFromTicket(t, got.ExecTicket)
	if want := []string{scratch + "/link"}; !slices.Equal(claims.Contained, want) {
		t.Fatalf("the ticket for %q signs %v for the runner to check; want %v", extract, claims.Contained, want)
	}
	// The claim is in the signed bytes: the same body with it dropped does not verify.
	parts := strings.SplitN(got.ExecTicket, ".", 2)
	stripped := claims
	stripped.Contained = nil
	body, _ := json.Marshal(stripped)
	sig, _ := base64.RawURLEncoding.DecodeString(parts[1])
	if ed25519.Verify(srv.execKey.Public().(ed25519.PublicKey), body, sig) {
		t.Error("a ticket body with its contained claim dropped still verifies")
	}
	// No place judged, no claim: an ordinary line's ticket is as it was.
	if _, got := authorizeFor(t, srv, call("s2", "ls -la")); len(claimsFromTicket(t, got.ExecTicket).Contained) > 0 {
		t.Error("a line that placed nothing was signed places to check")
	}

	// A tapped extraction: approved, and nothing to check.
	pol.IrreversibleBash, pol.PauseIrreversible = []string{"tar"}, true
	if _, got := authorizeFor(t, srv, call("s3", extract)); got.Decision.Decision != policy.DecisionNeedApproval {
		t.Fatalf("with tar paused, %q answered %s/%s; want a card", extract, got.Decision.Decision, got.Rule)
	}
	_, tapped := authorizeFor(t, srv, runTap(call("s3", extract), "72"))
	if c := claimsFromTicket(t, tapped.ExecTicket); !c.Approved || len(c.Contained) > 0 {
		t.Errorf("the tapped %q was minted approved=%v contained=%v; want approved and nothing to check", extract, c.Approved, c.Contained)
	}
}
