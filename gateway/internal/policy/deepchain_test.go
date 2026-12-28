package policy

import (
	"path/filepath"
	"strings"
	"testing"
	"time"

	"openassist/gateway/internal/plugintest"
)

// behind nine `strace sem` or thirteen `flock l sg g strace`, the reader gave up at its nesting bound, and a write into the data folder, onto policy.json or into a brain note
// spelled without a literal `brains` was asked about instead of refused. Each sg or sem operand is now read at its own level, within the wrapper chain's bound, so the write at the end of
// the chain meets the refusal it meets on its own. These are a review's 80 lines, each decided in under 100 ms.
func TestADeepSgOrSemChainKeepsTheDataAndBrainRefusals(t *testing.T) {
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
	sem9, sem20, sg13 := strings.Repeat("strace sem ", 9), strings.Repeat("strace sem ", 20), strings.Repeat("flock l sg g strace ", 13)
	var lines []string
	for _, brain := range []string{
		data + "/brain''s", data + `/brai"n"s`, data + `/brain\s`, data + "/brain?", data + "/brain[s]", data + "/brain*", data + "/b*s", "../../brain''s", "../../br?ins",
		data + "/'brains'", data + "/brain$'s'", data + "/brain${x}s",
	} {
		note := brain + "/work/note.md"
		for _, prefix := range []string{sem9, sg13, sem20} {
			lines = append(lines, prefix+"cp a "+note, prefix+"tee "+note)
		}
	}
	for _, target := range []string{data + "/x", data + "/policy.json", data + "/brains", data + "/../data/x"} {
		lines = append(lines, sem9+"cp a "+target, sg13+"cp a "+target)
	}
	if len(lines) != 80 {
		t.Fatalf("%d lines, want the review's 80", len(lines))
	}
	// A line that moves into a brain and writes where it cannot be placed was refused by the word-by-word reading of a line past the bound; read now, it is refused by where it moves.
	lines = append(lines, "cd "+data+"/brains/work && "+sem9+"cp a note.md", "cd "+data+"/brains/work && cp a note.md")
	for _, command := range lines {
		var got Decision
		took := bestOf3(func() {
			ForgetSpentApprovals()
			got = p.Authorize(ToolCall{TraceID: "t", SpanID: "1", Ns: "work", Tool: "Bash", Cwd: cwd, ToolInput: map[string]any{"command": command}})
		})
		if took > wall(100*time.Millisecond) {
			t.Errorf("%q took %v", command, took)
		}
		if got.Decision != DecisionDeny {
			t.Errorf("%q reached %s/%s, want a refusal", command, got.Decision, got.Rule)
		}
	}
}
