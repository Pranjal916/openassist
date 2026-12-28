package server

import (
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"time"
)

// TurnGraceKey is the owner's bound on OPENASSIST_TURN_GRACE_S, in the policy's `boxes` block.
const TurnGraceKey = "turn_grace_secs_max"

// TurnGraceBound reads boxes.turn_grace_secs_max. present is false when the key (or the whole
// block) is absent. A block that is not an object, or a bound that is not a positive integer,
// is an error naming what is wrong.
func TurnGraceBound(boxes json.RawMessage) (bound int, present bool, err error) {
	if len(boxes) == 0 || strings.TrimSpace(string(boxes)) == "null" {
		return 0, false, nil
	}
	var obj map[string]json.RawMessage
	if err := json.Unmarshal(boxes, &obj); err != nil {
		return 0, false, fmt.Errorf("boxes in the policy file is malformed (%v)", err)
	}
	text, ok := obj[TurnGraceKey]
	if !ok {
		return 0, false, nil
	}
	n, convErr := strconv.Atoi(strings.TrimSpace(string(text)))
	if convErr != nil || n <= 0 {
		return 0, true, fmt.Errorf("boxes.%s must be a positive integer, got %s", TurnGraceKey, text)
	}
	return n, true, nil
}

// CheckTurnGrace holds a grace to the policy's bound. A policy without the bound passes only the
// default (set is false); a grace the owner set needs a bound to be held to.
func CheckTurnGrace(grace time.Duration, set bool, boxes json.RawMessage) error {
	bound, present, err := TurnGraceBound(boxes)
	if err != nil {
		return err
	}
	if !present {
		if set {
			return fmt.Errorf("OPENASSIST_TURN_GRACE_S is set but boxes.%s is missing from the policy file, so there is no bound to hold it to", TurnGraceKey)
		}
		return nil
	}
	if grace > time.Duration(bound)*time.Second {
		return fmt.Errorf("the turn grace (%s) is over the policy bound boxes.%s=%d; restart with OPENASSIST_TURN_GRACE_S at most that", grace, TurnGraceKey, bound)
	}
	return nil
}
