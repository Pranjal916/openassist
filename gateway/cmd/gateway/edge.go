package main

import (
	"context"
	"log"
	"net"
	"os"
	"time"

	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/outbound"
)

// edgeWiring is what the server is handed to reach the edge.
type edgeWiring struct {
	out    outbound.Outbound
	grants *outbound.Grants
	bounds outbound.Bounds
	grace  time.Duration
}

// wireEdge builds the client for the edge when this process sits behind a hop table: every web
// fetch and search is the edge's to perform, under a ticket this process mints. Its working values
// come from the `edge` block of the policy file and the OPENASSIST_EDGE_* knobs, and a bad value
// refuses to start naming its key. Without a hop table there is no edge to reach, and a fetch or
// search is refused saying so.
func wireEdge(policyPath, hopDir string, table hops.Table) edgeWiring {
	if hopDir == "" {
		return edgeWiring{}
	}
	bounds, err := outbound.LoadBounds(policyPath)
	if err != nil {
		log.Fatalf("openassist-gateway: %v", err)
	}
	cfg, err := outbound.ParseConfig(os.Getenv, bounds)
	if err != nil {
		log.Fatalf("openassist-gateway: %v", err)
	}
	name, err := outbound.CalleeFrom(outbound.EdgeURLEnv, os.Getenv(outbound.EdgeURLEnv))
	if err != nil {
		log.Fatalf("openassist-gateway: %v", err)
	}
	grants := outbound.NewGrants(cfg["request_bytes_max"])
	grace := cfg.Secs("reply_grace_secs_max")
	dial := func(ctx context.Context) (net.Conn, error) {
		return hops.DialVerified(ctx, hopDir, name, table)
	}
	return edgeWiring{out: outbound.NewEdge(dial, grants, grace, bounds.ReplyLimit()).WithSourceMax(int64(bounds["source_bytes_max"])),
		grants: grants, bounds: bounds, grace: grace}
}
