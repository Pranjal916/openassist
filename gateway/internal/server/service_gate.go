package server

import (
	"fmt"
	"net/http"
	"strings"
	"time"

	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/policy"
)

// serviceGate admits each service the socket names only to the routes the policy's `services`
// block grants it. The hop table admits a uid to this socket; it says nothing of which routes that
// uid may call, and a service holding a standing bearer (the vault) could otherwise use routes
// that are not its job. A TCP caller is named by nothing and is unchanged: the gate acts on a
// caller the kernel named.
//
// Two rules hold with or without a `services` block: the edge's routes answer the edge alone, and
// with no block the edge reaches those routes and no others (a gateway started without a hop table
// has no block and no named callers beyond a test's).
func (s *gatewayServer) serviceGate(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		caller := hops.CallerFrom(r.Context())
		onEdgeRoute := strings.HasPrefix(r.URL.Path, outbound.EdgePrefix)
		grants := s.currentPolicy().ServiceGrants
		switch {
		case caller != outbound.EdgeCaller && onEdgeRoute:
			s.refuse(w, http.StatusForbidden, policy.ToolCall{}, policy.RuleUnauthenticated,
				"the edge routes answer the edge alone", time.Now(), bearerAs(caller))
		case caller != "" && grants != nil && !grants.Allows(caller, r.URL.Path):
			s.refuse(w, http.StatusForbidden, policy.ToolCall{}, policy.RuleServiceNotGranted,
				fmt.Sprintf("%s is not granted this route by the policy's services.%s block",
					caller, policy.CalleeSentinel), time.Now(), bearerAs(caller))
		case caller == outbound.EdgeCaller && grants == nil && !onEdgeRoute:
			s.refuse(w, http.StatusForbidden, policy.ToolCall{}, policy.RuleUnauthenticated,
				"the edge may ask about its own tickets and nothing else on this socket",
				time.Now(), bearerAs(caller))
		default:
			next.ServeHTTP(w, r)
		}
	})
}

// checkServiceGrants refuses a reload whose `services` block differs from the one the running
// gateway was started with. The grants are fixed at start, like the edge's bounds: a reload that
// could widen what a service may reach would be a way to grant it a route without a restart.
func (s *gatewayServer) checkServiceGrants(newPolicy *policy.Policy) error {
	if key := s.currentPolicy().ServiceGrants.Differs(newPolicy.ServiceGrants); key != "" {
		return fmt.Errorf("restart to change %s (the running grants were fixed at start)", key)
	}
	return nil
}
