package broker

import (
	"context"
	"fmt"
	"strings"
	"testing"
	"time"
)

var testShape = ResultShape{Results: 8, Title: 140, Snippet: 240}

// The shaping limits are the caller's: a smaller count keeps fewer results, a smaller title and snippet
// clip shorter, and a shape left unset is refused rather than read as "keep nothing". The control is the
// same page under the ordinary shape.
func TestTheResultShapeIsTheCallersAndAnUnsetOneIsRefused(t *testing.T) {
	long := strings.Repeat("w", 400)
	row := func(n int) string {
		return fmt.Sprintf(`<div class="result"><a class="result__a" href="https://example.com/%d">%s</a>`+
			`<a class="result__snippet">%s</a></div>`, n, long, long)
	}
	body := row(1) + row(2) + row(3)
	wide, _, _ := ReadResultPage(200, body, ResultShape{Results: 3, Title: 300, Snippet: 350})
	if len(wide) != 3 || len([]rune(strings.SplitN(wide[0], " · ", 2)[0])) != 300 {
		t.Fatalf("the control: %d lines, first %q", len(wide), wide)
	}
	narrow, _, _ := ReadResultPage(200, body, ResultShape{Results: 2, Title: 20, Snippet: 30})
	parts := strings.Split(narrow[0], " · ")
	if len(narrow) != 2 || len([]rune(parts[0])) != 20 || len([]rune(parts[2])) != 30 {
		t.Errorf("the narrow shape was not applied: %d lines, %q", len(narrow), narrow)
	}
	_, err := Search(context.Background(), SearchRequest{Base: "https://search.example", Query: "q",
		Timeout: time.Second, Limits: Limits{}})
	if err == nil || !strings.Contains(err.Error(), "result shape") {
		t.Errorf("an unset shape was not refused: %v", err)
	}
}
