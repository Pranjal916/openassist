package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE PRECEDENCE, DRIVEN RATHER THAN DESCRIBED.
//
// A flag is what somebody typed just now, so it wins. The file is the deployment's own
// statement. The environment is where this machine's control plane still puts things, and it
// coming third is what keeps every existing install working with no file at all.
//
// Getting this backwards is the quiet kind of wrong: a deployment writes a config, an
// environment variable left over from something else overrides it, and the gateway enforces
// a policy nobody chose while a file on disk says otherwise.
func TestAFlagBeatsTheFileAndTheFileBeatsTheEnvironment(t *testing.T) {
	t.Setenv("OPENASSIST_GATEWAY_ADDR", "127.0.0.1:9999")

	if got := resolve(true, "127.0.0.1:1111", "127.0.0.1:2222", "OPENASSIST_GATEWAY_ADDR", "x"); got != "127.0.0.1:1111" {
		t.Errorf("a typed flag lost to something: %q", got)
	}
	if got := resolve(false, "", "127.0.0.1:2222", "OPENASSIST_GATEWAY_ADDR", "x"); got != "127.0.0.1:2222" {
		t.Errorf("the file lost to the environment: %q", got)
	}
	if got := resolve(false, "", "", "OPENASSIST_GATEWAY_ADDR", "x"); got != "127.0.0.1:9999" {
		t.Errorf("the environment did not answer when nothing else did: %q", got)
	}
	if got := resolve(false, "", "", "OPENASSIST_NOTHING_SETS_THIS", "the-default"); got != "the-default" {
		t.Errorf("the default did not answer when nothing else did: %q", got)
	}
}

// A FILE MAY TURN SOMETHING OFF, and absent is not off.
//
// The switch that matters is `execute`. A file saying `false` is an operator's decision; a
// file that does not mention it must leave the environment's answer alone, and a zero value
// cannot tell those apart — which is why the field is a pointer.
func TestAFileCanSayFalseAndSayingNothingIsNotFalse(t *testing.T) {
	off, on := false, true

	if resolveBool(false, false, &off, true) {
		t.Error("a file saying `false` was overridden by the environment's true")
	}
	if !resolveBool(false, false, &on, false) {
		t.Error("a file saying `true` was overridden by the environment's false")
	}
	if !resolveBool(false, false, nil, true) {
		t.Error("a file that says nothing about a setting overrode the environment anyway")
	}
	if !resolveBool(true, true, &off, false) {
		t.Error("a typed flag lost to the file")
	}
}

// A KEY NOTHING READS IS A SETTING SOMEBODY BELIEVES IS IN FORCE.
//
// Strict, like the policy loader. A typo in `token_file` would otherwise leave this gateway
// unauthenticated with a config file on disk that looks like it says otherwise — which is
// the shape of every silently-dropped-config-key incident this tree has had.
func TestAConfigKeyNothingReadsIsRefused(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "gateway.json")
	if err := os.WriteFile(path, []byte(`{"addr":"127.0.0.1:1","tokenfile":"/x"}`), 0o600); err != nil {
		t.Fatalf("writing: %v", err)
	}
	if _, err := loadSettings(path); err == nil {
		t.Error("a config naming `tokenfile` was accepted; the real key is `token_file`, " +
			"so this gateway would start with no bearer and a file that says it has one")
	}

	good := filepath.Join(dir, "good.json")
	if err := os.WriteFile(good, []byte(`{"addr":"127.0.0.1:1","token_file":"/x"}`), 0o600); err != nil {
		t.Fatalf("writing: %v", err)
	}
	s, err := loadSettings(good)
	if err != nil {
		t.Fatalf("a well-formed config was refused: %v", err)
	}
	if s.Addr != "127.0.0.1:1" || s.TokenFile != "/x" {
		t.Errorf("the config did not come back as written: %+v", s)
	}
}

// AND NO FILE AT ALL IS THE ORDINARY CASE.
//
// This gateway has run on environment variables since it existed. Requiring a file would
// break every install to gain a tidier interface, so an absent one is silence rather than an
// error — and a file that EXISTS and cannot be read is an error, because a deployment being
// run without the config it wrote is enforcing something other than what it configured.
func TestNoConfigFileIsSilenceAndABrokenOneIsNot(t *testing.T) {
	if _, err := loadSettings(""); err != nil {
		t.Errorf("naming no config was an error: %v", err)
	}
	if _, err := loadSettings(filepath.Join(t.TempDir(), "absent.json")); err != nil {
		t.Errorf("an absent config was an error: %v", err)
	}

	path := filepath.Join(t.TempDir(), "torn.json")
	if err := os.WriteFile(path, []byte(`{"addr":`), 0o600); err != nil {
		t.Fatalf("writing: %v", err)
	}
	if _, err := loadSettings(path); err == nil {
		t.Error("a config that exists and does not parse was read as no config at all")
	}
}

// PRODUCTION WIRES A NON-EMPTY TAINT LEDGER DIR THE SAME WAY IT WIRES THE SPENT-APPROVAL ONE
// (rt-08): `main` passes `*auditDir` to `policy.SetSpentLedgerDir`, `policy.SetHoldsDir`
// AND `policy.SetTaintLedgerDir` with no separate flag of its own, so the one thing standing
// between a production gateway and three silently in-memory-only ledgers is `auditDirDefault`
// staying non-empty, `resolve` still returning it when nothing overrides it, AND the wiring
// line itself still being there to receive it. `main` itself parses flags and calls `os.Exit`,
// so it is not something a test can invoke directly — `TestTheStartupRefusalNamesBothWaysToSupp
// lyABearer` (main_test.go) already answers that by reading `main.go`'s own source rather than
// running it, and this test does the same: deleting `policy.SetTaintLedgerDir(*auditDir)` from
// `main` — or silently retargeting it to some other variable — must go red here, which neither
// the constant check nor the bare `resolve()` call below can catch on its own.
// `policy.LoadSpentLedger()` is pinned beside them for the same reason (rt-15): it is
// what puts a broken spent-approval ledger in the start-up log rather than minutes later, and
// `policy.LoadTaintLedger()` does the same for the taint ledger.
func TestProductionsAuditDirDefaultIsNeverEmpty(t *testing.T) {
	if auditDirDefault == "" {
		t.Fatal("auditDirDefault is empty — SetSpentLedgerDir, SetHoldsDir and " +
			"SetTaintLedgerDir all read an empty directory as \"no ledger, in-memory only\", " +
			"which is the unit suite's own behaviour and must never be production's")
	}
	if got := resolve(false, auditDirDefault, "", "OPENASSIST_AUDIT_DIR", auditDirDefault); got == "" {
		t.Fatalf("resolve() for audit-dir returned %q with no flag, file or environment "+
			"naming one; production would start with every ledger beside the audit log "+
			"running in memory only", got)
	}

	source, err := os.ReadFile("main.go")
	if err != nil {
		t.Fatalf("reading main.go: %v", err)
	}
	text := string(source)
	for _, want := range []string{
		"policy.SetSpentLedgerDir(*auditDir)",
		"policy.SetTaintLedgerDir(*auditDir)",
		"policy.LoadSpentLedger()",
		"policy.LoadTaintLedger()",
	} {
		if !strings.Contains(text, want) {
			t.Errorf("main.go no longer wires %q — a production gateway would start with "+
				"that ledger running in memory only (rt-08)", want)
		}
	}
}

// THE EXAMPLE CONFIG IS A CONFIG THIS BINARY ACCEPTS.
//
// It is the file a second harness copies, and an example that does not load is worse than no
// example: it teaches a key that does not exist, and the first thing the reader learns about
// this component is that its documentation is wrong.
func TestTheExampleConfigLoads(t *testing.T) {
	s, err := loadSettings(filepath.Join("..", "..", "gateway.example.json"))
	if err != nil {
		t.Fatalf("the example config this component ships does not load: %v", err)
	}
	if s.Addr == "" || s.Policy == "" || s.TokenFile == "" {
		t.Errorf("the example leaves out something a deployment needs: %+v", s)
	}
	if s.Execute == nil || *s.Execute {
		t.Error("the example ships with the executor on. It is off unless an operator asks, " +
			"and an example is exactly where that decision gets made for somebody by accident")
	}
}
