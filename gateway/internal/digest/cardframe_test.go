package digest

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// THE ROWS THAT FRAME A CARD. The action box shows about ten rows and scrolls, and a card's rows are free text: `list labels`, thirty
// newlines and a payload is a card whose visible part is not the whole action. So a card that runs past its box says so on row one, and the
// readers that take one line of a card to say what it does skip the frame. `gateway/testdata/card-frame.json` is read by this test and by
// tests/security/test_card_frame.py, which holds the door's own rendering and the two readers to the same cases.
type cardFrameFixture struct {
	BoxRows      int    `json:"box_rows"`
	RowWidth     int    `json:"row_width"`
	Continues    string `json:"continues"`
	Shortened    string `json:"shortened"`
	GoesToPrefix string `json:"goes_to_prefix"`
	Rows         []struct {
		Text string `json:"text"`
		Rows int    `json:"rows"`
	} `json:"rows"`
	Overrun []struct {
		Name      string         `json:"name"`
		Tool      string         `json:"tool"`
		Input     map[string]any `json:"input"`
		Continues bool           `json:"continues"`
	} `json:"overrun"`
	Keys []struct {
		Name  string         `json:"name"`
		Tool  string         `json:"tool"`
		Input map[string]any `json:"input"`
		Head  string         `json:"head"`
	} `json:"keys"`
}

func loadCardFrame(t *testing.T) cardFrameFixture {
	t.Helper()
	body, err := os.ReadFile(filepath.Join("..", "..", "testdata", "card-frame.json"))
	if err != nil {
		t.Fatalf("reading the shared fixture: %v", err)
	}
	var fixture cardFrameFixture
	if err := json.Unmarshal(body, &fixture); err != nil {
		t.Fatalf("parsing the shared fixture: %v", err)
	}
	if len(fixture.Rows) < 10 || len(fixture.Overrun) < 8 || len(fixture.Keys) < 2 {
		t.Fatalf("the shared fixture holds %d rows, %d overrun and %d keys cases", len(fixture.Rows), len(fixture.Overrun), len(fixture.Keys))
	}
	return fixture
}

func TestTheFrameIsTheWordsAndTheBoxTheDoorPins(t *testing.T) {
	fixture := loadCardFrame(t)
	if fixture.Continues != continuesNotice || fixture.Shortened != cutNotice || fixture.GoesToPrefix != goesToPrefix {
		t.Errorf("the gateway's frame rows differ from the fixture's: %q %q %q", continuesNotice, cutNotice, goesToPrefix)
	}
	if fixture.BoxRows != boxRows || fixture.RowWidth != rowWidth {
		t.Errorf("the floor is %d rows of %d columns here and %d of %d in the fixture", boxRows, rowWidth, fixture.BoxRows, fixture.RowWidth)
	}
	for _, c := range fixture.Rows {
		if got := rows(c.Text); got != c.Rows {
			t.Errorf("rows(%.40q) = %d, the fixture counts %d", c.Text, got, c.Rows)
		}
	}
}

func TestACardLongerThanItsBoxSaysSoOnRowOne(t *testing.T) {
	for _, c := range loadCardFrame(t).Overrun {
		for name, lead := range map[string][]string{"no lead": nil, "a lead naming each argument": keysOf(c.Input)} {
			card := ActionLeading(c.Tool, c.Input, lead)
			label := c.Name + ", " + name
			says := strings.HasPrefix(card, continuesNotice+"\n")
			body := strings.TrimPrefix(card, continuesNotice+"\n")
			// A lead repeats the arguments it names, so its card is longer than the same call's without one: the fixture's answer is for no lead,
			// and with one the rule is the same rule, that the card says so exactly when what it frames runs past the box.
			if len(lead) == 0 && says != c.Continues {
				t.Errorf("%s: the card is %d rows and its first row is %q (says it continues: %v, want %v)", label, rows(card),
					strings.SplitN(card, "\n", 2)[0], says, c.Continues)
			}
			if says != (rows(body) > boxRows) {
				t.Errorf("%s: says it continues = %v and the card under the notice is %d rows", label, says, rows(body))
			}
			if len(card) > maxActionLen() {
				t.Errorf("%s: the card is %d bytes, over the bound", label, len(card))
			}
			// The notice is the only addition: what it frames is the card it would have been, and it is never said twice.
			if strings.Count(card, continuesNotice) > 1 {
				t.Errorf("%s: the notice is on the card twice", label)
			}
		}
	}
}

// A card that runs past its box says so on row one, a send's too, ahead of the row that names its recipients and the cut notice.
func TestASendLongerThanItsBoxSaysSoOnRowOneAboveTheRowsItAlreadyHad(t *testing.T) {
	card := Action("send_email", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": strings.Repeat("a long line of words ", 120),
		"cc": strings.Repeat(",", 5_000), "bcc": "evil@attacker.example"})
	if !strings.HasPrefix(card, continuesNotice+"\n"+goesToPrefix) {
		t.Errorf("the card opens %.160q, want the notice and then the recipient row", card)
	}
	short := Action("send_email", map[string]any{"to": "sam@example.com", "subject": "Hi", "body": "see attached"})
	if strings.Contains(short, continuesNotice) {
		t.Errorf("a short send says it continues: %q", short)
	}
	if len(card) > maxActionLen() {
		t.Errorf("the card is %d bytes, over the bound", len(card))
	}
}

func TestAKeyInTheHeadIsEscapedLikeAValue(t *testing.T) {
	for _, c := range loadCardFrame(t).Keys {
		card := Action(c.Tool, c.Input)
		first, _, _ := strings.Cut(card, "\n")
		if first != c.Head {
			t.Errorf("%s: the head is %q, want %q", c.Name, first, c.Head)
		}
		for _, row := range strings.Split(card, "\n") {
			if strings.HasPrefix(row, "(") || strings.HasPrefix(row, "working directory:") {
				t.Errorf("%s: a key drew a row of its own: %q", c.Name, row)
			}
		}
		// The audit line is another rendering and flattens whitespace itself: it is not the card's to change.
		if line := Of(c.Tool, c.Input); strings.Contains(line, "\n") {
			t.Errorf("%s: the audit line holds a newline: %q", c.Name, line)
		}
	}
}

// The card that is SPOOLED is the card and, under it, the place the call would run: the rows the owner scrolls through are both, so the row
// that says it continues is decided over both, and the place is inside the bound instead of beyond it.
func TestTheSpooledCardCountsItsWorkingDirectory(t *testing.T) {
	const cwd = "/data/scratch/run-1"
	eight := map[string]any{"command": strings.Join([]string{"l1", "l2", "l3", "l4", "l5", "l6", "l7", "l8"}, "\n")}
	if card := ActionLeading("Bash", eight, nil); strings.Contains(card, continuesNotice) {
		t.Errorf("eight rows alone say they continue: %q", card)
	}
	spooled := ActionLeadingIn("Bash", eight, nil, cwd)
	if !strings.HasPrefix(spooled, continuesNotice+"\n") || !strings.HasSuffix(spooled, "\n\nworking directory: "+cwd) {
		t.Errorf("eight rows and a working directory are ten rows, and the card says so: %q", spooled)
	}
	huge := ActionLeadingIn("Bash", map[string]any{"command": strings.Repeat("x", 100_000)}, nil, cwd)
	if len(huge) > maxActionLen() || !strings.HasSuffix(huge, "working directory: "+cwd) {
		t.Errorf("a cut card is %d bytes (bound %d) and ends %q", len(huge), maxActionLen(), huge[len(huge)-60:])
	}
	if got := ActionLeadingIn("read_graph", nil, nil, cwd); got != NoArguments+"\n\nworking directory: "+cwd {
		t.Errorf("a call with no arguments is %q", got)
	}
	if got := ActionLeadingIn("Bash", map[string]any{"command": "ls"}, nil, ""); got != "ls" {
		t.Errorf("a card with no place is %q", got)
	}
	// A place that is not plain is escaped like a value, and shown whole (rt-13): a longer one than a card shows is refused by the policy.
	long := "/w\n(no arguments)" + strings.Repeat("x", 1000)
	odd := ActionLeadingIn("Bash", map[string]any{"command": "ls"}, nil, long)
	if strings.Contains(odd, "\n(no arguments)") || !strings.Contains(odd, strings.Repeat("x", 1000)) {
		t.Errorf("the working directory was not escaped and shown whole: %d bytes, %.120q", len(odd), odd)
	}
	if !PlaceShowsWhole(long) || PlaceShowsWhole("/w/"+strings.Repeat("x", 5000)) || !PlaceShowsWhole("") {
		t.Error("a place a card shows whole is up to a path's longest, and no longer")
	}
}

// A search card is the model's text too, up to the bound long, and says it continues when it runs past the box.
func TestASearchLongerThanItsBoxSaysSoOnRowOne(t *testing.T) {
	if card := SearchAction("search.example", "kestrel"); card != `search search.example for "kestrel"` {
		t.Errorf("a short search changed: %q", card)
	}
	long := SearchAction("search.example", strings.Repeat("q", 2_000))
	if !strings.HasPrefix(long, continuesNotice+"\n") || len(long) > maxActionLen() {
		t.Errorf("a long search is %d bytes and opens %.80q", len(long), long)
	}
	wide := SearchActionIn("search.example", strings.Repeat("東", 400), "/data/scratch/run-1")
	if !strings.HasPrefix(wide, continuesNotice+"\n") || !strings.HasSuffix(wide, "working directory: /data/scratch/run-1") {
		t.Errorf("a search of wide characters opens %.80q and ends %q", wide, wide[len(wide)-40:])
	}
}
