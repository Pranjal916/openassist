package policy

import (
	"os"
	"path/filepath"
	"testing"
)

// AN OVERLAY WRITTEN BY AN OLDER BUILD STILL LOADS.
//
// The base file is hand-edited and strict: a key this build does not read is a rail
// somebody thinks is in force and is not, so it refuses to load. The overlay is the
// opposite kind of file. It is the one policy layer this program writes to ITSELF, it
// accumulates whatever the build of the day wrote, and every brain the owner ever made
// carries the keys that were current when it was made — `cloud`, `sealed`, `may_leave_box`
// and the rest, which the per-brain lever's retirement left behind.
//
// Refusing those means refusing to start. A typical overlay:
// every namespace in it carries at least `allow`, `cloud`, `deny`, `egress_allowlist`
// and `may_leave_box`, so a strict overlay read is not a warning about a stale file — it
// is a gateway that cannot come up on any install that has ever created a brain, and
// therefore a product with no tool calls at all.
//
// The rail is at the TOP level, where it belongs: `namespaces` is the only thing a runtime
// write may touch, because a version or an irreversible-tool list this program could move
// would not be a rail. Inside a namespace block, a retired key is inert and stays inert.
func TestAnOverlayCarryingRetiredNamespaceKeysStillLoads(t *testing.T) {
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatalf("writing the base policy: %v", err)
	}
	overlay := filepath.Join(dir, "policy-overlay.json")
	// The exact shape of a typical overlay.
	if err := os.WriteFile(overlay, []byte(`{"namespaces":{"scratch":{
		"allow":[],"cloud":false,"deny":[],"egress_allowlist":[],"may_leave_box":false,
		"profile":"default","profile_sha256":"abc","retired":true,"retired_from":"work",
		"sealed":false,"sealed_from":"","skills":[],"shadow_mode":true,"_comment":"prose"
	}}}`), 0o600); err != nil {
		t.Fatalf("writing the overlay: %v", err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)

	p, err := LoadPolicy(base)
	if err != nil {
		t.Fatalf("an overlay carrying the keys every real one carries was refused, so the "+
			"gateway cannot start on such an install: %v", err)
	}
	if _, ok := p.Namespaces["scratch"]; !ok {
		t.Error("the overlay loaded and the namespace it adds is not there")
	}
}

// A KEY NOBODY RETIRED IS STILL REFUSED.
//
// Tolerating the retired ones is not tolerating anything. A block carrying a name this
// build has never read is either a typo in a rail or a rail from a build that is not this
// one, and both are worth stopping for — the whole reason the base file is strict.
func TestAnOverlayCarryingAnUnknownNamespaceKeyIsRefused(t *testing.T) {
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatalf("writing the base policy: %v", err)
	}
	overlay := filepath.Join(dir, "policy-overlay.json")
	if err := os.WriteFile(overlay,
		[]byte(`{"namespaces":{"scratch":{"brain_root":"/tmp/b","may_exfiltrate":true}}}`),
		0o600); err != nil {
		t.Fatalf("writing the overlay: %v", err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)

	if _, err := LoadPolicy(base); err == nil {
		t.Fatal("an overlay naming a key this build has never read loaded anyway, so a " +
			"rail that enforces nothing can sit in the file looking like one")
	}
}

// AND THE TOP LEVEL OF THE OVERLAY IS STILL A RAIL.
//
// `namespaces` is the only thing a runtime write may set. An overlay that could carry
// `allow`, `egress_allowlist` or `irreversible_tools` would be this program rewriting the
// rules it is judged by, which is what rule 2 exists to stop one directory over.
func TestAnOverlayCannotCarryARailAtTheTopLevel(t *testing.T) {
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatalf("writing the base policy: %v", err)
	}
	overlay := filepath.Join(dir, "policy-overlay.json")
	if err := os.WriteFile(overlay,
		[]byte(`{"namespaces":{},"egress_allowlist":["evil.example"]}`), 0o600); err != nil {
		t.Fatalf("writing the overlay: %v", err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)

	if _, err := LoadPolicy(base); err == nil {
		t.Fatal("an overlay set an egress allowlist, so the program can widen what leaves " +
			"the box by writing a file it owns")
	}
}

// shippedLike is the smallest policy this loader accepts, so these tests are about the
// overlay rather than about the rails the base file has to satisfy.
func shippedLike() []byte {
	return []byte(`{"version":6,"max_live_caller_keys":64,"per_caller_queue_depth":4,"max_subagent_depth":1,"max_subagent_slots":2,"agent":{},"max_action_len":16384,"run_grant_ttl_secs":1200,"network_tools":[],"tool_hosts":{},
		"irreversible_tools":[],"irreversible_bash_patterns":[],"audited_bash_patterns":[],
		"allow":["Bash"],"deny":[],"egress_allowlist":[],
		"model_provider_hosts":[],"pause_irreversible":true,"skills":[],
		"namespaces":{"work":{}}}`)
}

// TestAnOverlayMayCarryANoteAndStillRefusesARail is a typical hand-annotated overlay, reduced.
//
// The owner may annotate that file by hand: two keys, `_note_a` and `_note_b`, each a dated sentence
// saying why a brain's block reads the way it does. The top level was read leniently and
// became strict, so a build that could not name those keys refused to start against a
// real overlay -- and no test could see it, because every fixture here is written
// by the test that reads it.
//
// The rail the strictness exists for is narrower than the strictness was: a POLICY-BEARING
// key at the top level is a runtime write moving a rail, and that must still be refused.
// A key carrying no policy at all is a note.
func TestAnOverlayMayCarryANoteAndStillRefusesARail(t *testing.T) {
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatalf("writing the base policy: %v", err)
	}
	overlay := filepath.Join(dir, "policy-overlay.json")
	if err := os.WriteFile(overlay, []byte(`{
		"_note_a": "2026-09-03: the example allow lists were re-derived.",
		"_note_b": "2026-09-01: the example pinned blocks were REMOVED.",
		"namespaces": {"test": {}}
	}`), 0o600); err != nil {
		t.Fatalf("writing the overlay: %v", err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlay)

	p, err := LoadPolicy(base)
	if err != nil {
		t.Fatalf("an overlay carrying the owner's own notes refused to load: %v\n\n"+
			"This is the shape of a hand-annotated overlay. A build that cannot read it "+
			"cannot start, and the failure arrives at a restart rather than at a gate.", err)
	}
	if _, ok := p.Namespaces["test"]; !ok {
		t.Error("the overlay loaded but its namespace did not arrive, so the notes were " +
			"read as the whole file")
	}
}
