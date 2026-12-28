package server

import (
	"net/http"
	"os"
	"path/filepath"
	"testing"

	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/policy"
)

// A PRESENTED APPROVAL IS REFUSED END TO END WHEN THIS GATEWAY CANNOT TRUST ITS OWN
// SPENT-APPROVAL LEDGER (rt-15).
//
// gateway/internal/policy's own walls (approvals_restart_test.go) pin the rule the chain
// produces; this one pins the HTTP shape a caller actually sees. An ordinary chain-level deny
// — unlike the taint ledger's own transport-level 503 (denyTaintLedgerUnwritable) — answers
// through the same 200 envelope every /authorize decision does, so a caller distinguishes it
// from an ordinary first ask only by the rule id in the body, never by the status code alone.
func TestAnAuthorizeCallIsRefusedWhenTheSpentLedgerCannotBeTrusted(t *testing.T) {
	policy.ForgetSpentApprovals()
	t.Cleanup(policy.ForgetSpentApprovals)
	dir, cwd := runScratch(t)
	pol := policyWithSources(t)
	pol.PauseIrreversible = true
	srv, _ := executeServer(t, dir, pol, false)
	policy.SetSpentLedgerDir(dir)
	t.Cleanup(func() { policy.SetSpentLedgerDir("") })

	// THE LEDGER EXISTS AS A DIRECTORY, not a file: EISDIR fails the read whoever owns the
	// test process, the same fixture gateway/internal/policy's own walls use.
	if err := os.Mkdir(filepath.Join(dir, "spent-approvals"), 0o700); err != nil {
		t.Fatalf("seeding: %v", err)
	}

	input := map[string]any{"command": "git push origin main"}
	call := policy.ToolCall{
		Ns: "work", Tool: "Bash", Cwd: cwd, ToolInput: input,
		ApprovalID:     "99",
		ApprovedTool:   "Bash",
		ApprovedDigest: digest.Of("Bash", input),
		ApprovedSHA256: digest.InputSHA256("Bash", input, digest.Context{Ns: "work", Cwd: cwd}),
	}

	code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", call)
	if code != http.StatusOK || got["decision"] != "deny" ||
		got["rule"] != policy.RuleSpentLedgerUnreadable {
		t.Fatalf("a presented approval against an unreadable spent ledger answered %d %v, "+
			"want 200 deny/%s", code, got, policy.RuleSpentLedgerUnreadable)
	}
	if _, hasTicket := got["ticket"]; hasTicket {
		t.Error("a refused redemption still carried a ticket minted off the allow it replaced")
	}
}
