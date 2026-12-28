package digest

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE WORDS THAT SAY A CALL CARRIES NO ARGUMENTS ARE REACHABLE ONLY FROM AN EMPTY INPUT. They are plain text, and a salient string
// argument prints bare, so a model could write them as one (or something that draws like them: a combining mark, a filler, another script's
// letter, fullwidth parentheses, one more space) and draw a signed card that states a fact about the call that is false, holding the rest of
// its text below the fold. Spellings cannot be listed, so it is decided by shape (`needsOwnOpener`). `gateway/testdata/no-arguments-card.json`
// is read by this test and by tests/security/test_zero_argument_card.py, which holds the door's rendering (`_rendered`) to the same cases.
type noArgumentsCase struct {
	Name  string         `json:"name"`
	Tool  string         `json:"tool"`
	Input map[string]any `json:"input"`
	Card  string         `json:"card"`
}

func loadNoArgumentsCases(t *testing.T) (empty, never, plain, readable []noArgumentsCase) {
	t.Helper()
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "no-arguments-card.json"))
	if err != nil {
		t.Fatalf("reading the shared fixture: %v", err)
	}
	var fixture struct {
		NoArguments string            `json:"no_arguments"`
		Empty       []noArgumentsCase `json:"empty"`
		Never       []noArgumentsCase `json:"never"`
		Plain       []noArgumentsCase `json:"plain"`
		Readable    []noArgumentsCase `json:"readable"`
	}
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared fixture: %v", err)
	}
	if fixture.NoArguments != NoArguments {
		t.Fatalf("the gateway says %q, the fixture %q", NoArguments, fixture.NoArguments)
	}
	if len(fixture.Empty) < 2 || len(fixture.Never) < 40 || len(fixture.Plain) < 3 || len(fixture.Readable) < 3 {
		t.Fatalf("the shared fixture holds %d empty, %d never, %d plain and %d readable cases", len(fixture.Empty), len(fixture.Never),
			len(fixture.Plain), len(fixture.Readable))
	}
	return fixture.Empty, fixture.Never, fixture.Plain, fixture.Readable
}

func TestOnlyAnEmptyInputDrawsTheCardOfACallWithNoArguments(t *testing.T) {
	empty, never, _, _ := loadNoArgumentsCases(t)
	for _, c := range empty {
		if got := Action(c.Tool, c.Input); got != NoArguments {
			t.Errorf("%s: the card is %q, want %q", c.Name, got, NoArguments)
		}
	}
	for _, c := range never {
		for name, lead := range map[string][]string{"no lead": nil, "a lead naming each argument": keysOf(c.Input)} {
			card := ActionLeading(c.Tool, c.Input, lead)
			label := c.Name + ", " + name
			if needsOwnOpener(card) || card == NoArguments {
				t.Errorf("%s: the card of a call that carries arguments opens with a row nobody can be sure of:\n%.200q", label, card)
			}
			if strings.TrimSpace(card) == "" {
				t.Errorf("%s: the card is blank", label)
			}
			if len(card) > maxActionLen() {
				t.Errorf("%s: the card is %d bytes, over the bound", label, len(card))
			}
			// Blank-only arguments still read as arguments: the card names each of them.
			if allBlank(c.Input) {
				for key := range c.Input {
					if !strings.Contains(card, key) {
						t.Errorf("%s: the card does not name its blank argument %q:\n%.300q", label, key, card)
					}
				}
			}
			// Without a lead, what a model wrote never opens the card: the call's own tool(keys) line does, wherever the shape was not plain.
			if len(lead) == 0 && !strings.HasPrefix(stripFrame(card), c.Tool+"(") && !allBlank(c.Input) {
				t.Errorf("%s: the card does not open with the call's own tool(keys) line:\n%.200q", label, card)
			}
		}
		if omitted, cut, clash := CardGap(c.Tool, c.Input, nil, "", false); len(omitted)+len(cut)+len(clash) != 0 {
			t.Errorf("%s: the card is a gap: %v %v %v", c.Name, omitted, cut, clash)
		}
	}
}

// The rule is a shape, not a gag: ordinary text is shown as it was, and a value in another script is shown whole, with the call's own line above it.
func TestAnOrdinaryValueIsStillShownAndANonEnglishOneOnlyGainsALine(t *testing.T) {
	_, _, plain, readable := loadNoArgumentsCases(t)
	for _, c := range plain {
		if got := Action(c.Tool, c.Input); got != c.Card {
			t.Errorf("%s: the card is %q, want it as it was, %q", c.Name, got, c.Card)
		}
	}
	for _, c := range readable {
		card := Action(c.Tool, c.Input)
		first, rest, _ := strings.Cut(card, "\n")
		if !strings.HasPrefix(first, c.Tool+"(") {
			t.Errorf("%s: the card does not open with the call's own line: %q", c.Name, first)
		}
		for _, value := range c.Input {
			if !strings.Contains(rest, value.(string)) {
				t.Errorf("%s: the value is not shown whole below the line: %q", c.Name, card)
			}
		}
	}
}

// What makes a row plain, row by row, so a change to the rule is a change to this table.
func TestWhatNeedsItsOwnOpener(t *testing.T) {
	for text, want := range map[string]bool{
		"ls -la": false, "cat /etc/hosts | wc -l": false, "\t  indented": false, "weather\n(no arguments)": false, "\n\nplain after blanks": false,
		"(cd /tmp && ls)": true, "  (indented paren": true, "": true, "   \n \t": true,
		"caf\u00e9": true, "\u0345x": true, "\u3164\nplain": true, "\u2800\nplain": true, "plain\u200b": true, "\rplain": true, "\x08plain": true,
		"\n(no arguments)": true, "( no arguments)": true, "\uff08no arguments\uff09": true,
	} {
		if got := needsOwnOpener(text); got != want {
			t.Errorf("needsOwnOpener(%q) = %v, want %v", text, got, want)
		}
	}
}

func keysOf(input map[string]any) []string {
	keys := make([]string, 0, len(input))
	for key := range input {
		keys = append(keys, key)
	}
	return keys
}

// allBlank reports an input whose every value is null or only whitespace: the arguments a card has nothing to print for.
func allBlank(input map[string]any) bool {
	for _, value := range input {
		switch v := value.(type) {
		case nil:
		case string:
			if strings.TrimSpace(v) != "" {
				return false
			}
		default:
			return false
		}
	}
	return len(input) > 0
}
