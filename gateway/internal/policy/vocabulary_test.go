package policy

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

// THE VOCABULARY, AS A CONTRACT BOTH SIDES READ.
//
// Every id here reaches the audit log, the Audit screen and — for the ones that pause — an
// approval card. The control plane keeps a plain-English sentence per id, and that table
// drifted in both directions at once: a rule reaching a person as a bare code, and three
// sentences describing mechanisms that had been deleted, indistinguishable from the live
// ones.
//
// `gateway/testdata/gateway-rules.json` is what the two sides agree on. This half asserts the
// gateway's own lists are exactly that file; the Python half asserts every line has a
// sentence and that no sentence describes a line that is not there. Neither can see the
// other's drift, which is why the file is between them rather than a check on one side.
func TestTheRuleVocabularyIsTheContractBothSidesRead(t *testing.T) {
	path := filepath.Join("..", "..", "testdata", "gateway-rules.json")
	body, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("reading the shared vocabulary: %v", err)
	}
	var fixture struct {
		IDs []string `json:"ids"`
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared vocabulary: %v", err)
	}

	mine := append(AllRuleIDs(), outcomeRuleIDs()...)
	sort.Strings(mine)
	want := append([]string(nil), fixture.IDs...)
	sort.Strings(want)

	if strings.Join(mine, "\n") != strings.Join(want, "\n") {
		t.Errorf("the gateway's rule ids and the shared contract disagree.\n"+
			"--- the gateway says ---\n%s\n--- the contract says ---\n%s\n\n"+
			"A rule added here without a line there reaches a person as a bare code; a line "+
			"there with nothing to produce it is a sentence about a mechanism that is gone.",
			strings.Join(mine, "\n"), strings.Join(want, "\n"))
	}
}

// outcomeRuleIDs is this package's own list, now that it owns the declarations.
//
// It mirrored `audit.OutcomeRuleIDs` by hand, because the audit package imports this one and
// a test reaching back the other way would make the cycle real. The mirror is gone with the
// duplication: the ids are declared beside every other id, and the audit package reads them
// from here.
func outcomeRuleIDs() []string { return OutcomeRuleIDs() }

// NO FILE BUT THIS PACKAGE'S OWN DECLARATIONS HOLDS A RULE ID AS A LITERAL.
//
// "An id is the stable name of a decision, and must never be spelled twice" is the first
// sentence of `rules.go`, and three ids were spelled twice anyway: `"broker-dispatch"` at two
// sites in the audit package, and `connector-ticket-spent` as its own constant in
// `cmd/gateway`. A second spelling is how a rule comes to have two names, one of which
// nobody is counting — and the ids written most often were the ones outside the list that
// says what this gateway can say.
//
// The sweep reads the CONTRACT rather than this package's constants, so it covers an id
// whichever side introduced it.
func TestNoFileOutsideTheDeclarationsSpellsARuleID(t *testing.T) {
	ids := contractRuleIDs(t)

	// `rules.go` is where they are declared. This file quotes them to say so. Test files are
	// where a property is asserted BY NAME, which is the point of an id being stable — a
	// test that could not name the rule it is about would be asserting on a variable.
	declarations := map[string]bool{
		filepath.Join("internal", "policy", "rules.go"):           true,
		filepath.Join("internal", "policy", "vocabulary_test.go"): true,
	}

	root := filepath.Join("..", "..")
	var findings []string
	err := filepath.WalkDir(root, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() || !strings.HasSuffix(path, ".go") {
			return err
		}
		rel := strings.TrimPrefix(path, root+string(filepath.Separator))
		if declarations[rel] || strings.HasSuffix(rel, "_test.go") {
			return nil
		}
		body, readErr := os.ReadFile(path)
		if readErr != nil {
			return readErr
		}
		for i, line := range strings.Split(string(body), "\n") {
			code, _, _ := strings.Cut(line, "//")
			for _, id := range ids {
				if strings.Contains(code, `"`+id+`"`) {
					findings = append(findings, fmt.Sprintf("%s:%d spells %q",
						filepath.ToSlash(rel), i+1, id))
				}
			}
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walking the module: %v", err)
	}
	if len(findings) > 0 {
		t.Errorf("%d rule id(s) are spelled outside the one file that declares them:\n  %s\n\n"+
			"Use the constant. A literal here is a second name for one decision, and the "+
			"audit log groups by whichever one happened to be written.",
			len(findings), strings.Join(findings, "\n  "))
	}
}

// contractRuleIDs is every id both sides of this boundary agree exists.
func contractRuleIDs(t *testing.T) []string {
	t.Helper()
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "gateway-rules.json"))
	if err != nil {
		t.Skipf("the shared vocabulary is not in this tree: %v", err)
	}
	var doc struct {
		IDs []string `json:"ids"`
	}
	if err := json.Unmarshal(body, &doc); err != nil {
		t.Fatalf("parsing the shared vocabulary: %v", err)
	}
	if len(doc.IDs) == 0 {
		t.Fatal("the shared vocabulary is empty, so this sweep would pass over anything")
	}
	return doc.IDs
}
