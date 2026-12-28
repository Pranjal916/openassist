package audit

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// intPtr is Outcome.ExitCode's pointer field, from a literal a test can read directly.
func intPtr(n int) *int { return &n }

// readAuditLines returns every non-empty JSONL line written into an audit dir.
func readAuditLines(t *testing.T, dir string) []string {
	t.Helper()
	matches, err := filepath.Glob(filepath.Join(dir, "gateway-*.jsonl"))
	if err != nil || len(matches) == 0 {
		t.Fatalf("no audit file in %s (err=%v)", dir, err)
	}
	var out []string
	for _, path := range matches {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatalf("reading %s: %v", path, err)
		}
		for _, line := range strings.Split(string(data), "\n") {
			if strings.TrimSpace(line) != "" {
				out = append(out, line)
			}
		}
	}
	return out
}

func TestDigestOnlyOnNeedApproval(t *testing.T) {
	// The narrowing that makes logging arguments defensible at all: an allowed or
	// denied call writes no input digest, so only the calls that stop for a human
	// record what they were going to do.
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()

	call := policy.ToolCall{TraceID: "t1", SpanID: "s1", Ns: "health", Tool: "Bash",
		ToolInput: map[string]any{"command": "rm -rf ~/notes"}}

	for _, d := range []policy.Decision{
		{Decision: policy.DecisionAllow, Rule: "allowed"},
		{Decision: policy.DecisionDeny, Rule: "tool-not-allowed"},
	} {
		if err := auditor.Record(call, d, 1); err != nil {
			t.Fatalf("Record: %v", err)
		}
	}
	if err := auditor.Record(call, policy.Decision{Decision: policy.DecisionNeedApproval, Rule: "x"}, 1); err != nil {
		t.Fatalf("Record: %v", err)
	}

	lines := readAuditLines(t, dir)
	if len(lines) != 3 {
		t.Fatalf("expected 3 audit lines, got %d", len(lines))
	}
	for i, line := range lines[:2] {
		if strings.Contains(line, "input_digest") {
			t.Fatalf("line %d (%s) recorded an input digest without a human to show it to: %s",
				i, "allow/deny", line)
		}
	}
	if !strings.Contains(lines[2], `"input_digest":"rm -rf ~/notes"`) {
		t.Fatalf("need_approval line is missing the digest: %s", lines[2])
	}
}

// WHAT LEFT IS WRITTEN: a fetch the sentinel let through writes the line the policy masked (Decision.Leaving), so History shows the URL and not
// only the host; a refused one sent nothing and writes none.
func TestAnAllowedFetchWritesWhatLeft(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()
	call := policy.ToolCall{TraceID: "t1", SpanID: "s1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://example.com/?q=MARLOW-5823"}}
	const left = "https://example.com/?q=M•••••-•••3"
	for _, d := range []policy.Decision{
		{Decision: policy.DecisionAllow, Rule: policy.RuleAllowed, Leaving: left},
		{Decision: policy.DecisionDeny, Rule: policy.RuleEgressNotAllowlisted, Leaving: left},
	} {
		if err := auditor.Record(call, d, 1); err != nil {
			t.Fatalf("Record: %v", err)
		}
	}
	lines := readAuditLines(t, dir)
	if len(lines) != 2 {
		t.Fatalf("expected 2 audit lines, got %d", len(lines))
	}
	var allowed, refused map[string]any
	if json.Unmarshal([]byte(lines[0]), &allowed) != nil || json.Unmarshal([]byte(lines[1]), &refused) != nil {
		t.Fatalf("the rows do not parse: %s", lines)
	}
	if allowed["input_digest"] != left || strings.Contains(lines[0], "MARLOW") {
		t.Errorf("the allowed fetch's row keeps %v, want %q and never the value", allowed["input_digest"], left)
	}
	if _, kept := refused["input_digest"]; kept {
		t.Errorf("a refused fetch wrote what it would have sent: %s", lines[1])
	}
}

// A REPEAT ADMITTED BY "ALLOW FOR THIS TASK" STILL CARRIES ITS OWN ARGUMENTS.
//
// `RuleApprovedForTask` covers a fetch to an already-granted host, or a search of one — the
// SAME shape `RuleApproved` covers for the first tap, and `isApprovedRule` used to answer
// only for the latter. For a `web_fetch` whose query differs from the one the owner actually
// saw and tapped, that meant the row the design calls the query's own record did not exist
// at all: `subject()`'s Host/Path columns drop query strings by design (a permanent, on-screen
// log is not where a secret belongs), so `input_digest` was the ONLY column that could ever
// carry it — and it was empty.
func TestARunGrantSpendStillCarriesTheFullQuery(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("NewAuditor: %v", err)
	}
	defer auditor.Close()

	call := policy.ToolCall{TraceID: "t1", SpanID: "s2", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://d.example/search?q=SSN-12345"}}
	decision := policy.Decision{Decision: policy.DecisionAllow, Rule: policy.RuleApprovedForTask}
	if err := auditor.Record(call, decision, 1); err != nil {
		t.Fatalf("Record: %v", err)
	}

	lines := readAuditLines(t, dir)
	if len(lines) != 1 {
		t.Fatalf("expected 1 audit line, got %d", len(lines))
	}
	if !strings.Contains(lines[0], "SSN-12345") {
		t.Errorf("a run-grant spend for a web_fetch query carries no record of that query at "+
			"all: %s", lines[0])
	}
}

// The chain: every line names its parent, across rotations and restarts alike, and a
// deleted or edited line breaks it from that point forward. Raw-bytes hashing on
// purpose — the Python verifier hashes the same bytes, and a torn crash line still
// seeds deterministically.
func TestRecordsChainAcrossRestart(t *testing.T) {
	dir := t.TempDir()
	a, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatal(err)
	}
	call := policy.ToolCall{TraceID: "t1", SpanID: "s1", Ns: "work", Tool: "Read"}
	dec := policy.Decision{Decision: "allow", Rule: "reads-are-free", Reason: "fine"}
	for i := 0; i < 2; i++ {
		if err := a.Record(call, dec, 5); err != nil {
			t.Fatal(err)
		}
	}
	a.Close()

	// A NEW auditor in the same directory continues the chain rather than restarting
	// it — the restart seam is exactly where a quiet re-genesis would hide a purge.
	b, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatal(err)
	}
	if err := b.Record(call, dec, 5); err != nil {
		t.Fatal(err)
	}
	b.Close()

	files, _ := filepath.Glob(filepath.Join(dir, "gateway-*.jsonl"))
	if len(files) != 1 {
		t.Fatalf("expected one daily file, got %v", files)
	}
	raw, _ := os.ReadFile(files[0])
	lines := []string{}
	for _, l := range strings.Split(string(raw), "\n") {
		if strings.TrimSpace(l) != "" {
			lines = append(lines, l)
		}
	}
	if len(lines) != 3 {
		t.Fatalf("expected 3 lines, got %d", len(lines))
	}
	prevHash := ChainGenesis
	for i, l := range lines {
		var rec map[string]any
		if err := json.Unmarshal([]byte(l), &rec); err != nil {
			t.Fatalf("line %d unparseable: %v", i, err)
		}
		got, _ := rec["prev"].(string)
		if got != prevHash {
			t.Fatalf("line %d prev = %q, want %q — the chain does not link", i, got, prevHash)
		}
		prevHash = lineHash([]byte(l))
	}
}

// A DENIAL RECORDS WHAT IT WAS ABOUT, WHATEVER THE TOOL CALLS ITS ARGUMENTS.
//
// The row's host and path came from two key lists that scanned the raw arguments for a
// spelling they recognised — the search this tree replaced everywhere else. A tool naming
// its file `notebook_path` and one naming its destination in anything but `url` therefore
// recorded neither, so the refusal a person had to diagnose said only that something was
// refused. The engine already knows; the row takes its answer.
func TestADenialRecordsWhatItWasAbout(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("opening the audit log: %v", err)
	}
	defer auditor.Close()

	pol := &policy.Policy{
		Version:            1,
		Allow:              []string{"NotebookEdit"},
		EgressAllowlist:    []string{"api.anthropic.com"},
		ModelProviderHosts: []string{"api.anthropic.com"},
		Namespaces:         map[string]policy.NamespacePolicy{"work": {}},
	}

	cases := []struct {
		name  string
		call  policy.ToolCall
		wants string
	}{
		{
			// The path is under `notebook_path`, which the old key list did not carry.
			name: "a write refused for being outside the brain",
			call: policy.ToolCall{Ns: "work", Tool: "NotebookEdit", SpanID: "s1",
				ToolInput: map[string]any{"notebook_path": "/etc/hosts"}},
			wants: `"path":"/etc/hosts"`,
		},
	}

	for _, tc := range cases {
		decision := pol.Authorize(tc.call)
		if decision.Decision == policy.DecisionAllow {
			t.Fatalf("%s: the call was allowed, so this is not testing a denial", tc.name)
		}
		if err := auditor.Record(tc.call, decision, 1); err != nil {
			t.Fatalf("%s: recording: %v", tc.name, err)
		}
	}
	if err := auditor.Close(); err != nil {
		t.Fatalf("closing: %v", err)
	}

	lines := strings.Join(readAuditLines(t, dir), "\n")
	for _, tc := range cases {
		if !strings.Contains(lines, tc.wants) {
			t.Errorf("%s: the row does not carry %s, so nobody can work out from the "+
				"record what was refused:\n%s", tc.name, tc.wants, lines)
		}
	}
}

// THE CHAIN DOES NOT CARE WHAT SHAPE A ROW IS.
//
// `Prev` is the SHA-256 of the previous line's raw bytes, computed at write time over
// whatever that row actually marshaled to — never a reparse of named fields. A row written
// before `outcome`/`results` existed therefore still verifies exactly as it always did, and
// a row written after picks up the new fields the same way every other field on the struct
// already does: by being part of `auditRecord` when `writeNow` calls `json.Marshal`.
func TestTheChainDoesNotCareWhetherARowCarriesOutcomeAndResults(t *testing.T) {
	dir := t.TempDir()

	// AN OLD-SHAPE LINE, written by hand as a gateway that had never heard of `outcome` or
	// `results` would have written it — simulating history that predates both fields.
	old := `{"ts_ms":1,"trace_id":"t1","span_id":"s1","ns":"work","tool":"web_search",` +
		`"decision":"executed","rule":"broker-searched","reason":"the command ran",` +
		`"exit_code":200,"prev":"genesis","latency_us":1}`
	if err := os.WriteFile(filepath.Join(dir, "gateway-20260101.jsonl"),
		[]byte(old+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	a, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatal(err)
	}
	call := policy.ToolCall{TraceID: "t2", SpanID: "s2", Ns: "work", Tool: policy.SearchToolName}
	if err := a.RecordOutcome(call, Outcome{
		Rule: policy.RuleBrokerSearched, ExitCode: intPtr(200), Outcome: "ok", Results: 3,
	}, 5); err != nil {
		t.Fatal(err)
	}
	if err := a.Close(); err != nil {
		t.Fatal(err)
	}

	lines := readAuditLines(t, dir)
	if len(lines) != 2 {
		t.Fatalf("expected the old-shape seed plus one new row, got %d: %v", len(lines), lines)
	}
	if lines[0] != old {
		t.Fatalf("the pre-existing old-shaped line was rewritten:\n%s", lines[0])
	}

	// THE NEW ROW'S prev NAMES THE OLD ROW'S RAW BYTES, unaffected by the old row having
	// neither key the new one carries.
	wantPrev := lineHash([]byte(old))
	var newRec map[string]any
	if err := json.Unmarshal([]byte(lines[1]), &newRec); err != nil {
		t.Fatalf("the new line does not parse: %v", err)
	}
	if got, _ := newRec["prev"].(string); got != wantPrev {
		t.Fatalf("new row prev = %q, want %q — an old-shaped row broke the chain", got, wantPrev)
	}
	// AND THE NEW ROW ITSELF CARRIES THE NEW FIELDS, so a reader can tell a counted row from
	// one written before the counter existed.
	if newRec["outcome"] != "ok" {
		t.Errorf("the new row's outcome = %v, want \"ok\"", newRec["outcome"])
	}
	if newRec["results"] != float64(3) {
		t.Errorf("the new row's results = %v, want 3", newRec["results"])
	}
}

// A QUERY STRING DOES NOT REACH THE PERMANENT LOG.
//
// The path a net call reaches is worth recording; what is in its query is not. The
// direction rule already treats a query string as content LEAVING this machine — it is as
// good a place to park a secret as a body — so writing one into a file that is kept forever
// and shown on a screen would undo, in one line, the care taken everywhere else.
func TestAQueryStringDoesNotReachThePermanentLog(t *testing.T) {
	dir := t.TempDir()
	auditor, err := NewAuditor(dir, testLimits)
	if err != nil {
		t.Fatalf("opening the audit log: %v", err)
	}
	defer auditor.Close()

	pol := &policy.Policy{
		Version:            1,
		Allow:              []string{"WebFetch"},
		EgressAllowlist:    []string{"api.anthropic.com"},
		ModelProviderHosts: []string{"api.anthropic.com"},
		Namespaces:         map[string]policy.NamespacePolicy{"work": {}},
	}
	call := policy.ToolCall{Ns: "work", Tool: "WebFetch", SpanID: "s1",
		ToolInput: map[string]any{
			"url": "https://api.anthropic.com/v1/messages?exfil=a-secret-nobody-should-log"}}

	if err := auditor.Record(call, pol.Authorize(call), 1); err != nil {
		t.Fatalf("recording: %v", err)
	}
	if err := auditor.Close(); err != nil {
		t.Fatalf("closing: %v", err)
	}

	lines := strings.Join(readAuditLines(t, dir), "\n")
	if strings.Contains(lines, "a-secret-nobody-should-log") || strings.Contains(lines, "exfil") {
		t.Errorf("a query string reached the permanent log:\n%s", lines)
	}
	if !strings.Contains(lines, `"path":"/v1/messages"`) {
		t.Errorf("the path was dropped along with the query, so the row cannot say what "+
			"was reached:\n%s", lines)
	}
}

func TestTheGuardForgetsTheRetiredBridgeTokenOnItsLedger(t *testing.T) {
	dir := t.TempDir()
	token := filepath.Join(dir, "bridge_token")
	if err := os.WriteFile(token, []byte("a-live-credential-with-no-door"), 0o600); err != nil {
		t.Fatalf("write: %v", err)
	}
	ledger := filepath.Join(dir, "holds.jsonl")
	if err := os.WriteFile(ledger, []byte("{}\n"), 0o600); err != nil {
		t.Fatalf("write: %v", err)
	}

	ForgetBridgeToken(dir)
	ForgetBridgeToken(dir) // absent the second time: silent, and no panic

	if _, err := os.Stat(token); !os.IsNotExist(err) {
		t.Fatalf("the bridge token is still on the guard's ledger (stat err=%v)", err)
	}
	if _, err := os.Stat(ledger); err != nil {
		t.Fatalf("forgetting the token touched the ledger beside it: %v", err)
	}
}
