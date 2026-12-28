package digest

import (
	"strings"
	"testing"
)

// The package's tests run with the shipped value; production gets it from policy.json.
func init() {
	if err := SetMaxActionLen(16384); err != nil {
		panic(err)
	}
}

// The setter refuses a bound shorter than the audit line, and the bound it holds is the one
// Action cuts at: a card is longer under a larger bound, equal to it at most.
func TestSetMaxActionLenBoundsTheCard(t *testing.T) {
	t.Cleanup(func() { _ = SetMaxActionLen(16384) })
	if err := SetMaxActionLen(maxDigestLen - 1); err == nil || !strings.Contains(err.Error(), "max_action_len") {
		t.Fatalf("a bound under the audit line was accepted or unnamed: %v", err)
	}
	if got := maxActionLen(); got != 16384 {
		t.Fatalf("a refused value changed the bound to %d", got)
	}
	long := map[string]any{"command": strings.Repeat("x", 5000)}
	if err := SetMaxActionLen(2000); err != nil {
		t.Fatal(err)
	}
	small := Action("Bash", long)
	if err := SetMaxActionLen(8000); err != nil {
		t.Fatal(err)
	}
	big := Action("Bash", long)
	// A card of eighty rows says it continues, on a row of its own above the command.
	if len(small) != 2000 || len(stripFrame(big)) != 5000 || len(big) != 5000+len(continuesNotice)+1 {
		t.Errorf("card lengths = %d under 2000 and %d under 8000", len(small), len(big))
	}
}
