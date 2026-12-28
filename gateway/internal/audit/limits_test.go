package audit

import (
	"encoding/json"
	"os"
)

// The fairness tests are written against the values the shipped config/policy.json carries, read
// from it so the two cannot drift apart: a test that re-declared 64 and 4 kept passing after the
// policy moved.
var maxLiveCallerKeys, perCallerQueueDepth = shippedFairness()

var testLimits = Limits{MaxLiveCallerKeys: maxLiveCallerKeys, PerCallerQueueDepth: perCallerQueueDepth}

func shippedFairness() (keys, depth int) {
	raw, err := os.ReadFile("../../../config/policy.json")
	if err != nil {
		panic("audit tests: the shipped policy cannot be read: " + err.Error())
	}
	var p struct {
		Keys  int `json:"max_live_caller_keys"`
		Depth int `json:"per_caller_queue_depth"`
	}
	if err := json.Unmarshal(raw, &p); err != nil || p.Keys == 0 || p.Depth == 0 {
		panic("audit tests: the shipped policy carries no max_live_caller_keys / per_caller_queue_depth")
	}
	return p.Keys, p.Depth
}
