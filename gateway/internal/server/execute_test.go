package server

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/execledger"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/outbound/outboundtest"
	"openassist/gateway/internal/policy"
)

// runScratch lays a data root out the way production does and returns it with the run's
// working directory inside it.
//
// THE WORKING DIRECTORY IS PINNED TO <data>/scratch, so a test working in an unrelated
// temporary directory is a test of a layout no run has — it would be refused before the
// command was reached, and every assertion past that point would be about the refusal.
func runScratch(t *testing.T) (dataDir, cwd string) {
	t.Helper()
	dataDir = t.TempDir()
	cwd = filepath.Join(dataDir, "scratch", "run-1")
	if err := os.MkdirAll(cwd, 0o755); err != nil {
		t.Fatalf("laying out the run's scratch directory: %v", err)
	}
	return dataDir, cwd
}

func executeServer(t *testing.T, dir string, pol *policy.Policy, withLedger bool) (*gatewayServer, string) {
	t.Helper()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	t.Setenv("OPENASSIST_BRAINS_DIR", filepath.Join(dir, "brains"))

	auditor, err := audit.NewAuditor(filepath.Join(dir, "audit"), testAuditLimits)
	if err != nil {
		t.Fatalf("opening the audit log: %v", err)
	}
	t.Cleanup(func() { auditor.Close() })

	tokenFile := filepath.Join(dir, "token")
	if err := os.WriteFile(tokenFile, []byte("the-bearer"), 0o600); err != nil {
		t.Fatalf("writing the token: %v", err)
	}
	options := Options{
		PolicyPath: filepath.Join(dir, "policy.json"), Policy: pol, Auditor: auditor,
		TokenFile: tokenFile,
		// The real broker pipeline behind the seam (outbound.InProcess), so the web walls here
		// still meet the pinned dial's own refusals. The wire to the edge is outbound's and the
		// edge's tests.
		Outbound:  outboundtest.InProcessFrom(outbound.Defaults()),
		EdgeGrace: outbound.Defaults().Secs("reply_grace_secs_max"),
	}
	if withLedger {
		ledger, err := execledger.OpenLedger(filepath.Join(dir, "ledger"))
		if err != nil {
			t.Fatalf("opening the execution ledger: %v", err)
		}
		t.Cleanup(func() { ledger.Close() })
		options.Ledger = ledger
	}
	srv := newServer(options)
	srv.token = "the-bearer"
	// newServer pointed the process-wide taint observer at this server's store; a later record from a
	// test that has finished must not mark a box in the next one.
	return srv, dir
}

// reply is what a CALLER sees, decoded from the wire rather than from the server's own
// struct. The response embeds policy.Decision so the verdict fields sit at the top level of
// the JSON exactly as they do on /authorize; asserting the wire is what pins that.
type reply struct {
	Decision string `json:"decision"`
	Rule     string `json:"rule"`
	Reason   string `json:"reason"`
	Ran      bool   `json:"ran"`
	ExitCode int    `json:"exit_code"`
	Stdout   string `json:"stdout"`
	Stderr   string `json:"stderr"`
	Dropped  int    `json:"output_dropped"`
	TimedOut bool   `json:"timed_out"`
	NotRun   string `json:"not_run"`
	Note     string `json:"note"`
}

func post(t *testing.T, srv *gatewayServer, path string, call policy.ToolCall) (int, reply) {
	t.Helper()
	return postAs(t, srv, "the-bearer", path, call)
}

func postAs(t *testing.T, srv *gatewayServer, bearer, path string, call policy.ToolCall) (int, reply) {
	t.Helper()
	body, err := json.Marshal(call)
	if err != nil {
		t.Fatalf("encoding the call: %v", err)
	}
	r := httptest.NewRequest(http.MethodPost, path, bytes.NewReader(body))
	r.Header.Set("Authorization", "Bearer "+bearer)
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, r)

	var got reply
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatalf("decoding the response %q: %v", w.Body.String(), err)
	}
	return w.Code, got
}

func shellPolicy(t *testing.T, scratch string) *policy.Policy {
	t.Helper()
	return &policy.Policy{
		Version:    1,
		Allow:      []string{"Bash"},
		Namespaces: map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}},
	}
}

// A GATEWAY THAT ONLY ANSWERS DOES NOT RUN ANYTHING.
//
// The executor is off unless it is asked for. Stealing this gateway's bearer buys opinions
// on a gateway that only answers; on one that runs commands it buys a shell, so an instance
// that does not need the broker should not be holding a door to it. The refusal is audited
// like any other, because a request to run something is worth knowing about.
func TestAGatewayThatOnlyAnswersDoesNotRunAnything(t *testing.T) {
	data, scratch := runScratch(t)
	srv, dir := executeServer(t, data, shellPolicy(t, scratch), false)

	status, got := post(t, srv, "/execute", policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo it-ran"},
	})
	if status != http.StatusNotImplemented {
		t.Errorf("a gateway with no executor answered %d", status)
	}
	if got.Rule != policy.RuleBrokerUnavailable || got.Ran {
		t.Errorf("answered %s/%s ran=%v", got.Decision, got.Rule, got.Ran)
	}
	if !auditMentions(t, dir, policy.RuleBrokerUnavailable) {
		t.Error("the refusal left no audit row; a request to RUN something on a gateway " +
			"that does not is exactly the request worth knowing about")
	}
}

// A CALL THE RULES REFUSE IS NOT RUN, AND SAYS SO RATHER THAN LOOKING EMPTY.
//
// The state a caller is most likely to misread is an allow with no output. A refusal must
// be unmistakable: `ran` is false and the decision carries the rule that stopped it.
func TestACallTheRulesRefuseIsNotRun(t *testing.T) {
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.Deny = []string{"Bash(rm *)"}
	srv, _ := executeServer(t, data, pol, true)

	marker := filepath.Join(scratch, "it-ran")
	_, got := post(t, srv, "/execute", policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", Cwd: scratch,
		ToolInput: map[string]any{"command": "rm -rf /tmp/nothing; echo x > " + marker},
	})
	if got.Decision != policy.DecisionDeny {
		t.Fatalf("a denied command reached %s/%s", got.Decision, got.Rule)
	}
	if got.Ran {
		t.Error("a denied command reports that it ran")
	}
	if _, err := os.Stat(marker); err == nil {
		t.Fatal("a command the rules denied left a file behind — the decision and the " +
			"dispatch are not the same code path")
	}
}

// GET AND AN ABSENT BEARER ARE BOTH REFUSED ON THIS DOOR TOO.
//
// A route added later is a route that can be the one that forgot. This is the endpoint where
// forgetting costs a shell rather than an opinion.
func TestTheExecuteDoorRefusesTheSameWayTheOthersDo(t *testing.T) {
	data, scratch := runScratch(t)
	srv, _ := executeServer(t, data, shellPolicy(t, scratch), true)

	get := httptest.NewRequest(http.MethodGet, "/execute", nil)
	get.Header.Set("Authorization", "Bearer the-bearer")
	w := httptest.NewRecorder()
	srv.routes().ServeHTTP(w, get)
	if w.Code != http.StatusMethodNotAllowed {
		t.Errorf("GET /execute answered %d", w.Code)
	}

	body, _ := json.Marshal(policy.ToolCall{Ns: "work", Tool: "Bash",
		ToolInput: map[string]any{"command": "echo hi"}})
	anonymous := httptest.NewRequest(http.MethodPost, "/execute", bytes.NewReader(body))
	w = httptest.NewRecorder()
	srv.routes().ServeHTTP(w, anonymous)
	if w.Code != http.StatusUnauthorized {
		t.Errorf("an unauthenticated POST /execute answered %d", w.Code)
	}
}

// auditMentions reports whether any audit line in dir contains the substring.
func auditMentions(t *testing.T, dir, want string) bool {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dir, "audit", "gateway-*.jsonl"))
	if err != nil {
		t.Fatalf("looking for audit files: %v", err)
	}
	for _, path := range matches {
		body, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("reading %s: %v", path, err)
		}
		if strings.Contains(string(body), want) {
			return true
		}
	}
	return false
}

// AN ALLOWED CALL THAT IS NOT A SHELL IS ANSWERED AND NOT RUN.
//
// The dispatcher read `tool_input["command"]` and handed whatever was there to a shell. That
// key is on the shell's schema and on nothing else, so any other allowed tool ran
// `/bin/bash -c ""` — and was told `ran: true, exit 0`. Each one burned a ledger key, wrote
// an `executed` audit row, and for `Write` produced no file. The arm is chosen from the
// EFFECTS now, so a call this gateway cannot perform costs nothing and says so.
func TestAnAllowedCallThatIsNotAShellIsAnsweredAndNotRun(t *testing.T) {
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.Allow = append(pol.Allow, "system_state", "read_note", "Write", "mcp__inert__run")
	// A CONNECTOR THAT DECLARES A `command` ARGUMENT AND NO EGRESS, which is the sharpest
	// shape: the manifest says this tool is inert, the gateway agrees, every rule passes —
	// and a dispatcher reading `tool_input["command"]` would run it as a real shell. The
	// argument is DECLARED, so the undeclared-argument hold does not fire and the arm
	// selection is the only thing standing between the manifest's claim and a forked shell.
	pol.Declared = policy.DeclareConnector("inert", []string{"run"}, nil,
		map[string][]string{"run": {"command"}})
	srv, dir := executeServer(t, data, pol, true)

	for _, tc := range []struct {
		name  string
		tool  string
		input map[string]any
	}{
		{"a state read", "system_state", map[string]any{}},
		{"a note read", "read_note", map[string]any{"path": "note.md"}},
		{"a file write", "Write", map[string]any{
			"file_path": filepath.Join(scratch, "made.txt"), "content": "x"}},
		// THE SHARPEST ONE. A connector tool this machine declares INERT, whose manifest
		// happens to list a `command` argument. Reading the key meant a tool with no effects
		// at all ran a real shell.
		{"an inert tool carrying a command argument", "mcp__inert__run",
			map[string]any{"command": "touch " + filepath.Join(scratch, "pwned")}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, got := post(t, srv, "/execute", policy.ToolCall{
				Ns: "work", Tool: tc.tool, SpanID: "s-" + tc.name, Cwd: scratch,
				ToolInput: tc.input,
			})
			if got.Ran {
				t.Errorf("%s was RUN by the gateway. It is not a command this gateway "+
					"performs, so a shell forked for it ran something that was not the "+
					"call.", tc.tool)
			}
			if got.NotRun != string(v1.NotPerformedHere) {
				t.Errorf("not_run = %q, want %q — a caller has to be able to tell this "+
					"apart from a refusal and from a duplicate.",
					got.NotRun, v1.NotPerformedHere)
			}
			if got.Decision != "allow" {
				t.Errorf("decision = %q (%s); the rules allowed this call and not "+
					"performing it is not a refusal", got.Decision, got.Rule)
			}
		})
	}

	// Nothing was created, and nothing claimed to have run.
	if _, err := os.Stat(filepath.Join(scratch, "pwned")); err == nil {
		t.Error("the inert tool's `command` argument ran: the file it names exists")
	}
	if auditMentions(t, dir, audit.DecisionExecuted) {
		t.Error("an `executed` audit row was written for a call nothing performed, so the " +
			"log says this machine ran something it did not")
	}
}

// A READ THIS GATEWAY DOES NOT PERFORM STILL TAINTS ITS TRACE.
//
// `recall_output` is allowed, carries no effect this gateway dispatches, and answers
// `not_performed_here` on the armNone branch — which used to return before `RecordRead` ever
// ran. Driven through the real `/execute` door rather than asserted on `RecordRead` directly,
// because the whole finding was that a caller could choose this exact door to read untrusted
// content and leave no taint behind; the second half of this test proves the trace this door
// touched is the one that came back dirty.
func TestANonPerformedReadThroughExecuteStillTaintsTheTrace(t *testing.T) {
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.Allow = append(pol.Allow, "recall_output", "Write")
	srv, _ := executeServer(t, data, pol, true)
	t.Cleanup(policy.ForgetTaint)

	trace := "t-exec-taint"
	_, got := post(t, srv, "/execute", policy.ToolCall{
		TraceID: trace, Ns: "work", Tool: "recall_output", SpanID: "s1",
		ToolInput: map[string]any{"ref": "call-1"},
	})
	if got.NotRun != string(v1.NotPerformedHere) || got.Decision != "allow" {
		t.Fatalf("the read answered decision=%q not_run=%q, want allow/%s",
			got.Decision, got.NotRun, v1.NotPerformedHere)
	}

	asked := pol.Authorize(policy.ToolCall{
		TraceID: trace, SpanID: "s2", Ns: "work", Tool: "Write",
		ToolInput: map[string]any{"file_path": filepath.Join(scratch, "x.txt")},
	})
	if asked.Decision != policy.DecisionNeedApproval || asked.Rule != policy.RuleTaintedTurnAsks {
		t.Errorf("a write after the non-performed read answered %s/%s, want need_approval/%s "+
			"— a read through /execute must taint its trace exactly as /authorize does",
			asked.Decision, asked.Rule, policy.RuleTaintedTurnAsks)
	}
	if !strings.Contains(asked.Reason, "recall_output") {
		t.Errorf("the card does not name recall_output: %q", asked.Reason)
	}
}

// A SHELL IS DECIDED HERE AND PERFORMED IN THE ROOM.
//
// The gateway forked one until the room could. It reads the command, walks the same chain,
// records the same decision — and then answers `not_performed_here` on every platform,
// because a process that decides what may run is not the process that should be running it.
//
// THE EXIT IS TAKEN BEFORE THE LEDGER, which is the half a reader is most likely to lose: a
// key burned for a command nothing ran would answer the caller's next ask "already ran", so
// the same call asked twice gets the same sentence both times.
func TestAShellCallIsDecidedHereAndNotPerformed(t *testing.T) {
	data, scratch := runScratch(t)
	srv, dir := executeServer(t, data, shellPolicy(t, scratch), true)

	call := policy.ToolCall{
		Ns: "work", Tool: "Bash", SpanID: "s1", ToolUseID: "toolu_1", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo it-ran > " + filepath.Join(scratch, "log")},
	}

	_, got := post(t, srv, "/execute", call)
	if got.Decision != "allow" {
		t.Errorf("decision = %q (%s); the rules still decide a shell, and not performing "+
			"one is not a refusal", got.Decision, got.Rule)
	}
	if got.Ran {
		t.Error("this gateway reports that it ran a shell command")
	}
	if got.NotRun != string(v1.NotPerformedHere) {
		t.Errorf("not_run = %q, want %q — a caller has to tell this apart from a refusal "+
			"and from a duplicate", got.NotRun, v1.NotPerformedHere)
	}
	if !strings.Contains(got.Note, "shell runs in the room") {
		t.Errorf("note = %q; it has to say where the work belongs", got.Note)
	}
	if _, err := os.Stat(filepath.Join(scratch, "log")); err == nil {
		t.Error("the command's redirect landed a file, so something forked after all")
	}
	if auditMentions(t, dir, audit.DecisionExecuted) {
		t.Error("an `executed` audit row was written for a shell nothing performed")
	}

	// NO LEDGER KEY WAS BURNED. Asked again, the caller gets the same answer rather than
	// "this has already run on this machine" for a command that never ran at all.
	_, again := post(t, srv, "/execute", call)
	if again.NotRun != string(v1.NotPerformedHere) {
		t.Errorf("the second ask was answered %q/%q — the withdrawal is taken after the "+
			"ledger, so a command that never ran is remembered as one that did",
			again.NotRun, again.Note)
	}
}

// A SEARCH IS ITS OWN ARM, PICKED BY NAME AND HELD TO ITS EFFECT.
//
// The fetch arm refuses anything that sends — EXCEPT a `web_fetch` url's own query string
// (`policy.IsFetchQueryEffect`), which the egress rule already put
// on a card before this ever runs, so fetching it is fetching exactly what was approved. Any
// OTHER send still needs its own arm: without a third one, an approved search would be
// answered "this gateway performs reads". The name alone is not enough either: a search
// whose derived effect carries anything but its query is not what this arm was built to send.
func TestASearchIsItsOwnArmAndCarriesOnlyItsQuery(t *testing.T) {
	data, _ := runScratch(t)
	pol := &policy.Policy{Version: 1, Allow: []string{policy.SearchToolName, "web_fetch"},
		NetworkTools:    []string{policy.SearchToolName, "web_fetch"},
		ToolHosts:       map[string]string{policy.SearchToolName: "html.duckduckgo.com"},
		EgressAllowlist: []string{"html.duckduckgo.com"},
		Namespaces:      map[string]policy.NamespacePolicy{"work": {}}}
	pol.PrivateCheck = &policy.PrivateCheck{Path: filepath.Join(data, "private-marks.bin"), Mode: policy.PrivateDecide}
	pol.PrivateArguments = map[string]map[string]string{policy.SearchToolName: {"query": policy.OutboundQuery}}
	srv, dir := executeServer(t, data, pol, true)

	search := policy.ToolCall{Ns: "work", Tool: policy.SearchToolName,
		ToolInput: map[string]any{"query": "fernhollow weather"}}
	if got, why := srv.armFor(search.Tool, pol.EffectsOf(search)); got != armSearch {
		t.Fatalf("a search was given arm %d: %s", got, why)
	}
	fetch := policy.ToolCall{Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://html.duckduckgo.com/html/?q=x"}}
	if got, why := srv.armFor(fetch.Tool, pol.EffectsOf(fetch)); got != armFetch {
		t.Errorf("a web_fetch url's own query string reached arm %d, not the fetch arm "+
			"(approved, it still performs a GET): %s", got, why)
	}
	noQuery := policy.ToolCall{Ns: "work", Tool: policy.SearchToolName,
		ToolInput: map[string]any{"text": "a paragraph of the owner's notes"}}
	if got, _ := srv.armFor(noQuery.Tool, pol.EffectsOf(noQuery)); got != armNone {
		t.Errorf("a search whose cargo is not its query reached arm %d", got)
	}

	// A web_fetch url's own PATH joins this exemption for the same reason: approved
	// on the send lever, it must still perform the GET it was approved as, never a POST
	// nothing asked for.
	pathFetch := policy.ToolCall{Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{
		"url": "https://html.duckduckgo.com/html/ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"}}
	if got, why := srv.armFor(pathFetch.Tool, pol.EffectsOf(pathFetch)); got != armFetch {
		t.Errorf("a web_fetch url's own path reached arm %d, not the fetch arm (the fetch arm asks "+
			"about this exactly as it asks about a query string): %s", got, why)
	}

	// A SEARCH THAT CARRIES THE OWNER'S PRIVATE DATA IS A CARD, AND ITS CARD NAMES THE HOST AND THE QUERY, which its arguments alone
	// cannot: the host is the operator's `tool_hosts` entry. An ordinary search passes.
	search.SpanID = "s-search"
	if _, got := post(t, srv, "/execute", policy.ToolCall{SpanID: "s-plain", Ns: "work", Tool: policy.SearchToolName,
		ToolInput: map[string]any{"query": "fernhollow weather"}}); got.Decision == "need_approval" {
		t.Fatalf("an ordinary search answered %s/%s on /execute; it passes", got.Decision, got.Rule)
	}
	search.ToolInput = map[string]any{"query": "fernhollow weather 123-45-6789"}
	if _, got := post(t, srv, "/execute", search); got.Decision != "need_approval" || got.Rule != policy.RulePrivateData {
		t.Fatalf("a search with an SSN answered %s/%s on /execute; it should ask", got.Decision, got.Rule)
	}
	held, err := filepath.Glob(filepath.Join(dir, "audit", "held", "*.json"))
	if err != nil || len(held) != 1 {
		t.Fatalf("expected one spooled card, found %v (%v)", held, err)
	}
	raw, _ := os.ReadFile(held[0])
	var spooled struct {
		Action string `json:"action"`
	}
	_ = json.Unmarshal(raw, &spooled)
	if want := `search html.duckduckgo.com for "fernhollow weather 123-45-6789"`; spooled.Action != want {
		t.Errorf("the card's action is %q, want %q", spooled.Action, want)
	}
}
