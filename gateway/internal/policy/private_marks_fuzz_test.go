package policy

import (
	"encoding/json"
	"os"
	"slices"
	"testing"
)

// FUZZED STRINGS TOKENISE ALIKE ON BOTH SIDES: tests/memory/test_private_marks_fuzz.py writes strings with the tokens the console's tokeniser made of
// each, and the ID values it marks (class `i`), and runs this test over them, so a text one side splits differently from the other fails here and not
// in a card nobody can explain.
func TestFuzzedStringsTokeniseLikeTheConsole(t *testing.T) {
	path := os.Getenv("PRIVATE_MARKS_FUZZ")
	if path == "" {
		t.Skip("run by tests/memory/test_private_marks_fuzz.py, which writes the strings")
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Text   string   `json:"text"`
		Tokens []string `json:"tokens"`
		IDs    []string `json:"ids"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	if len(cases) < 10000 {
		t.Fatalf("%d strings; a parity check over fewer than 10,000 reads a file that is not the fuzz's", len(cases))
	}
	for _, c := range cases {
		got := []string{}
		for _, token := range tokenize(fold(c.Text)) {
			got = append(got, string(token))
		}
		if !slices.Equal(got, c.Tokens) {
			t.Fatalf("%q: the sentinel's tokens are %q, the console's %q", c.Text, got, c.Tokens)
		}
		ids := []string{}
		idValues(c.Text, func(id []byte) bool { ids = append(ids, string(id)); return true })
		if !slices.Equal(ids, c.IDs) {
			t.Fatalf("%q: the sentinel's ID values are %q, the console's %q", c.Text, ids, c.IDs)
		}
	}
}
