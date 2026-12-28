package digest

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The other half of tests/contract/test_effect_table_lockstep.py (its send-rendering cases). Both read one fixture, so a
// change to either renderer's composition turns one of the two suites red. See the "why"
// block inside the fixture itself.

type sendCase struct {
	Name  string         `json:"name"`
	Tool  string         `json:"tool"`
	Input map[string]any `json:"input"`
	Want  string         `json:"want"`
}

func loadSendCases(t *testing.T) []sendCase {
	t.Helper()
	path := filepath.Join("..", "..", "testdata", "send-rendering.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("reading the shared fixture %s: %v", path, err)
	}
	var parsed struct {
		Cases []sendCase `json:"cases"`
	}
	if err := json.Unmarshal(data, &parsed); err != nil {
		t.Fatalf("parsing %s: %v", path, err)
	}
	// A fixture that has quietly become empty passes both suites forever.
	if len(parsed.Cases) < 6 {
		t.Fatalf("only %d cases in the shared fixture", len(parsed.Cases))
	}
	return parsed.Cases
}

func TestTheApprovalCardRendersASendTheWayTheTraceDoes(t *testing.T) {
	for _, c := range loadSendCases(t) {
		if got := Of(c.Tool, c.Input); got != c.Want {
			t.Errorf("%s\n  got:  %q\n  want: %q\n\nThis expectation is shared with "+
				"core/inference/toolsummary.py. If the new rendering is the right one, "+
				"change the fixture — which turns the Python suite red until it is "+
				"changed too, and that is the point of the file.", c.Name, got, c.Want)
		}
	}
}

// The other half of tests/contract/test_input_fingerprint_lockstep.py, on the same shared-fixture
// terms as the send-rendering pair above — with a sharper reason to exist: an owner who
// EDITS an approval has its fingerprint minted by core's Python twin
// (core/util/fingerprint.py) and spent by InputSHA256 here, over the arguments the
// resumed model re-issues. These cases are the proof the two encoders produce the same
// bytes; a composition change on either side turns exactly one suite red.
func TestInputFingerprintMatchesTheSharedFixture(t *testing.T) {
	path := filepath.Join("..", "..", "testdata", "input-fingerprint.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("reading the shared fixture %s: %v", path, err)
	}
	var parsed struct {
		Cases []struct {
			Name  string         `json:"name"`
			Tool  string         `json:"tool"`
			Input map[string]any `json:"input"`
			Ns    string         `json:"ns"`
			Cwd   string         `json:"cwd"`
			Want  string         `json:"want"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(data, &parsed); err != nil {
		t.Fatalf("parsing %s: %v", path, err)
	}
	if len(parsed.Cases) < 6 {
		t.Fatalf("only %d cases in the shared fixture", len(parsed.Cases))
	}
	for _, c := range parsed.Cases {
		ctx := Context{Ns: c.Ns, Cwd: c.Cwd}
		if got := InputSHA256(c.Tool, c.Input, ctx); got != c.Want {
			t.Errorf("%s: InputSHA256(%q, …, %+v) = %s, fixture wants %s",
				c.Name, c.Tool, ctx, got, c.Want)
		}
	}
}

// The card of a call with no arguments is one spelling on both sides, and the preview case in decision-mac.json that the door verifies is
// over the fingerprint of that call as this package computes it.
func TestTheNoArgumentsCardAndItsFingerprintAreWhatTheDoorPins(t *testing.T) {
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "decision-mac.json"))
	if err != nil {
		t.Fatalf("reading the shared fixture: %v", err)
	}
	var fixture struct {
		NoArguments  string `json:"no_arguments"`
		PreviewCases []struct {
			Name    string `json:"name"`
			Tool    string `json:"tool"`
			Action  string `json:"action"`
			Content string `json:"content_sha256"`
		} `json:"preview_cases"`
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared fixture: %v", err)
	}
	if fixture.NoArguments != NoArguments {
		t.Errorf("the gateway says %q, the door %q: the tag over the card fails if they differ", NoArguments, fixture.NoArguments)
	}
	found := false
	for _, c := range fixture.PreviewCases {
		if !strings.HasPrefix(c.Name, "a tool that takes no arguments") {
			continue
		}
		found = true
		if want := InputSHA256(c.Tool, nil, Context{Ns: "work", Cwd: "/data/scratch/run-1"}); c.Content != want {
			t.Errorf("%s: the fixture's fingerprint is %s, this package computes %s", c.Name, c.Content, want)
		}
		if !strings.HasPrefix(c.Action, NoArguments) {
			t.Errorf("%s: the action %q does not open with the card", c.Name, c.Action)
		}
	}
	if !found {
		t.Error("no preview case for a call with no arguments in the shared fixture")
	}
}
