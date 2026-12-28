package digest

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// The other half of tests/security/test_card_characters.py: both read gateway/testdata/card-characters.json, so a change to what either
// side spells out turns one of the two suites red.
func TestACardSpellsOutWhatActsAndWhatLooksAlikeAsTheSharedFixtureSays(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "card-characters.json"))
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Notice string `json:"notice"`
		Cases  []struct {
			Name, Kind, Text, Want string
			Lookalike              bool
		} `json:"cases"`
	}
	if err := json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	if fixture.Notice != LookalikeNotice {
		t.Errorf("the fixture's notice is %q, the gateway's %q", fixture.Notice, LookalikeNotice)
	}
	if len(fixture.Cases) < 36 {
		t.Fatalf("only %d cases in the shared fixture", len(fixture.Cases))
	}
	for _, c := range fixture.Cases {
		read := visible
		switch c.Kind {
		case "host":
			read = HostField
		case "path":
			read = PathField
		}
		got, alike := read(c.Text)
		if got != c.Want || alike != c.Lookalike {
			t.Errorf("%s: got %q (lookalike %v), want %q (%v)", c.Name, got, alike, c.Want, c.Lookalike)
		}
		if again, _ := read(got); again != got {
			t.Errorf("%s: spelling out twice changes it: %q", c.Name, again)
		}
	}
}
