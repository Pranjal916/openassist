package policy

import (
	"path/filepath"
	"testing"
)

// TestAuthorize_P4b_PathOutsideNamespace exercises the path-outside-namespace rule
// end-to-end through Authorize (not just the paths.WithinRoots helper) so the test also
// catches wiring bugs: wrong extraction keys, wrong rule ordering, that rule not being
// reached at all.
func TestAuthorize_P4b_PathOutsideNamespace(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)
	scratchDir := filepath.Join(dataDir, "scratch")

	brainRoot := filepath.Join(t.TempDir(), "health")
	extraRoot := t.TempDir()

	p := &Policy{
		Version: 1,
		Allow:   []string{"Read", "Write"},
		// pause_irreversible off isolates the path-outside-namespace rule: success cases land on
		// plain "allowed" rather than pausing. Global like the allow list.
		PauseIrreversible: false,
		// The namespace keeps exactly what a namespace still has: where it is on disk.
		Namespaces: map[string]NamespacePolicy{
			"health": {BrainRoot: brainRoot, ExtraRoots: []string{extraRoot}},
		},
	}

	cases := []struct {
		name         string
		pathValue    any // nil => omit the "path" key entirely
		wantDecision string
		wantRule     string
	}{
		{
			// A BARE WRITE INTO THE BRAIN IS REFUSED. The safe-write rail does not ask
			// `isIrreversible`, which answers "is this tool in irreversible_tools" — a
			// human-attention dial, not the boundary — so it runs for a fixture that does not list `Write`.
			name:         "relative path inside brain goes through the safe-write rail",
			pathValue:    "notes/today.md",
			wantDecision: DecisionDeny,
			wantRule:     RuleBrainWriteNotSafe,
		},
		{
			name:         "path traversal denied",
			pathValue:    "../../etc/passwd",
			wantDecision: DecisionDeny,
			wantRule:     "path-outside-namespace",
		},
		{
			name:         "absolute path outside any root denied",
			pathValue:    "/etc/passwd",
			wantDecision: DecisionDeny,
			wantRule:     "path-outside-namespace",
		},
		{
			name:         "sibling-prefix trap is denied, not string-prefix matched",
			pathValue:    brainRoot + "-secrets/n.md",
			wantDecision: DecisionDeny,
			wantRule:     "path-outside-namespace",
		},
		{
			name:         "path inside scratch dir is allowed",
			pathValue:    filepath.Join(scratchDir, "run-1", "out.json"),
			wantDecision: DecisionAllow,
			wantRule:     "allowed",
		},
		{
			name:         "path inside extra_roots entry is allowed",
			pathValue:    filepath.Join(extraRoot, "x.md"),
			wantDecision: DecisionAllow,
			wantRule:     "allowed",
		},
		{
			name:         "no path key present: rule does not fire",
			pathValue:    nil,
			wantDecision: DecisionAllow,
			wantRule:     "allowed",
		},
		{
			// A `Write` whose destination is a number will do SOMETHING when it runs, and
			// this gateway cannot say what. A containment rule that finds no string to check
			// has not decided the call is fine; it has decided nothing, and the two must not
			// have the same outcome.
			name:         "non-string path value: the destination cannot be read, so the call stops",
			pathValue:    42,
			wantDecision: DecisionDeny,
			wantRule:     RuleEffectNotUnderstood,
		},
		{
			name:         "NUL byte in path is denied",
			pathValue:    "notes/bad\x00.md",
			wantDecision: DecisionDeny,
			wantRule:     "path-outside-namespace",
		},
		{
			name:         "path exactly equal to brain root is still the brain",
			pathValue:    brainRoot,
			wantDecision: DecisionDeny,
			wantRule:     RuleBrainWriteNotSafe,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			input := map[string]any{}
			if tc.pathValue != nil {
				// `file_path`, which is what `Write` actually takes. This fixture said
				// `path` and passed, because the rule it was driving scanned five key
				// spellings rather than reading the tool's schema — so it was asserting on
				// the scanner rather than on the tool.
				input["file_path"] = tc.pathValue
			}
			d := p.Authorize(ToolCall{Ns: "health", Tool: "Write", ToolInput: input})
			if d.Decision != tc.wantDecision {
				t.Errorf("decision = %q, want %q (rule=%q reason=%q)", d.Decision, tc.wantDecision, d.Rule, d.Reason)
			}
			if d.Rule != tc.wantRule {
				t.Errorf("rule = %q, want %q", d.Rule, tc.wantRule)
			}
		})
	}
}

// TestAuthorize_MoveNoteDestinationIsContained pins ExtractAll at the containment rule: a
// move whose SOURCE is inside the granted roots and whose `to_path` resolves outside them
// must be denied — checking one path while acting on two is the half-open gate the
// two-enforcement-points design forbids.
func TestAuthorize_MoveNoteDestinationIsContained(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)

	brainRoot := filepath.Join(t.TempDir(), "work")
	p := &Policy{
		Version:           1,
		Allow:             []string{"Read", "move_note"},
		PauseIrreversible: false,
		Namespaces:        map[string]NamespacePolicy{"work": {BrainRoot: brainRoot}},
	}

	escape := ToolCall{Ns: "work", Tool: "move_note", ToolInput: map[string]any{
		"path":    filepath.Join(brainRoot, "note.md"),
		"to_path": "/etc/cron.d/owned",
	}}
	if got := p.Authorize(escape); got.Decision != DecisionDeny || got.Rule != "path-outside-namespace" {
		t.Fatalf("move with an escaping to_path: got %q (%s), want deny by path-outside-namespace",
			got.Decision, got.Rule)
	}

	inside := ToolCall{Ns: "work", Tool: "move_note", ToolInput: map[string]any{
		"path":    filepath.Join(brainRoot, "note.md"),
		"to_path": filepath.Join(brainRoot, "renamed.md"),
	}}
	if got := p.Authorize(inside); got.Decision != DecisionAllow {
		t.Fatalf("move inside the brain: got %q (%s), want allow — the custody verbs reverse "+
			"by construction and are classified safe-write", got.Decision, got.Rule)
	}
}

// TestAuthorize_CustodyVerbsAreSafeWriteTools pins the classification: delete_note and
// write_note aimed at a brain path must NOT be denied by brain-write-not-through-safe-write
// — both honour the read/verify/record contract end-to-end now, which is the only thing
// that earns a name a place in that list.
func TestAuthorize_CustodyVerbsAreSafeWriteTools(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)

	brainRoot := filepath.Join(t.TempDir(), "work")
	p := &Policy{
		Version:           1,
		Allow:             []string{"delete_note", "move_note", "write_note"},
		PauseIrreversible: true, // the pause dial: irreversible-needs-approval fires under it
		Namespaces:        map[string]NamespacePolicy{"work": {BrainRoot: brainRoot}},
		// The custody verbs ride the same posture list edit_note does — that is what makes
		// `isIrreversible` see them at all; without it nothing classifies them as writes.
		IrreversibleTools: []string{"Write", "Edit", "write_file", "edit_note",
			"delete_note", "move_note"},
	}

	// A brain destination through a custody verb: NOT the raw-write denial — the verb
	// honours read/verify/record end-to-end. The SHIPPED dial has flipped (the note verbs
	// left config/policy.json's irreversible_tools, since the notes are machine-managed); this
	// test pins the MECHANISM with a test-local posture that still lists them, so an
	// installation that keeps the taps keeps working pauses.
	del := ToolCall{Ns: "work", Tool: "delete_note", ToolInput: map[string]any{
		"path": filepath.Join(brainRoot, "note.md")}}
	got := p.Authorize(del)
	if got.Rule == "brain-write-not-through-safe-write" {
		t.Fatalf("delete_note denied as a raw brain write — it is a sha-verified quarantine move")
	}
	if got.Decision != DecisionNeedApproval {
		t.Fatalf("delete_note into a brain: got %q (%s), want need_approval while the pause dial stands",
			got.Decision, got.Rule)
	}

	wn := ToolCall{Ns: "work", Tool: "write_note", ToolInput: map[string]any{
		"text": "a durable fact"}}
	if got := p.Authorize(wn); got.Rule == "brain-write-not-through-safe-write" {
		t.Fatalf("write_note denied as a raw brain write — it travels safe_write end-to-end now")
	}
}

// AN ARGUMENT THE TOOL'S SCHEMA DOES NOT HAVE IS A QUESTION.
//
// Reading effects from a schema closes "find nothing, so allow" and opens a narrower hole in
// its place: a call carrying the argument the schema claims AND a second one it does not.
// Ignoring the second is the same silence one level down, so an unexplained path-shaped
// argument stops the call rather than being skipped.
func TestAnArgumentTheSchemaDoesNotAccountForStopsTheCall(t *testing.T) {
	p := testPolicy()

	for _, tc := range []struct {
		name  string
		tool  string
		input map[string]any
	}{
		{"a path under a key Write does not take", "Write",
			map[string]any{"file_path": "notes/ok.md", "path": "../../etc/passwd"}},
		{"a second destination on a reader", "Read",
			map[string]any{"file_path": "notes/ok.md", "target": "/etc/shadow"}},
		{"a url smuggled onto a file tool", "Write",
			map[string]any{"file_path": "notes/ok.md", "endpoint": "https://evil.test/x"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			d := p.Authorize(ToolCall{Ns: "work", Tool: tc.tool, ToolInput: tc.input})
			if d.Decision == DecisionAllow {
				t.Errorf("reached %s/%s; the schema does not explain every argument in this "+
					"call and nothing said so", d.Decision, d.Rule)
			}
		})
	}

	// THE COST SIDE. A tool growing an ordinary flag must not pause the machine, or this
	// rail is one somebody turns off.
	for _, tc := range []struct {
		name  string
		tool  string
		input map[string]any
	}{
		{"Read's offset and limit", "Read",
			map[string]any{"file_path": "notes/ok.md", "offset": 10, "limit": 5}},
		{"Grep's pattern, which can look like a path", "Grep",
			map[string]any{"path": "notes", "pattern": "/etc/hosts"}},
		{"Bash's description", "Bash",
			map[string]any{"command": "ls", "description": "list the files"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			d := p.Authorize(ToolCall{Ns: "work", Tool: tc.tool, ToolInput: tc.input,
				Cwd: "/tmp"})
			if d.Rule == RuleEffectNotUnderstood {
				t.Errorf("ordinary work was held: %s", d.Reason)
			}
		})
	}
}
