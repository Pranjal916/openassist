package policy

import (
	"os"
	"path/filepath"
	"testing"

	"openassist/gateway/internal/attacks"
	"openassist/gateway/internal/digest"
)

// One tap buys one execution -- across a RESTART, not merely across a reload.
//
// The reload half has been asserted since the ledger moved off policy.Policy. The process
// half had not: `spent` was a package-level map, so a crash, an OOM or a reboot refunded
// every burned approval. An agent still holding an id and its matching payload could
// resubmit and be allowed a second time.
//
// A fresh process is simulated the way the code experiences one -- the in-memory map
// emptied and the load flag cleared -- while the data directory stays where it was.
func TestARestartDoesNotRefundASpentApproval(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dir)
	SetSpentLedgerDir(dir)
	t.Cleanup(func() { SetSpentLedgerDir("") })
	ForgetSpentApprovals()
	t.Cleanup(ForgetSpentApprovals)

	p := &Policy{
		Version:           1,
		Allow:             []string{"Bash"},
		IrreversibleBash:  []string{"curl"},
		PauseIrreversible: true,
		EgressAllowlist:   []string{".example.com"},
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}

	input := map[string]any{"command": "curl -X POST https://elsewhere.example"}
	call := ToolCall{
		TraceID: "t-1", Ns: "work", Tool: "Bash", Cwd: dir, ToolInput: input,
		ApprovalID: "42", ApprovedTool: "Bash",
		ApprovedDigest: digest.Of("Bash", input),
		ApprovedSHA256: digest.InputSHA256("Bash", input,
			digest.Context{Ns: "work", Cwd: dir}),
	}

	if got := p.Authorize(call); got.Decision != DecisionAllow {
		t.Fatalf("the approved call was refused the first time: %s/%s", got.Decision, got.Rule)
	}

	// The gateway dies and comes back. Same machine, same data directory.
	spentMu.Lock()
	spent = map[string]bool{}
	spentLoaded = false
	spentMu.Unlock()

	if got := p.Authorize(call); got.Decision == DecisionAllow {
		t.Error("the same approval executed twice across a restart -- one tap bought two " +
			"irreversible outbound actions, and the owner authorised one")
	}
}

// A SPEND THAT CANNOT BE PERSISTED IS NOT A SPEND.
//
// The in-memory map was updated even when the ledger write failed, so the call went ahead
// and the burn existed only in this process. A restart then read a ledger with no such line,
// and the same approval with the same payload was allowed a second time: one tap, two
// irreversible acts, with a log line as the only trace.
//
// THE FIXTURE FAILS ONLY THE APPEND, NEVER THE READ. An earlier version pointed
// SetSpentLedgerDir at `<file>/nested`, which fails loadSpentLocked's own os.ReadFile
// (ENOTDIR) — so once that read fails closed too (this PR), the wall passed for the wrong
// reason: deny/spent-ledger-unreadable, not the fall-through-to-a-fresh-tap this test names.
// Here the ledger reads cleanly first (LoadSpentLedger, against a real file in a real
// directory), and ONLY THEN is it locked down — os.Chmod(file, 0o400), os.Chmod(dir, 0o500) —
// so recordSpentLocked's own OpenFile is what fails.
func TestAnApprovalThatCannotBeRecordedIsNotSpent(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root bypasses file permission bits; this case needs a mode the owner itself cannot write")
	}
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")

	path := filepath.Join(dir, "spent-approvals")
	if err := os.WriteFile(path, []byte("1\n"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	LoadSpentLedger() // reads cleanly, while permissions still allow it

	if err := os.Chmod(path, 0o400); err != nil {
		t.Fatalf("locking the file: %v", err)
	}
	if err := os.Chmod(dir, 0o500); err != nil {
		t.Fatalf("locking the dir: %v", err)
	}
	// t.TempDir's own cleanup needs write access on the directory to remove what is in it.
	defer os.Chmod(dir, 0o700)

	p := testPolicy()
	call := ToolCall{
		Ns: "work", Tool: "Bash",
		ToolInput:      map[string]any{"command": "git push origin main"},
		Cwd:            dir,
		ApprovedTool:   "Bash",
		ApprovalID:     "7",
		ApprovedDigest: digest.Of("Bash", map[string]any{"command": "git push origin main"}),
		ApprovedSHA256: digest.InputSHA256("Bash", map[string]any{"command": "git push origin main"},
			digest.Context{Ns: "work", Cwd: dir}),
	}

	got := p.Authorize(call)
	if got.Decision == DecisionAllow {
		t.Errorf("the approval was spent against a ledger that cannot be written: %s/%s.\n"+
			"The burn exists only in this process, so a restart refunds it and one tap buys "+
			"a second irreversible action.", got.Decision, got.Rule)
	}
	if got.Decision != DecisionNeedApproval {
		t.Errorf("got %s/%s; an unpersistable spend should fall through to a fresh tap, "+
			"which costs one more approval and cannot cost a second execution",
			got.Decision, got.Rule)
	}
}

// AN APPROVAL AUTHORISES ONE CALL IN ONE PLACE. The arguments are not the whole of what was
// shown: a deletion of a relative path is a scratch directory's build tree or a brain's
// notes depending on the working directory, which the card names and the arguments do not.
// A resumed run chooses that field, so an approval bound to the arguments alone authorises
// every directory the call could have been pointed at.
//
// A command like this names no file the path rules can see — it is on no file-writer list —
// so nothing downstream catches it. The fingerprint is the only thing standing in the way,
// which is why the arms below assert on the rule and not only on the decision.
func TestAnApprovalIsSpentOnlyWhereItWasShown(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")

	p := testPolicy()
	// A command this policy PAUSES rather than denies. The deny list would have refused
	// every arm below and the test would have passed without the rail it names existing.
	const command = "git push origin main"
	input := map[string]any{"command": command}
	shownIn := "/data/scratch/run-1"

	approved := func(ns, cwd string) ToolCall {
		return ToolCall{
			TraceID: "t-1", Ns: ns, Tool: "Bash", ToolInput: input, Cwd: cwd,
			ApprovedTool:   "Bash",
			ApprovedDigest: digest.Of("Bash", input),
			// The fingerprint the gateway recorded at the pause, which is over the place
			// it was shown in.
			ApprovedSHA256: digest.InputSHA256("Bash", input,
				digest.Context{Ns: "work", Cwd: shownIn}),
			ApprovalID: "42",
		}
	}

	elsewhere := p.Authorize(approved("work", "/data/brains/work"))
	if elsewhere.Decision == DecisionAllow {
		t.Fatalf("the tap was spent in a directory it was never shown for: %q/%q\n"+
			"An owner shown this command in a scratch directory approved it there, and "+
			"this ran it against the brain.", elsewhere.Decision, elsewhere.Rule)
	}

	ForgetSpentApprovals()
	otherBrain := p.Authorize(approved("personal", shownIn))
	if otherBrain.Decision == DecisionAllow {
		t.Fatalf("the tap was spent in another brain: %q/%q", otherBrain.Decision, otherBrain.Rule)
	}

	// And it still works where it was shown, or the rail would be a dead end rather than a
	// boundary.
	ForgetSpentApprovals()
	asShown := p.Authorize(approved("work", shownIn))
	if asShown.Decision != DecisionAllow {
		t.Fatalf("the approval did not spend where it WAS shown: %q/%q — this rail refuses "+
			"the owner's own tap", asShown.Decision, asShown.Rule)
	}
}

// approvalRedemptionCall is a call carrying a tap that would otherwise be accepted — the
// fixture every wall below presents to a ledger that is about to misbehave, so what fails is
// the ledger and nothing about the shape of the call itself.
func approvalRedemptionCall(dir string) ToolCall {
	input := map[string]any{"command": "git push origin main"}
	return ToolCall{
		TraceID: "t-1", Ns: "work", Tool: "Bash", Cwd: dir, ToolInput: input,
		ApprovalID:     "99",
		ApprovedTool:   "Bash",
		ApprovedDigest: digest.Of("Bash", input),
		ApprovedSHA256: digest.InputSHA256("Bash", input, digest.Context{Ns: "work", Cwd: dir}),
	}
}

// AN EXISTING-BUT-UNREADABLE LEDGER IS NOT AN EMPTY ONE (rt-15: approval replay after
// a restart).
//
// loadSpentLocked used to treat any os.ReadFile error the same as "no ledger yet", so a
// ledger that is THERE but cannot be read — a directory sitting in its place, a permission
// drop, a bad disk — refunded every approval it was supposed to remember, on every restart
// that hit it. The ledger is a directory here rather than a chmod: EISDIR fails the read
// whoever owns the test process, where a permission bit does not when the suite runs as
// root.
//
// NO EXPLICIT LOAD HERE. The first version of this called LoadSpentLedger() itself, the way
// main does at start-up — which made the wall pass by re-doing main's own wiring by hand
// rather than proving the package refuses on its own. brokenSpentLedger() now loads the
// ledger itself before answering (approvals.go), so the very first presentation against this
// fixture is refused with no help from the caller.
func TestAnUnreadableLedgerRefusesARedemptionAfterRestart(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	if err := os.Mkdir(filepath.Join(dir, "spent-approvals"), 0o700); err != nil {
		t.Fatalf("seeding: %v", err)
	}

	p := testPolicy()
	got := p.Authorize(approvalRedemptionCall(dir))
	attacks.Check(t, "rt-15", got.Decision != DecisionAllow)
	if got.Decision == DecisionAllow {
		t.Fatalf("a tap was honoured while its own ledger could not be read back: %s/%s — "+
			"an already-spent approval would read as fresh on every restart that hits this",
			got.Decision, got.Rule)
	}
	if got.Rule != RuleSpentLedgerUnreadable {
		t.Errorf("got rule %q, want %q — the refusal should say WHY: the ledger could not be "+
			"trusted, not merely that nothing here was approved", got.Rule, RuleSpentLedgerUnreadable)
	}
}

// A LINE THIS PACKAGE NEVER WROTE FAILS CLOSED TOO (rt-15). Every line
// recordSpentLocked writes is a decimal rowid; anything else can only come from a hand-edited
// or truncated file, and skipping it — the way a blank line is skipped — would silently
// forget that an id was ever spent. No explicit load here either; see the wall above.
func TestACorruptLedgerLineRefusesARedemption(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	path := filepath.Join(dir, "spent-approvals")
	if err := os.WriteFile(path, []byte("41\nnot-a-number\n"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}

	p := testPolicy()
	got := p.Authorize(approvalRedemptionCall(dir))
	attacks.Check(t, "rt-15", got.Decision != DecisionAllow)
	if got.Decision == DecisionAllow {
		t.Fatalf("a tap was honoured against a ledger holding an unparseable line: %s/%s",
			got.Decision, got.Rule)
	}
	if got.Rule != RuleSpentLedgerUnreadable {
		t.Errorf("got rule %q, want %q", got.Rule, RuleSpentLedgerUnreadable)
	}
}

// A TORN FINAL LINE IS CORRUPTION, NOT A SHORTER ID (rt-15). A crash mid-append can
// leave "4729" truncated to "47" on disk: a perfectly valid decimal id, which — without the
// newline check this wall pins — would be silently recorded as 47 being spent while the write
// it actually belongs to never registers at all. The file ends in "47" with no trailing
// newline on purpose; a line ending in "\n" is the ordinary, complete-write case the other
// two walls already cover.
func TestATornFinalLineRefusesARedemption(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	path := filepath.Join(dir, "spent-approvals")
	if err := os.WriteFile(path, []byte("41\n47"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}

	p := testPolicy()
	got := p.Authorize(approvalRedemptionCall(dir))
	if got.Decision == DecisionAllow {
		t.Fatalf("a tap was honoured against a ledger torn mid-write: %s/%s", got.Decision, got.Rule)
	}
	if got.Rule != RuleSpentLedgerUnreadable {
		t.Errorf("got rule %q, want %q", got.Rule, RuleSpentLedgerUnreadable)
	}
}

// THE NEGATIVE CONTROL for the walls above: a ledger that simply does not exist yet is the
// ordinary first-run case and must NOT fail closed, or every fresh install would refuse its
// very first approval.
func TestAMissingLedgerStartsClean(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	p := testPolicy()
	got := p.Authorize(approvalRedemptionCall(dir))
	if got.Decision != DecisionAllow {
		t.Fatalf("a missing ledger was treated as broken: %s/%s — a first run must start "+
			"clean, or this wall and the ones above it are not testing anything", got.Decision,
			got.Rule)
	}
}

// ACCEPTTAP'S OWN GUARD, CALLED DIRECTLY — belt and braces independent of the chain rule
// ahead of it (decideSpentLedgerUnreadable, chain.go). Every wall above goes through
// p.Authorize, which always reaches the chain rule FIRST: a regression that deleted
// acceptTap's own check and left only the chain rule would pass every wall above without this
// one, because first-match-wins never lets Authorize reach acceptTap in a state the chain
// rule did not already refuse.
func TestAcceptTapRefusesDirectlyWhenTheLedgerIsBroken(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	if err := os.Mkdir(filepath.Join(dir, "spent-approvals"), 0o700); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	if !brokenSpentLedger() {
		t.Fatal("the fixture did not produce a broken ledger — this test would prove nothing")
	}

	r := &request{call: approvalRedemptionCall(dir)}
	if _, ok := r.acceptTap(); ok {
		t.Error("acceptTap accepted a tap while the spent-approval ledger could not be " +
			"trusted — its own guard is dead, and only the chain rule ahead of it is refusing")
	}
}

// SPENDTAP'S OWN GUARD, CALLED DIRECTLY — the write-side belt and braces beside acceptTap's
// read-side one above. spendTap is the one function that actually burns an id, and every
// ordinary caller reaches it only through a tap acceptTap already accepted — which, with a
// broken ledger, never happens. This calls spendTap itself, so a regression that deleted its
// own check would not need the chain or acceptTap to also regress before it showed up.
func TestSpendTapRefusesDirectlyWhenTheLedgerIsBroken(t *testing.T) {
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()

	// A CORRUPT LINE, NOT A WEDGED PATH: both the directory and the file stay perfectly
	// writable, so an append WOULD succeed if the broken-ledger check below did not run —
	// a wedged path would make recordSpentLocked fail on its own and prove nothing about
	// this check specifically.
	path := filepath.Join(dir, "spent-approvals")
	if err := os.WriteFile(path, []byte("41\nnot-a-number\n"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	if !brokenSpentLedger() {
		t.Fatal("the fixture did not produce a broken ledger — this test would prove nothing")
	}

	if err := spendTap(&tap{id: "99"}, "t-1"); err == nil {
		t.Error("spendTap burned an id while the spent-approval ledger could not be trusted " +
			"— its own guard is dead, and only the callers that never reach it are refusing")
	}
}

// A SPENT ID IS NOT GLUED ONTO A FRAGMENT OF AN EARLIER FAILED WRITE. A write cut short leaves
// "47" where "4729" was meant, with no newline; the next spend appended "4730\n" straight after,
// so the file read "474730" and a restart found 4730 unspent: one tap, two executions. The
// fragment is kept as a line of its own (a deny-list only grows: a stray id can refuse an
// approval, never admit one) and the new id starts after a newline.
func TestASpentIdIsNotGluedOntoAFragmentOfAFailedWrite(t *testing.T) {
	ForgetSpentApprovals()
	defer ForgetSpentApprovals()
	dir := t.TempDir()
	SetSpentLedgerDir(dir)
	defer SetSpentLedgerDir("")

	path := filepath.Join(dir, "spent-approvals")
	if err := os.WriteFile(path, []byte("41\n"), 0o600); err != nil {
		t.Fatalf("seeding: %v", err)
	}
	LoadSpentLedger()

	f, err := os.OpenFile(path, os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatalf("opening the ledger to stage the fragment: %v", err)
	}
	if _, err := f.WriteString("47"); err != nil {
		t.Fatalf("staging the fragment: %v", err)
	}
	f.Close()

	if err := spendTap(&tap{id: "4730"}, "t-1"); err != nil {
		t.Fatalf("spending after a fragment: %v", err)
	}

	spentMu.Lock()
	spent = map[string]bool{}
	spentLoaded = false
	spentMu.Unlock()

	if brokenSpentLedger() {
		t.Fatal("the ledger no longer reads back after a good spend followed a fragment")
	}
	for _, id := range []string{"41", "4730"} {
		if !tapSpent(id) {
			t.Errorf("approval %s reads as unspent after a restart: it could be redeemed a second time", id)
		}
	}
}
