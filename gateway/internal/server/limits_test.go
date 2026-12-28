package server

import (
	"encoding/json"
	"os"

	"openassist/gateway/internal/audit"
)

// The values the shipped config/policy.json carries, read from it so the two cannot drift apart.
var testAuditLimits = shippedAuditLimits()

func shippedAuditLimits() audit.Limits {
	raw, err := os.ReadFile("../../../config/policy.json")
	if err != nil {
		panic("server tests: the shipped policy cannot be read: " + err.Error())
	}
	var p struct {
		Keys  int `json:"max_live_caller_keys"`
		Depth int `json:"per_caller_queue_depth"`
	}
	if err := json.Unmarshal(raw, &p); err != nil || p.Keys == 0 || p.Depth == 0 {
		panic("server tests: the shipped policy carries no max_live_caller_keys / per_caller_queue_depth")
	}
	return audit.Limits{MaxLiveCallerKeys: p.Keys, PerCallerQueueDepth: p.Depth}
}
