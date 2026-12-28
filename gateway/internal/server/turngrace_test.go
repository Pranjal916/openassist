package server

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

// A grace over a reloaded bound is refused naming the key; the same grace under it, or a policy
// that carries no bound at all, passes (the controls).
func TestCheckTurnGraceHoldsTheGraceToTheBound(t *testing.T) {
	cases := []struct {
		name  string
		grace time.Duration
		set   bool
		boxes string
		fail  string
	}{
		{"under the bound", 5 * time.Second, false, `{"turn_grace_secs_max": 60}`, ""},
		{"at the bound", 60 * time.Second, true, `{"turn_grace_secs_max": 60}`, ""},
		{"over the bound", 5 * time.Second, false, `{"turn_grace_secs_max": 3}`, "turn_grace_secs_max"},
		{"no bound, default grace", 5 * time.Second, false, `{"max_boxes": 8}`, ""},
		{"no bound, grace set", 2 * time.Second, true, `{"max_boxes": 8}`, "turn_grace_secs_max"},
		{"malformed block", 5 * time.Second, false, `"x"`, "malformed"},
		{"bad bound", 5 * time.Second, false, `{"turn_grace_secs_max": 0}`, "turn_grace_secs_max"},
	}
	for _, c := range cases {
		err := CheckTurnGrace(c.grace, c.set, json.RawMessage(c.boxes))
		if c.fail == "" && err != nil || c.fail != "" && (err == nil || !strings.Contains(err.Error(), c.fail)) {
			t.Errorf("%s: got %v, want failure %q", c.name, err, c.fail)
		}
	}
}
