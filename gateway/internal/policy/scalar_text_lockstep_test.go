package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// A NUMBER A PLUGIN RETURNED IS ONE STRING WITH THE NUMBER A CALL SENDS BACK (gateway/testdata/scalar-text.json). Core posts the literal as the plugin
// wrote it and numberText spells it; a call's argument is scalarText over the float64 Go decodes it to. Each row's `text` is what Go writes for `raw`.
func TestScalarTextIsWhatTheLockstepFixtureSays(t *testing.T) {
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "scalar-text.json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Cases []struct{ Raw, Text string }
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatal(err)
	}
	if len(fixture.Cases) < 50 {
		t.Fatalf("the fixture holds %d cases; a fixture that has shrunk pins nothing", len(fixture.Cases))
	}
	for _, c := range fixture.Cases {
		var v any
		if err := json.Unmarshal([]byte(c.Raw), &v); err != nil {
			t.Errorf("%s is no JSON: %v", c.Raw, err)
			continue
		}
		if got := scalarText(v); got != c.Text {
			t.Errorf("scalarText of the JSON literal %s is %q, the fixture says %q", c.Raw, got, c.Text)
		}
		if _, isBool := v.(bool); isBool {
			continue
		}
		if got, ok := numberText(c.Raw); !ok || got != c.Text {
			t.Errorf("numberText of the posted literal %s is %q (%v), the fixture says %q", c.Raw, got, ok, c.Text)
		}
	}
}

func TestNumberTextKeepsNoLiteralAFloatCannotHold(t *testing.T) {
	for _, raw := range []string{"1e999", "-1e999", "NaN", "Infinity", "null", "true", `"1"`, "[1]", "1 2", "", "0x10"} {
		if got, ok := numberText(raw); ok {
			t.Errorf("numberText(%q) kept %q", raw, got)
		}
	}
}
