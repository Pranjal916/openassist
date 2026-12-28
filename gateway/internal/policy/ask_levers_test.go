package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"testing"
)

// THE LEVER ROWS ARE THE FAMILIES THIS FILE VALIDATES, AS A CONTRACT BOTH SIDES READ (docs/specs/3-gateway.md, "Ask levers"). `testdata/ask-levers.json` names each family and the
// words it takes; this half asserts validateAsk accepts exactly those and no family beside them, and the Python half asserts the Settings rows are those families
// and offer nothing the gateway would refuse. A lever the console draws that the gateway does not know is a switch that does nothing, and the gateway refuses to load
// an overlay carrying a word it does not know.
func TestTheAskFamiliesAreTheContractBothSidesRead(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "ask-levers.json"))
	if err != nil {
		t.Fatalf("reading the shared lever contract: %v", err)
	}
	var contract struct {
		Families map[string][]string `json:"families"`
	}
	if err := json.Unmarshal(raw, &contract); err != nil {
		t.Fatalf("parsing the shared lever contract: %v", err)
	}
	var mine, theirs []string
	for family := range askFamilies {
		mine = append(mine, family)
	}
	for family := range contract.Families {
		theirs = append(theirs, family)
	}
	sort.Strings(mine)
	sort.Strings(theirs)
	if !slices.Equal(mine, theirs) {
		t.Errorf("the gateway's families are %v and the contract's are %v", mine, theirs)
	}
	for family, words := range contract.Families {
		for _, word := range []string{PostureAsk, PostureDeny, PosturePark, "allow", "", "yes"} {
			err := validateAsk(map[string]string{family: word})
			if accepted := slices.Contains(words, word); (err == nil) != accepted {
				t.Errorf("validateAsk(%s=%q) = %v, but the contract says the family takes %v", family, word, err, words)
			}
		}
	}
	if err := validateAsk(map[string]string{"upload": PostureDeny}); err == nil {
		t.Error("a family the contract does not name was accepted")
	}
}
