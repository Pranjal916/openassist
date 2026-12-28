package server

import (
	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// postureOf is the memory-and-internet label for an answer: the trace's live reads joined with
// its session's, read after the call's own read is on the ledger. Never nil: core's memory rule
// keys on it, and an absent field would read as clean.
func postureOf(trace string) *v1.Posture {
	memory, internet := policy.SessionPostureOf(trace)
	return &v1.Posture{Memory: memory, Internet: internet, Private: policy.HoldsPrivate(trace)}
}

// postureOfCall is postureOf for the answer to one call: the memory door reads it for a memory write, and `derived` is the one thing only the call itself can say (policy.DerivedWrite).
func postureOfCall(pol *policy.Policy, call policy.ToolCall) *v1.Posture {
	posture := postureOf(call.TraceID)
	posture.Derived = pol.DerivedWrite(call)
	return posture
}
