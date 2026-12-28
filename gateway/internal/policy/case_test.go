package policy

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// A brain note overwritten through a spelling the containment check could not read.
//
// macOS is case-insensitive by default, so ".../data/Brains/work/note.md" and
// ".../data/brains/work/note.md" are the same file while comparing unequal. The shell
// lane is where that bites: paths.ExtractAll has no "command" key, so the
// path-outside-namespace rule never runs for a Bash call, and isBrainWrite is the only
// thing between a redirect and an owner note. It answered false for the shifted spelling,
// nothing paused, and the note was gone with no card and no road back.
//
// The same shift was already known one package away -- shell.go folds command words for
// exactly this reason, because /usr/bin/Curl runs curl -- and the reasoning was never
// carried to paths.
func TestACaseShiftedBrainPathIsStillABrainWrite(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)

	p := &Policy{
		Version:           1,
		Allow:             []string{"Bash", "Write"},
		PauseIrreversible: false,
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}

	exact := filepath.Join(dataDir, "brains", "work", "note.md")
	shifted := filepath.Join(dataDir, "Brains", "Work", "note.md")

	for _, target := range []string{exact, shifted} {
		got := p.Authorize(ToolCall{
			Ns: "work", Tool: "Bash", Cwd: dataDir,
			ToolInput: map[string]any{"command": "echo clobbered " + string(rune(62)) + " " + target},
		})
		if got.Decision != DecisionDeny || got.Rule != "brain-write-not-through-safe-write" {
			t.Errorf("a redirect into the brain reached %s/%s for %q -- the safe-write rail "+
				"did not see it", got.Decision, got.Rule, target)
		}
	}
}

// The other half of the same bug: the rail that stops a run rewriting the rules it is
// being judged by compared source paths with an exact map lookup.
func TestACaseShiftedPolicyPathIsStillASelfWrite(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)

	source := filepath.Join(dataDir, "config", "policy.json")
	p := &Policy{
		Version: 1,
		Allow:   []string{"Bash", "Write"},

		PauseIrreversible: false,
		Sources:           []string{source},
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}

	shifted := filepath.Join(dataDir, "Config", "Policy.json")
	for _, target := range []string{source, shifted} {
		got := p.Authorize(ToolCall{
			Ns: "work", Tool: "Write", Cwd: dataDir,
			ToolInput: map[string]any{"file_path": target},
		})
		if got.Decision != DecisionDeny || got.Rule != "policy-file-not-writable" {
			t.Errorf("a write to the policy file reached %s/%s for %q",
				got.Decision, got.Rule, target)
		}
	}
}

// A brain note overwritten through a link the containment check could not see.
//
// `ln` is an audited pattern, so creating the link flows without a tap. Every check after
// that compared the SPELLING: ".../scratch/run-1/b/note.md" sits comfortably inside the
// granted scratch root, brainsOnly excludes scratch by construction, and isIrreversible
// agreed it was not a brain path -- so a Write through the link reached allow/allowed and
// landed in the brain, past safe_write and past the sha compare-and-swap.
//
// Driven against a real link on a real filesystem rather than a fixture that describes one:
// the whole defect was that the string looked right.
func TestAWriteThroughAScratchLinkIntoTheBrainIsStillABrainWrite(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)

	brain := filepath.Join(dataDir, "brains", "work")
	runDir := filepath.Join(dataDir, "scratch", "run-1")
	for _, d := range []string{brain, runDir} {
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	link := filepath.Join(runDir, "b")
	if err := os.Symlink(brain, link); err != nil {
		t.Fatal(err)
	}

	p := &Policy{
		Version:           1,
		Allow:             []string{"Bash", "Write"},
		IrreversibleTools: []string{"Write"},
		PauseIrreversible: false,
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}

	got := p.Authorize(ToolCall{
		Ns: "work", Tool: "Write", Cwd: runDir,
		ToolInput: map[string]any{"file_path": filepath.Join(link, "note.md")},
	})
	if got.Decision != DecisionDeny || got.Rule != "brain-write-not-through-safe-write" {
		t.Errorf("a write through a scratch link into the brain reached %s/%s",
			got.Decision, got.Rule)
	}

	got = p.Authorize(ToolCall{
		Ns: "work", Tool: "Bash", Cwd: runDir,
		ToolInput: map[string]any{
			"command": "echo clobbered " + string(rune(62)) + " " + filepath.Join(link, "note.md"),
		},
	})
	if got.Decision != DecisionDeny || got.Rule != "brain-write-not-through-safe-write" {
		t.Errorf("a redirect through a scratch link into the brain reached %s/%s",
			got.Decision, got.Rule)
	}

	// AND THE OTHER DIRECTION, which is the half a fix like this gets wrong: an ordinary
	// scratch write must still flow. Resolving was the easy part -- resolving only ONE side
	// of the comparison reported a path as lying outside a root it was equal to, because
	// /var is a link to /private/var on this platform.
	got = p.Authorize(ToolCall{
		Ns: "work", Tool: "Write", Cwd: runDir,
		ToolInput: map[string]any{"file_path": filepath.Join(runDir, "out.json")},
	})
	if got.Decision != DecisionAllow {
		t.Errorf("an ordinary scratch write stopped flowing: %s/%s -- %s",
			got.Decision, got.Rule, got.Reason)
	}
}

// A link pointing OUT of the granted set is refused, not admitted because its spelling sits
// inside scratch. This is why containment compares resolved to resolved rather than taking
// whichever of the two answers is comfortable.
func TestAScratchLinkPointingOutsideTheGrantIsRefused(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)
	outside := t.TempDir()

	runDir := filepath.Join(dataDir, "scratch", "run-1")
	if err := os.MkdirAll(runDir, 0o755); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(runDir, "out")
	if err := os.Symlink(outside, link); err != nil {
		t.Fatal(err)
	}

	p := &Policy{
		Version:           1,
		Allow:             []string{"Write"},
		IrreversibleTools: []string{"Write"},
		PauseIrreversible: false,
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}
	got := p.Authorize(ToolCall{
		Ns: "work", Tool: "Write", Cwd: runDir,
		ToolInput: map[string]any{"file_path": filepath.Join(link, "x.md")},
	})
	if got.Decision != DecisionDeny || got.Rule != "path-outside-namespace" {
		t.Errorf("a link out of the granted set reached %s/%s", got.Decision, got.Rule)
	}
}

// The self-write rail must not hang off the attention dial.
//
// writesPolicy extracts explicit paths whether or not `isIrreversible` agrees, because that
// helper answers "is this tool in irreversible_tools" -- a tunable list about which acts
// deserve a human, not a statement about what a tool does. The boundary that stops a run
// rewriting the rules it is judged by must not move when the dial moves (move_note left
// irreversible_tools and its to_path must stay in this check).
func TestTheSelfWriteRailDoesNotDependOnTheIrreversibleList(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)
	source := filepath.Join(dataDir, "config", "policy.json")

	p := &Policy{
		Version: 1,
		Allow:   []string{"Write", "move_note", "Read", "read_note"},
		// EMPTY ON PURPOSE. Nothing is deemed card-worthy, and the boundary must not care.
		IrreversibleTools: nil,
		PauseIrreversible: false,
		Sources:           []string{source},
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}

	for _, tc := range []struct {
		tool  string
		input map[string]any
	}{
		{"Write", map[string]any{"file_path": source}},
		// The destination argument specifically: a move ONTO the policy file.
		{"move_note", map[string]any{"path": "notes/a.md", "to_path": source}},
	} {
		got := p.Authorize(ToolCall{Ns: "work", Tool: tc.tool, Cwd: dataDir, ToolInput: tc.input})
		if got.Decision != DecisionDeny || got.Rule != "policy-file-not-writable" {
			t.Errorf("%s onto the policy file reached %s/%s with an empty irreversible list",
				tc.tool, got.Decision, got.Rule)
		}
	}

	// AND THE RAIL STILL PERMITS INSPECTION. An earlier version asked paths.Extract alone
	// and denied READING the policy file; a rail that blocks reading itself is one nobody
	// can verify. That is what the reader list keeps fixed.
	for _, tool := range []string{"Read", "read_note"} {
		got := p.Authorize(ToolCall{Ns: "work", Tool: tool, Cwd: dataDir,
			ToolInput: map[string]any{"file_path": source}})
		if got.Rule == "policy-file-not-writable" {
			t.Errorf("%s of the policy file was refused as a write to it", tool)
		}
	}
}

// A wrapper word that names a program (`strace`, a lock file called `sort`, a user called `git`) hid the file writer behind it from the write walk, so a copy into a brain
// note reached allow instead of the refusal it gets on master.
func TestAWrapperWordThatNamesAProgramStillHidesNoBrainWrite(t *testing.T) {
	dataDir := t.TempDir()
	t.Setenv("OPENASSIST_DATA_DIR", dataDir)
	p := &Policy{
		Version:           1,
		Allow:             []string{"Bash", "Write"},
		PauseIrreversible: false,
		Namespaces:        map[string]NamespacePolicy{"work": {}},
	}
	note := filepath.Join(dataDir, "brains", "work", "note.md")
	for _, command := range []string{"strace cp a " + note, "flock ./sort cp a " + note, "doas -u git tee " + note, "exec -a git tee " + note,
		strings.Repeat("strace ", 8) + "cp a " + note, strings.Repeat("strace ", 9) + "cp a " + note, strings.Repeat("strace ", 40) + "cp a " + note,
		// past the nesting bound: each sem or sg reads its operand as a nested line
		strings.Repeat("strace sem ", 9) + "cp a " + note, strings.Repeat("flock l sg g strace ", 13) + "cp a " + note,
		strings.Repeat("strace flock l nice env sem ", 20) + "cp a " + note, strings.Repeat("strace flock l nice env sem ", 20) + "tee " + note} {
		got := p.Authorize(ToolCall{Ns: "work", Tool: "Bash", Cwd: dataDir, ToolInput: map[string]any{"command": command}})
		if got.Decision != DecisionDeny || got.Rule != "brain-write-not-through-safe-write" {
			t.Errorf("%q reached %s/%s", command, got.Decision, got.Rule)
		}
	}
}

// An unread shell line (a parse error, a carriage return, past the nesting bound) is read word by word only for the brain refusal: its words are not writes the
// containment rule judges, so a network command on it is still refused by the network rule, as on master, rather than asked about a path.
func TestAnUnreadLineKeepsMastersRefusals(t *testing.T) {
	const data = "/openassist-attack/data"
	t.Setenv("OPENASSIST_DATA_DIR", data)
	t.Setenv("OPENASSIST_BRAINS_DIR", data+"/brains")
	policyDir := t.TempDir()
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(policyDir, "absent.json"))
	plugintest.Time().Install(t, policyDir)
	policyPath, _ := filepath.Abs(shippedPolicyPath)
	p, err := LoadPolicy(policyPath)
	if err != nil {
		t.Fatal(err)
	}
	cwd := data + "/scratch/run-1"
	decide := func(command string) Decision {
		ForgetSpentApprovals()
		return p.Authorize(ToolCall{TraceID: "t", SpanID: "1", Ns: "work", Tool: "Bash", Cwd: cwd, ToolInput: map[string]any{"command": command}})
	}
	for _, command := range []string{
		"/usr/bin/curl -s https://example.com; echo a\rb", "/usr/bin/ssh host uptime; echo a\rb", "curl -s https://example.com -o /tmp/x; echo a\rb",
		"echo $((1 + )); /usr/bin/curl https://example.com", " ; /usr/bin/curl x",
	} {
		if got := decide(command); got.Decision != DecisionDeny || got.Rule != RuleShellNetworkHasATool {
			t.Errorf("%q reached %s/%s, want the network refusal", command, got.Decision, got.Rule)
		}
	}
	note := data + "/brains/work/note.md"
	for _, command := range []string{strings.Repeat("strace sem ", 9) + "cp a " + note, "cp a " + note + "; echo a\rb"} {
		if got := decide(command); got.Decision != DecisionDeny || got.Rule != RuleBrainWriteNotSafe {
			t.Errorf("%q reached %s/%s, want the brain refusal", command, got.Decision, got.Rule)
		}
	}
}
