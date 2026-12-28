package main

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

// The turn grace is a knob held to boxes.turn_grace_secs_max: unset is the short default, a value
// within the bound is taken, and a value over it, a bad number, or a bound that is missing refuses
// naming the key. A policy file that predates the bound still starts when the variable is unset.
func TestTurnGraceIsAKnobHeldToItsPolicyBound(t *testing.T) {
	bounded := json.RawMessage(`{"turn_grace_secs_max": 60}`)
	cases := []struct {
		name, env string
		boxes     json.RawMessage
		want      time.Duration
		refuses   string
	}{
		{"unset takes the default", "", bounded, DefaultTurnGrace, ""},
		{"unset with a policy that predates the bound still starts", "", json.RawMessage(`{"max_boxes": 8}`), DefaultTurnGrace, ""},
		{"unset with no boxes block still starts", "", nil, DefaultTurnGrace, ""},
		{"within the bound", "2", bounded, 2 * time.Second, ""},
		{"zero would silently become the default", "0", bounded, 0, "OPENASSIST_TURN_GRACE_S"},
		{"unset with a bound under the default", "", json.RawMessage(`{"turn_grace_secs_max": 3}`), 0, "turn_grace_secs_max"},
		{"a malformed boxes block is not reported as missing", "", json.RawMessage(`[1]`), 0, "malformed"},
		{"at the bound", "60", bounded, time.Minute, ""},
		{"over the bound", "61", bounded, 0, "turn_grace_secs_max"},
		{"negative", "-1", bounded, 0, "OPENASSIST_TURN_GRACE_S"},
		{"not a number", "soon", bounded, 0, "OPENASSIST_TURN_GRACE_S"},
		{"NaN", "NaN", bounded, 0, "OPENASSIST_TURN_GRACE_S"},
		{"set but the policy has no bound", "2", json.RawMessage(`{"max_boxes": 8}`), 0, "turn_grace_secs_max"},
		{"a bound that is not a positive integer", "2", json.RawMessage(`{"turn_grace_secs_max": 0}`), 0, "turn_grace_secs_max"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Setenv("OPENASSIST_TURN_GRACE_S", c.env)
			got, err := turnGraceFromEnv(c.boxes)
			if c.refuses != "" {
				if err == nil || !strings.Contains(err.Error(), c.refuses) {
					t.Fatalf("got %v, %v; want a refusal naming %s", got, err, c.refuses)
				}
				return
			}
			if err != nil || got != c.want {
				t.Fatalf("got %v, %v; want %v", got, err, c.want)
			}
		})
	}
}

// The shipped default is a few seconds, not the thirty a busy box used to be held for.
func TestTheDefaultTurnGraceIsAFewSeconds(t *testing.T) {
	if DefaultTurnGrace > 10*time.Second || DefaultTurnGrace <= 0 {
		t.Fatalf("DefaultTurnGrace = %v, want a few seconds", DefaultTurnGrace)
	}
}
