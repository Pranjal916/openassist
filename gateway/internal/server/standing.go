package server

import (
	"log"
	"net/http"
	"openassist/gateway/internal/audit"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// A STANDING-BEARER CALL MAY NOT NAME A LIVE RUN'S TRACE OR CLAIM A LINEAGE. The grants a run
// holds (policy/rungrants.go) are keyed by trace and by the parent it claims, and the standing
// bearer proves nothing about either, so a holder could present a running turn's trace and ride
// its grants. A trusted caller's own work (the scheduler) names a trace nothing
// minted a capability for, with no parent and depth 0; anything else must present the capability
// minted for it, which binds the trace and lineage itself.
const standingReplayWhy = "a call under the standing bearer may not carry a parent or depth, or " +
	"name a trace a capability was minted for; present that trace's own capability"

// standingReplay reports whether a call authenticated by the standing bearer (not via a
// capability) claims a lineage or a trace this gateway has minted a capability for.
func (s *gatewayServer) standingReplay(viaCapability bool, trace, parent, parentSpan string, depth int) bool {
	if viaCapability {
		return false
	}
	return parent != "" || parentSpan != "" || depth != 0 || s.capabilities.Minted(trace)
}

// refuseStandingReplay answers /authorize and /execute: true when it refused, 403
// trace-needs-capability, audited under the bearer's own caller key.
func (s *gatewayServer) refuseStandingReplay(w http.ResponseWriter, viaCapability bool,
	call policy.ToolCall, start time.Time, callerKey audit.Attribution) bool {
	if !s.standingReplay(viaCapability, call.TraceID, call.ParentTraceID, call.ParentSpanID, call.Depth) {
		return false
	}
	s.refuse(w, http.StatusForbidden, call, policy.RuleTraceNeedsCapability, standingReplayWhy,
		start, callerKey)
	return true
}

// refuseStandingOutcome is refuseStandingReplay for /exec/outcome, whose body carries no depth.
func (s *gatewayServer) refuseStandingOutcome(w http.ResponseWriter, viaCapability bool,
	body v1.ExecOutcomeRequest, start time.Time, callerKey audit.Attribution) bool {
	if !s.standingReplay(viaCapability, body.TraceID, body.ParentTraceID, body.ParentSpanID, 0) {
		return false
	}
	call := policy.ToolCall{TraceID: body.TraceID, SpanID: body.SpanID, Tool: "Bash"}
	d := policy.Decision{Decision: policy.DecisionDeny, Rule: policy.RuleTraceNeedsCapability,
		Reason: standingReplayWhy}
	if err := s.auditor.RecordFactFor(callerKey, call, d, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: audit write failed on a refusal: %v", err)
	}
	writeJSON(w, http.StatusForbidden, v1.ExecOutcomeResponse{Version: v1.Version, Error: d.Reason})
	return true
}
