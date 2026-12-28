package server

import (
	"net/http"
	"os"
	"path/filepath"
	"testing"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/policy"
)

// WRITE-AHEAD OR DENY (rt-08): a doctrine-rule-8 read whose own taint row cannot be
// written durably is refused outright, not allowed to stand on a read a restart could make
// this process forget it ever recorded. Before this, an append failure only flipped the
// process-wide `taintLedgerBroken` flag while `/authorize` still answered the read as
// allowed — a transient write failure followed by a restart left the trace clean again with
// the read already delivered.
func TestATaintingReadIsRefusedWhenItsOwnTaintRowCannotBeWritten(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	dir, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist = []string{"pypi.org"}
	srv, _ := executeServer(t, dir, pol, false)
	policy.SetTaintLedgerDir(dir)
	t.Cleanup(func() { policy.SetTaintLedgerDir("") })

	// THE FIRST READ LOADS AND APPENDS CLEANLY: the ledger file now exists, so the next
	// access never goes near loadTaintLedgerLocked's own ReadFile again — only an append
	// can still fail.
	first := policy.ToolCall{TraceID: "t-wal", SpanID: "s-1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", first)
	if code != http.StatusOK || got["decision"] != "allow" {
		t.Fatalf("the first read answered %d %v, want allow", code, got)
	}

	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a mode the owner itself cannot write")
	}
	ledgerPath := filepath.Join(dir, "taint-ledger")
	if err := os.Chmod(ledgerPath, 0o400); err != nil {
		t.Fatalf("wedging the ledger file: %v", err)
	}
	t.Cleanup(func() { _ = os.Chmod(ledgerPath, 0o600) })

	// A SECOND READ, SAME TRACE: an allowlisted host asks nothing on its own, so this would
	// answer allow if not for the write-ahead check — the append for THIS read's own row
	// fails, and the call must be refused rather than let through unrecorded.
	second := policy.ToolCall{TraceID: "t-wal", SpanID: "s-2", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/other"}}
	code, got = doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", second)
	if code != http.StatusServiceUnavailable || got["decision"] != "deny" ||
		got["rule"] != policy.RuleTaintLedgerUnwritable {
		t.Fatalf("a read whose own taint row could not be written answered %d %v, want "+
			"503 deny/%s", code, got, policy.RuleTaintLedgerUnwritable)
	}
	if _, hasTicket := got["ticket"]; hasTicket {
		t.Error("a refused read still carried a ticket minted off the allow it replaced")
	}
}

// THE SPAWN ITSELF IS REFUSED THE SAME WAY (rt-08): InheritTaint's own batched copy
// is write-ahead-or-deny too, and `/turns/child` must mint no capability at all when it
// fails — `Store.End` only starts a grace window, which would leave an already-minted
// capability usable for one, so the mint has to not happen in the first place.
func TestATurnsChildSpawnIsRefusedWhenTheParentsTaintCannotBeCopied(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, dir, _ := turnsServer(t, 30*time.Second)
	policy.SetTaintLedgerDir(dir)
	t.Cleanup(func() { policy.SetTaintLedgerDir("") })

	parentCap := begin(t, srv, "the-bearer", "wal-parent")
	read := policy.ToolCall{TraceID: "wal-parent", SpanID: "s-1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, read); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the parent's own read answered %d %v, want allow", code, got)
	}

	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a mode the owner itself cannot write")
	}
	// WEDGED AFTER THE PARENT'S OWN READ CREATED THE FILE, so the child's copy fails at
	// append, never at load.
	ledgerPath := filepath.Join(dir, "taint-ledger")
	if err := os.Chmod(ledgerPath, 0o400); err != nil {
		t.Fatalf("wedging the ledger file: %v", err)
	}
	t.Cleanup(func() { _ = os.Chmod(ledgerPath, 0o600) })

	code, got := doJSON(t, srv, http.MethodPost, "/turns/child", parentCap,
		v1.TurnChildRequest{TraceID: "wal-child", ParentSpanID: "spawn-1"})
	if code != http.StatusServiceUnavailable {
		t.Fatalf("/turns/child for a tainted parent with an unwritable ledger answered %d, "+
			"want 503: %v", code, got)
	}
	if cap, _ := got["capability"].(string); cap != "" {
		t.Error("a refused spawn still minted a capability")
	}
}

// THE TRUSTED DOOR IS HELD TO THE SAME RULE: `/turns/begin` with a stated parent copies
// that parent's taint ahead of the mint, and a copy that cannot be written refuses the mint.
// Ignoring InheritTaint's verdict there (minting anyway) would hand a clean, uninherited child
// a capability while the ledger cannot prove it is tainted, and leaves the rest of this
// package green without this test.
func TestATurnsBeginSpawnIsRefusedWhenTheParentsTaintCannotBeCopied(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	srv, dir, _ := turnsServer(t, 30*time.Second)
	policy.SetTaintLedgerDir(dir)
	t.Cleanup(func() { policy.SetTaintLedgerDir("") })

	parentCap := begin(t, srv, "the-bearer", "wal-begin-parent")
	read := policy.ToolCall{TraceID: "wal-begin-parent", SpanID: "s-1", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/"}}
	if code, got := doJSON(t, srv, http.MethodPost, "/authorize", parentCap, read); code != http.StatusOK ||
		got["decision"] != "allow" {
		t.Fatalf("the parent's own read answered %d %v, want allow", code, got)
	}

	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a mode the owner itself cannot write")
	}
	// WEDGED AFTER THE PARENT'S OWN READ CREATED THE FILE, so the copy fails at append.
	ledgerPath := filepath.Join(dir, "taint-ledger")
	if err := os.Chmod(ledgerPath, 0o400); err != nil {
		t.Fatalf("wedging the ledger file: %v", err)
	}
	t.Cleanup(func() { _ = os.Chmod(ledgerPath, 0o600) })

	code, got := doJSON(t, srv, http.MethodPost, "/turns/begin", "the-bearer",
		v1.TurnBeginRequest{TraceID: "wal-begin-child", ParentTraceID: "wal-begin-parent"})
	if code != http.StatusServiceUnavailable {
		t.Fatalf("/turns/begin for a tainted parent with an unwritable ledger answered %d, "+
			"want 503: %v", code, got)
	}
	if cap, _ := got["capability"].(string); cap != "" {
		t.Error("a refused /turns/begin spawn still minted a capability")
	}
	if srv.capabilities.Known("wal-begin-child") {
		t.Error("a refused /turns/begin spawn left the child trace known to the capability store")
	}
}

// /execute HAS ITS OWN WRITE-AHEAD-OR-DENY SITES TOO (rt-08), the `armNone` branch
// for a read this gateway does not perform itself (`recall_output`, a connector read, an MCP
// tool, `load_skill`, a `memory_read`) — the exact door
// `TestANonPerformedReadThroughExecuteStillTaintsTheTrace` already proves taints its trace.
// Removing the gate here (reverting to a plain `pol.RecordRead(call, decision)` with the
// result discarded) leaves this test the only thing standing between an unwritable ledger and
// an `allow` that answers `not_performed_here` instead of a 503 deny.
func TestAnExecuteReadIsRefusedWhenItsOwnTaintRowCannotBeWritten(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol := shellPolicy(t, scratch)
	pol.Allow = append(pol.Allow, "recall_output")
	srv, _ := executeServer(t, data, pol, true)
	policy.SetTaintLedgerDir(data)
	t.Cleanup(func() { policy.SetTaintLedgerDir("") })

	// THE FIRST READ LOADS AND APPENDS CLEANLY: the ledger file now exists, so the next
	// access never goes near loadTaintLedgerLocked's own ReadFile again — only an append
	// can still fail.
	first := policy.ToolCall{TraceID: "t-exec-wal", SpanID: "s1", Ns: "work",
		Tool: "recall_output", ToolInput: map[string]any{"ref": "call-1"}}
	_, got := post(t, srv, "/execute", first)
	if got.Decision != "allow" || got.NotRun != string(v1.NotPerformedHere) {
		t.Fatalf("the first read answered decision=%q not_run=%q, want allow/%s",
			got.Decision, got.NotRun, v1.NotPerformedHere)
	}

	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a mode the owner itself cannot write")
	}
	ledgerPath := filepath.Join(data, "taint-ledger")
	if err := os.Chmod(ledgerPath, 0o400); err != nil {
		t.Fatalf("wedging the ledger file: %v", err)
	}
	t.Cleanup(func() { _ = os.Chmod(ledgerPath, 0o600) })

	// A SECOND READ, SAME TRACE: this call's own append fails, and it must come back as a
	// DENIAL — never the plain allow/not_performed_here an armNone read otherwise gets.
	second := policy.ToolCall{TraceID: "t-exec-wal", SpanID: "s2", Ns: "work",
		Tool: "recall_output", ToolInput: map[string]any{"ref": "call-2"}}
	code, got := post(t, srv, "/execute", second)
	if code != http.StatusServiceUnavailable || got.Decision != "deny" ||
		got.Rule != policy.RuleTaintLedgerUnwritable {
		t.Fatalf("a read whose own taint row could not be written answered %d decision=%q "+
			"rule=%q, want 503 deny/%s", code, got.Decision, got.Rule,
			policy.RuleTaintLedgerUnwritable)
	}
	if got.NotRun != "" {
		t.Errorf("not_run = %q, want empty — this is a denial, not an allowed call this "+
			"gateway merely did not perform", got.NotRun)
	}
}

// THE SHELL'S OWN SITE, THE ONE THAT ACTUALLY FORKS (rt-08): dropping this gate
// (reverting to a plain `pol.RecordRead(call, decision)`) leaves the command's own exit
// unprotected — the next allowed shell with an unwritable ledger would still answer
// `ran:false, not_performed_here`, the ordinary "this gateway forks nothing" sentence, rather
// than the 503 denial an unrecorded read owes.
func TestAnExecuteShellIsRefusedWhenItsOwnTaintRowCannotBeWritten(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	srv, dir := executeServer(t, data, shellPolicy(t, scratch), true)
	policy.SetTaintLedgerDir(data)
	t.Cleanup(func() { policy.SetTaintLedgerDir("") })

	// A FIRST SHELL CALL, A DIFFERENT TRACE, LOADS AND APPENDS CLEANLY — bash taints its own
	// trace, so this is also what creates the ledger file.
	first := policy.ToolCall{TraceID: "t-exec-shell-wal-a", Ns: "work", Tool: "Bash",
		SpanID: "s1", ToolUseID: "toolu_1", Cwd: scratch,
		ToolInput: map[string]any{"command": "true"}}
	_, got := post(t, srv, "/execute", first)
	if got.Decision != "allow" {
		t.Fatalf("the first shell call answered %q/%q, want allow", got.Decision, got.Rule)
	}

	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permissions; this case needs a mode the owner itself cannot write")
	}
	ledgerPath := filepath.Join(data, "taint-ledger")
	if err := os.Chmod(ledgerPath, 0o400); err != nil {
		t.Fatalf("wedging the ledger file: %v", err)
	}
	t.Cleanup(func() { _ = os.Chmod(ledgerPath, 0o600) })

	second := policy.ToolCall{TraceID: "t-exec-shell-wal-b", Ns: "work", Tool: "Bash",
		SpanID: "s1", ToolUseID: "toolu_2", Cwd: scratch,
		ToolInput: map[string]any{"command": "echo it-ran > " + filepath.Join(scratch, "log")},
	}
	code, got := post(t, srv, "/execute", second)
	if code != http.StatusServiceUnavailable || got.Decision != "deny" ||
		got.Rule != policy.RuleTaintLedgerUnwritable {
		t.Fatalf("a shell call whose own taint row could not be written answered %d "+
			"decision=%q rule=%q, want 503 deny/%s", code, got.Decision, got.Rule,
			policy.RuleTaintLedgerUnwritable)
	}
	if got.Ran {
		t.Error("this gateway reports that it ran a shell command it denied")
	}
	if _, err := os.Stat(filepath.Join(scratch, "log")); err == nil {
		t.Error("the command's redirect landed a file, so something forked despite the denial")
	}
	if auditMentions(t, dir, audit.DecisionExecuted) {
		t.Error("an `executed` audit row was written for a call this gateway denied")
	}

	// NO LEDGER KEY WAS BURNED: once the ledger heals, the caller is decided fresh — never
	// told "already ran" for a command that never ran at all. Not asserted as a plain
	// `allow`: the earlier append failure also flipped the process-wide broken-ledger flag
	// (it does not clear on un-wedging alone, only on a restart), and this command's own
	// redirect carries a filesystem effect doctrine rule 8 can ask about once that flag is
	// set — a second, unrelated property this test is not the one to pin. What matters here
	// is only that it is not answered as a repeat of a command that already ran.
	if err := os.Chmod(ledgerPath, 0o600); err != nil {
		t.Fatalf("un-wedging the ledger file: %v", err)
	}
	_, retried := post(t, srv, "/execute", second)
	if retried.NotRun == string(v1.AlreadyRan) {
		t.Errorf("retrying the same call after the ledger healed answered not_run=%q — a "+
			"denial must not burn the ledger key a real run would", retried.NotRun)
	}
}
