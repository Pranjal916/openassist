package server

import (
	"context"
	"errors"
	"fmt"
	"net/http"

	"openassist/gateway/internal/outbound"
)

// errNoEdge is what a fetch or search is refused with when no edge was wired.
var errNoEdge = errors.New("no edge is configured, so this gateway has no way to reach the web")

type noEdge struct{}

func (noEdge) Fetch(context.Context, outbound.FetchRequest) (outbound.FetchResult, error) {
	return outbound.FetchResult{}, errNoEdge
}

func (noEdge) Search(context.Context, outbound.SearchRequest) (outbound.SearchResult, error) {
	return outbound.SearchResult{}, errNoEdge
}

func withEdge(o outbound.Outbound) outbound.Outbound {
	if o == nil {
		return noEdge{}
	}
	return o
}

// edgeRoutes serves the edge's questions: its tickets (404 when no grants were wired).
func (s *gatewayServer) edgeRoutes() http.Handler {
	mux := http.NewServeMux()
	if s.edgeGrants != nil {
		grants := s.edgeGrants.Handler()
		mux.Handle(outbound.PathRedeem, grants)
		mux.Handle(outbound.PathRedirect, grants)
	}
	return mux
}

// checkEdgeBounds refuses a reload whose policy file's `edge` block is invalid or differs from
// the one the running values were fixed from. Unset (a gateway started without an edge) checks
// nothing.
func (s *gatewayServer) checkEdgeBounds() error {
	if s.edgeBounds == nil {
		return nil
	}
	now, err := outbound.LoadBounds(s.policyPath)
	if err != nil {
		return err
	}
	if key := s.edgeBounds.Differs(now); key != "" {
		return fmt.Errorf("restart to change %s (the running value was fixed at start)", key)
	}
	return nil
}
