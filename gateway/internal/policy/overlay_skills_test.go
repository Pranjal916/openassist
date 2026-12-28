package policy

import (
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/attacks"
)

// THE OVERLAY'S `skills` ADDS ONLY EXACT PINS OF WHAT THE OWNER ACCEPTED.
//
// core/skills/grants.py writes `<name>@sha256:<hex>` when the owner accepts a skill and takes it
// back on a switch-off or a removal. A plain name or `*` would grant bytes nobody accepted, so
// the overlay that carries one is refused, as any other rail a runtime write tries to move.
// The Python half is tests/contract/test_policy_merge_lockstep.py, over the same fixture.
func loadWithOverlay(t *testing.T, overlay string) (*Policy, error) {
	t.Helper()
	dir := t.TempDir()
	base := filepath.Join(dir, "policy.json")
	if err := os.WriteFile(base, shippedLike(), 0o600); err != nil {
		t.Fatalf("writing the base policy: %v", err)
	}
	path := filepath.Join(dir, "policy-overlay.json")
	if err := os.WriteFile(path, []byte(overlay), 0o600); err != nil {
		t.Fatalf("writing the overlay: %v", err)
	}
	t.Setenv("OPENASSIST_POLICY_OVERLAY", path)
	return LoadPolicy(base)
}

func TestAnOverlayGrantsTheExactSkillPinsTheOwnerAccepted(t *testing.T) {
	pin := "tidy-inbox@sha256:" + strings.Repeat("ab", 32)
	p, err := loadWithOverlay(t, `{"skills":["`+pin+`"]}`)
	if err != nil {
		t.Fatalf("an overlay carrying an accepted skill's pin was refused: %v", err)
	}
	if len(p.AcceptedSkills) != 1 || p.AcceptedSkills[0] != pin {
		t.Fatalf("AcceptedSkills = %v, want [%s]", p.AcceptedSkills, pin)
	}
	for _, shipped := range p.Skills {
		if shipped == pin {
			t.Fatal("an overlay pin reached the shipped `skills`, where it would read as a bundled skill's pin")
		}
	}
}

func TestAnOverlaySkillThatIsNotAnExactPinIsRefused(t *testing.T) {
	for _, entry := range []string{
		"*", "tidy-inbox", "tidy-inbox@sha256:abc", "Tidy@sha256:" + strings.Repeat("ab", 32),
		"../x@sha256:" + strings.Repeat("ab", 32), "tidy@sha256:" + strings.Repeat("AB", 32),
		strings.Repeat("a", 65) + "@sha256:" + strings.Repeat("ab", 32),
	} {
		_, err := loadWithOverlay(t, `{"skills":["`+entry+`"]}`)
		attacks.Check(t, "rt-70", err != nil && strings.Contains(err.Error(), "skills"))
	}
	if _, err := loadWithOverlay(t, `{"skills":"tidy"}`); err == nil {
		t.Error("an overlay `skills` that is not a list loaded")
	}
}

// ONE LIST OF HOSTILE OVERLAYS, TWO READERS. gateway/testdata/overlay-skill-vectors.json is read here and by
// tests/contract/test_policy_merge_lockstep.py, so the gateway and core/security/rails.py cannot drift on which overlay grants which skill.
func TestTheSharedOverlayVectorsLoadAsTheyWant(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "overlay-skill-vectors.json"))
	if err != nil {
		t.Fatalf("reading the vectors: %v", err)
	}
	var fixture struct {
		Vectors []struct {
			Name    string          `json:"name"`
			Overlay string          `json:"overlay_b64"`
			Want    json.RawMessage `json:"want"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(raw, &fixture); err != nil {
		t.Fatalf("parsing the vectors: %v", err)
	}
	if len(fixture.Vectors) < 50 {
		t.Fatalf("only %d vectors", len(fixture.Vectors))
	}
	for _, v := range fixture.Vectors {
		body, err := base64.StdEncoding.DecodeString(v.Overlay)
		if err != nil {
			t.Fatalf("%s: %v", v.Name, err)
		}
		p, loadErr := loadWithOverlay(t, string(body))
		if string(v.Want) == `"refused"` {
			if loadErr == nil {
				t.Errorf("%s: the overlay loaded with %v; it is to be refused", v.Name, p.AcceptedSkills)
			}
			continue
		}
		var want []string
		if err := json.Unmarshal(v.Want, &want); err != nil {
			t.Fatalf("%s: want: %v", v.Name, err)
		}
		if loadErr != nil {
			t.Errorf("%s: refused (%v); it is to grant %v", v.Name, loadErr, want)
			continue
		}
		got := map[string]bool{}
		for _, pin := range p.AcceptedSkills {
			got[pin] = true
		}
		if len(got) != len(want) {
			t.Errorf("%s: granted %v, want %v", v.Name, p.AcceptedSkills, want)
		}
		for _, pin := range want {
			if !got[pin] {
				t.Errorf("%s: %s not granted", v.Name, pin)
			}
		}
	}
}
