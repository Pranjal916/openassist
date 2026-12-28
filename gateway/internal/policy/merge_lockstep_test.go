package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE POLICY MERGE, IN TWO LANGUAGES.
//
// `gateway/testdata/policy-merge.json` is the shared fixture: a base ask block and
// namespaces, an overlay that replaces them WHOLE-BLOCK, and the merged result both
// suites must agree on. The Python half is `tests/contract/test_policy_merge_lockstep.py`, which
// points `core/security/rails.py` at the same two files and reads the ask block per
// family. What this file pins is the Go side of the same contract — the merge itself —
// plus the digest rule both sides claim in their comments.
//
// The dangerous semantic is the merge being whole-block rather than deep: a reader that
// deep-merged would hand a runtime brain the base's leftover `deny`, or the base's
// leftover ask entry — a quiet privilege answer nobody asked for. On this side the ask
// entry cannot even be left over: the shipped file may not carry an ask block, and one
// that does is refused at load.
func loadMergeFixture(t *testing.T) (baseFrag, overlayJSON []byte, want map[string]json.RawMessage, wantDigest string) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "policy-merge.json"))
	if err != nil {
		t.Fatalf("reading merge fixture: %v", err)
	}
	var fixture struct {
		BaseJSON    string                     `json:"base_json"`
		OverlayJSON string                     `json:"overlay_json"`
		Want        map[string]json.RawMessage `json:"want"`
		WantDigest  string                     `json:"want_digest"`
	}
	if err := json.Unmarshal(raw, &fixture); err != nil {
		t.Fatalf("parsing merge fixture: %v", err)
	}
	return []byte(fixture.BaseJSON), []byte(fixture.OverlayJSON), fixture.Want, fixture.WantDigest
}

func TestOverlayMergeIsWholeBlock(t *testing.T) {
	baseFrag, overlayJSON, want, _ := loadMergeFixture(t)

	// The fixture's base fragment carries only the merge-relevant keys; the loader
	// needs a full valid base, so it is injected into the known-valid shipped shape.
	var baseDoc map[string]json.RawMessage
	if err := json.Unmarshal(shippedLike(), &baseDoc); err != nil {
		t.Fatalf("parsing shipped-like base: %v", err)
	}
	var frag map[string]json.RawMessage
	if err := json.Unmarshal(baseFrag, &frag); err != nil {
		t.Fatalf("parsing fixture base fragment: %v", err)
	}
	baseDoc["namespaces"] = frag["namespaces"]

	dir := t.TempDir()
	basePath := filepath.Join(dir, "policy.json")
	overlayPath := filepath.Join(dir, "policy-overlay.json")
	if err := os.WriteFile(overlayPath, overlayJSON, 0o600); err != nil {
		t.Fatalf("writing overlay: %v", err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", overlayPath)
	writeBase := func(doc map[string]json.RawMessage) {
		t.Helper()
		b, err := json.Marshal(doc)
		if err != nil {
			t.Fatalf("rebuilding base: %v", err)
		}
		if err := os.WriteFile(basePath, b, 0o600); err != nil {
			t.Fatalf("writing base: %v", err)
		}
	}

	// The base's namespaces only: the shipped file cannot carry the fixture's ask block
	// (TestAShippedPolicyCarryingAnAskBlockIsRefusedNamingIt), so it is left out here.
	writeBase(baseDoc)
	p, err := LoadPolicy(basePath)
	if err != nil {
		t.Fatalf("LoadPolicy: %v", err)
	}

	// ASK: the overlay's block, whole. The base's `write: deny` is not in it.
	var wantAsk map[string]string
	if err := json.Unmarshal(want["ask"], &wantAsk); err != nil {
		t.Fatalf("parsing fixture want.ask: %v", err)
	}
	if len(p.Ask) != len(wantAsk) {
		t.Fatalf("merged ask has %d families, fixture wants %d: %v", len(p.Ask), len(wantAsk), p.Ask)
	}
	for family, posture := range wantAsk {
		if p.Ask[family] != posture {
			t.Errorf("merged ask[%q] = %q, fixture wants %q", family, p.Ask[family], posture)
		}
	}

	// SKILLS: the overlay's accepted pins, apart from the shipped list, which they never join.
	var wantAccepted []string
	if err := json.Unmarshal(want["accepted_skills"], &wantAccepted); err != nil {
		t.Fatalf("parsing fixture want.accepted_skills: %v", err)
	}
	if strings.Join(p.AcceptedSkills, ",") != strings.Join(wantAccepted, ",") {
		t.Errorf("merged accepted skills = %v, fixture wants %v", p.AcceptedSkills, wantAccepted)
	}
	for _, shipped := range p.Skills {
		for _, accepted := range wantAccepted {
			if shipped == accepted {
				t.Errorf("the overlay's pin %q joined the shipped skills, where it reads as a bundled skill's pin", accepted)
			}
		}
	}

	// NAMESPACES: whole-block. `work` lost the base's extra_roots — the overlay's
	// block says nothing about extra roots and the answer is NONE, not the base's
	// leftover. `scratch` arrived whole; `home`, untouched by the overlay, survived.
	var wantNS map[string]struct {
		BrainRoot  string   `json:"brain_root"`
		ExtraRoots []string `json:"extra_roots"`
	}
	if err := json.Unmarshal(want["namespaces"], &wantNS); err != nil {
		t.Fatalf("parsing fixture want.namespaces: %v", err)
	}
	if len(p.Namespaces) != len(wantNS) {
		t.Fatalf("merged namespaces has %d entries, fixture wants %d", len(p.Namespaces), len(wantNS))
	}
	for name, wantBlock := range wantNS {
		got, ok := p.Namespaces[name]
		if !ok {
			t.Errorf("merged namespaces missing %q", name)
			continue
		}
		if got.BrainRoot != wantBlock.BrainRoot {
			t.Errorf("namespace %q brain_root = %q, fixture wants %q", name, got.BrainRoot, wantBlock.BrainRoot)
		}
		if len(got.ExtraRoots) != len(wantBlock.ExtraRoots) {
			t.Errorf("namespace %q extra_roots = %v, fixture wants %v (whole-block: the base's leftover must not survive)",
				name, got.ExtraRoots, wantBlock.ExtraRoots)
		}
	}
}

// THE SHIPPED FILE CANNOT CARRY AN ASK BLOCK AT ALL (`Policy.Ask` is `json:"-"`, types.go):
// the lever lives in the overlay only. So the base's `write: deny` can never be the leftover
// a deep merge hands on — a base carrying it is refused at load, loudly, rather than read.
// The Python half is `test_a_shipped_policy_carrying_an_ask_block_is_refused_naming_it`,
// fed the same fixture block.
//
// The control is the same base with the block taken out: it loads, so the refusal is about
// that one key and not about anything else in the file.
func TestAShippedPolicyCarryingAnAskBlockIsRefusedNamingIt(t *testing.T) {
	baseFrag, _, _, _ := loadMergeFixture(t)
	var frag map[string]json.RawMessage
	if err := json.Unmarshal(baseFrag, &frag); err != nil {
		t.Fatalf("parsing fixture base fragment: %v", err)
	}
	if len(frag["ask"]) == 0 {
		t.Fatal("the fixture's base carries no ask block, so this test would prove nothing")
	}
	dir := t.TempDir()
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(dir, "no-overlay.json"))
	load := func(withAsk bool) error {
		t.Helper()
		var doc map[string]json.RawMessage
		if err := json.Unmarshal(shippedLike(), &doc); err != nil {
			t.Fatalf("parsing shipped-like base: %v", err)
		}
		if withAsk {
			doc["ask"] = frag["ask"]
		}
		b, err := json.Marshal(doc)
		if err != nil {
			t.Fatalf("rebuilding base: %v", err)
		}
		path := filepath.Join(dir, "policy.json")
		if err := os.WriteFile(path, b, 0o600); err != nil {
			t.Fatalf("writing base: %v", err)
		}
		_, err = LoadPolicy(path)
		return err
	}
	if err := load(true); err == nil || !strings.Contains(err.Error(), `"ask"`) {
		t.Fatalf("a shipped policy carrying an ask block: err = %v, want it refused naming "+
			"\"ask\"; the lever is overlay-only", err)
	}
	if err := load(false); err != nil {
		t.Fatalf("the same base without its ask block did not load: %v", err)
	}
}

// The digest rule both sides claim in their comments — `EffectiveSHA256` here,
// `_sha_of` in `core/security/rails.py` — pinned against the one shared value, over
// the exact bytes the fixture carries.
func TestEffectiveDigestMatchesFixture(t *testing.T) {
	baseJSON, overlayJSON, _, wantDigest := loadMergeFixture(t)
	if got := EffectiveSHA256(baseJSON, overlayJSON); got != wantDigest {
		t.Errorf("EffectiveSHA256 = %s, fixture wants %s", got, wantDigest)
	}
}
