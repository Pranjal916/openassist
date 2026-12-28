package server

import (
	"crypto/subtle"
	"net/http"
	"os"
	"strings"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/hops"
)

// bearerOK answers whether this request may reach /authorize, /reload or a /grants route.
//
// A miss is a reason to look at the token file again, not a verdict: a token read once and
// cached would wedge the gateway at 401 after a rotation, and /reload could not dig it out
// because it needs the bearer too. Re-reading only on a miss keeps the hot path a single
// compare; the cooldown keeps a wrong bearer in a loop from becoming a disk read per request.
func (s *gatewayServer) bearerOK(r *http.Request) bool {
	const prefix = "Bearer "
	got := r.Header.Get("Authorization")
	if !strings.HasPrefix(got, prefix) {
		return false
	}
	presented := []byte(strings.TrimSpace(got[len(prefix):]))

	s.mu.RLock()
	want := s.token
	s.mu.RUnlock()
	if want != "" && constantTimeEqual(presented, want) {
		return true
	}

	// Nothing to re-read when the bearer was injected: rotating it means recreating the
	// container, as every other bearer in this deployment rotates, and re-reading a path that was
	// never given would be a disk stat per failed request on the one route an attacker can call
	// in a loop.
	if s.tokenFile == "" || !s.tokenRereadDue() {
		return false
	}
	fresh, err := readToken(s.tokenFile)
	if err != nil || fresh == "" {
		return false
	}
	s.mu.Lock()
	s.token = fresh
	s.mu.Unlock()
	return constantTimeEqual(presented, fresh)
}

// bearerAttribution is who a request presenting the standing bearer acted as: the service the hop
// socket named ("bearer:<service>" for the queue, "svc:<service>" the principal), or the shared
// bearer:trusted / svc:trusted when nothing named one (TCP).
func (s *gatewayServer) bearerAttribution(r *http.Request) audit.Attribution {
	return bearerAs(hops.CallerFrom(r.Context()))
}

// bearerOrCapability answers whether this request may reach /authorize or /execute: either
// the gateway's own token (a trusted caller, unconditionally) or a live capability, bound to
// exactly the trace and the lineage it was minted for once the caller's body names one. It
// also answers who, for the audit log's fair queues (gateway/internal/audit/fairness.go).
// callerKey is never the body's own trace_id, which a caller could make carry anything, but
// what each path proves: the root of the capability's lineage as recorded at mint (hashed),
// so every descendant of one original task shares a queue, or "the one standing bearer".
//
// The token is tried first and alone decides a hit. A capability is never checked for a
// caller that already holds the standing bearer, so this adds a second way in and narrows
// nothing a trusted caller could already do.
func (s *gatewayServer) bearerOrCapability(r *http.Request) (
	capTrace, capParent, capParentSpan string, capDepth int, viaCapability, ok bool, callerKey audit.Attribution) {
	if s.bearerOK(r) {
		return "", "", "", 0, false, true, s.bearerAttribution(r)
	}
	const prefix = "Bearer "
	got := r.Header.Get("Authorization")
	if !strings.HasPrefix(got, prefix) || s.capabilities == nil {
		return "", "", "", 0, false, false, audit.Unauthenticated
	}
	presented := strings.TrimSpace(got[len(prefix):])
	c, live := s.capabilities.CheckWithRoot(presented, s.turnGrace)
	if !live {
		return "", "", "", 0, false, false, audit.Unauthenticated
	}
	return c.TraceID, c.ParentTraceID, c.ParentSpanID, c.Depth, true, true,
		audit.Attribution{CallerKey: audit.CallerKeyForRoot(c.RootTraceID), Principal: c.Principal}
}

func readToken(path string) (string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	return strings.TrimSpace(string(data)), nil
}

func constantTimeEqual(presented []byte, want string) bool {
	return subtle.ConstantTimeCompare(presented, []byte(want)) == 1
}

// bearerToken is the credential the request presents, or "" when it presents none.
func bearerToken(r *http.Request) string {
	const prefix = "Bearer "
	got := r.Header.Get("Authorization")
	if !strings.HasPrefix(got, prefix) {
		return ""
	}
	return strings.TrimSpace(got[len(prefix):])
}
