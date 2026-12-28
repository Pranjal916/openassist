package policy

import (
	"os"
	"path/filepath"
	"testing"
)

// brainWriteRule drives the real rule: a Bash call under a namespace whose brain root is
// `root`, judged exactly as production judges it.
//
// It replaces a helper-level test. `shellWritesInside` answered one question about one root,
// and asserting on it proved the parser found a path — not that the RAIL fired, which is the
// property. The two came apart when write targets started being containment-checked.
func brainWriteRule(t *testing.T, cmd, root, cwd string) Decision {
	t.Helper()
	p := &Policy{
		Version:           6,
		Allow:             []string{"Bash"},
		IrreversibleBash:  []string{"curl"},
		AuditedBash:       []string{"mv", "cp", "tee", ">"},
		PauseIrreversible: true,
		Namespaces: map[string]NamespacePolicy{
			// The brain, plus the scratch directory a run works in — otherwise every
			// ordinary relative write is refused by containment and this file cannot tell
			// the brain rail from it.
			"work": {BrainRoot: root, ExtraRoots: []string{cwd}},
		},
	}
	return p.Authorize(ToolCall{Ns: "work", Tool: "Bash", Cwd: cwd,
		ToolInput: map[string]any{"command": cmd}})
}

// A nested command line hides the redirection inside a quoted argument, so a naive scan never
// sees the `>` and a wholesale overwrite of an owner note reaches `allowed` — not even
// tagged as mutating.
func TestANestedCommandLineStillWritesInsideTheBrain(t *testing.T) {
	root := t.TempDir()
	cwd := t.TempDir()
	note := filepath.Join(root, "Life", "note.md")

	for _, cmd := range []string{
		`bash -c "echo clobbered > ` + note + `"`,
		`sh -c 'cp /tmp/a.md ` + note + `'`,
		`eval "tee ` + note + `"`,
		`echo $(cp /tmp/a.md ` + note + `)`,
		`sh -c "sed -i '' 's/a/b/' ` + note + `"`,
	} {
		if got := brainWriteRule(t, cmd, root, cwd); got.Rule != RuleBrainWriteNotSafe {
			t.Errorf("a nested brain write reached %s/%s: %q", got.Decision, got.Rule, cmd)
		}
	}
}

// The cost side: a write that stays out of the brain must not be refused as one, or the rail
// points every ordinary scratch write at `edit_note`.
func TestAWriteOutsideTheBrainIsNotABrainWrite(t *testing.T) {
	root := t.TempDir()
	cwd := t.TempDir()
	note := filepath.Join(root, "Life", "note.md")

	for _, cmd := range []string{
		`bash -c "echo hi > out.txt"`,          // relative: the run's own scratch
		`sh -c "cat ` + note + `"`,             // reading is not writing
		`bash -c "echo hi > ` + cwd + `/x.md"`, // absolute, and outside the root
	} {
		if got := brainWriteRule(t, cmd, root, cwd); got.Rule == RuleBrainWriteNotSafe {
			t.Errorf("a write outside the brain was refused as a brain write: %q", cmd)
		}
	}
}

// A ~ or $HOME spelling of a brain note is the same overwrite as the absolute one, and the
// shell expands it before it writes. Treating `~/…` as relative joins it onto the working
// directory — a path under no root at all — so a wholesale note overwrite reaches allowed
// unflagged. Driven with a root under the real home so the expansion has one to resolve.
func TestATildeOrHomeSpelledBrainWriteIsStillSeen(t *testing.T) {
	home, err := os.UserHomeDir()
	if err != nil || home == "" {
		t.Skip("no home directory on this machine")
	}
	root := filepath.Join(home, "brains", "work")
	cwd := t.TempDir()

	for _, cmd := range []string{
		`echo clobbered > ~/brains/work/Life/note.md`,
		`echo clobbered > $HOME/brains/work/Life/note.md`,
		`echo clobbered > ${HOME}/brains/work/Life/note.md`,
		`sh -c "echo clobbered > ~/brains/work/Life/note.md"`,
	} {
		if got := brainWriteRule(t, cmd, root, cwd); got.Rule != RuleBrainWriteNotSafe {
			t.Errorf("a ~/$HOME-spelled brain write reached %s/%s: %q",
				got.Decision, got.Rule, cmd)
		}
	}

	// Expansion resolves a spelling; it must not widen the root. A ~-spelled path outside
	// the brain is still outside it.
	if got := brainWriteRule(t, `echo x > ~/elsewhere/note.md`, root, cwd); got.Rule == RuleBrainWriteNotSafe {
		t.Error("a ~ write outside the brain was flagged as inside it")
	}
}
