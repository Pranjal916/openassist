// Command edge is the process that fetches from the open web, through the smokescreen compose
// declares (OPENASSIST_EGRESS_PROXY). The sentinel decides every fetch
// and search and hands this process a one-shot ticket; the edge spends it at the sentinel before
// it dials, asks the sentinel again for every redirect, and runs the broker (pinned dial, address
// refusals, size caps) unchanged.
//
// It listens on `<OPENASSIST_HOP_DIR>/edge/edge.sock` alone, behind the hop table's uid check
// (SO_PEERCRED): only the sentinel's uid is admitted. Every limit comes from the `edge` block of
// the policy file (owner's bounds, required) and an OPENASSIST_EDGE_* knob clamped by it; a bad
// value refuses to start and names its key. SIGHUP re-reads the policy file against the
// environment the process started with: a changed bound is refused naming it (the write deadline
// and the sentinel's reply limit are fixed from the bounds at start), so a reload today confirms
// the file still agrees with what is running.
//
// A search's redirects are not asked of the sentinel: the broker's own rule (a search may not
// leave the search host the card named) is enforced here, inside the edge.
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"openassist/gateway/internal/broker"
	"openassist/gateway/internal/egress"
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/outbound"
)

const hopCallee = "edge"

// load reads the bounds and the knobs. The first bad value is the error.
func load(getenv func(string) string) (*limits, error) {
	bounds, err := outbound.LoadBounds(getenv(outbound.PolicyPathEnv))
	if err != nil {
		return nil, err
	}
	cfg, err := outbound.ParseConfig(getenv, bounds)
	if err != nil {
		return nil, err
	}
	return &limits{cfg: cfg, bounds: bounds}, nil
}

// restartKnob names the first setting that is fixed when the process starts and differs between
// two sets. A reload applies the rest and refuses these, naming the key.
func restartKnob(a, b *limits) string {
	// ANY BOUND, like the sentinel's reload: the write deadline and the sentinel's reply limit
	// were fixed from the bounds at start, so a changed bound is a restart on both ends.
	if key := a.bounds.Differs(b.bounds); key != "" {
		return key
	}
	for _, s := range outbound.Settings {
		switch s.Key {
		case "request_secs_max", "shutdown_grace_secs_max":
			if a.cfg[s.Key] != b.cfg[s.Key] {
				return s.Env
			}
		}
	}
	return ""
}

func main() {
	check := flag.Bool("check-config", false, "validate the policy bounds and the OPENASSIST_EDGE_* knobs, then exit")
	healthcheck := flag.Bool("healthcheck", false, "probe a running edge and exit 0/1")
	flag.Parse()

	lim, err := load(os.Getenv)
	if err != nil {
		fmt.Fprintf(os.Stderr, "edge: %v\n", err)
		os.Exit(1)
	}
	dir := os.Getenv(hops.HopDirEnv)
	if *check {
		fmt.Println("edge: config ok")
		return
	}
	if dir == "" {
		fmt.Fprintf(os.Stderr, "edge: %s is not set; the edge listens on its hop socket and nowhere else\n", hops.HopDirEnv)
		os.Exit(1)
	}
	table, err := hops.LoadTable()
	if err != nil {
		fmt.Fprintf(os.Stderr, "edge: %v\n", err)
		os.Exit(1)
	}
	if *healthcheck {
		os.Exit(probe(dir, table, lim))
	}

	sentinelName, err := outbound.CalleeFrom(outbound.SentinelURLEnv, os.Getenv(outbound.SentinelURLEnv))
	if err != nil {
		fmt.Fprintf(os.Stderr, "edge: %v\n", err)
		os.Exit(1)
	}
	dialSentinel := func(ctx context.Context) (net.Conn, error) {
		return hops.DialVerified(ctx, dir, sentinelName, table)
	}
	sentinel := outbound.NewSentinel(dialSentinel, lim.cfg.Secs("request_secs_max"), lim.bounds.ReplyLimit())
	e := &edge{
		sentinel: sentinel,
		fetch:    broker.Fetch,
		search:   broker.Search,
	}
	e.lim.Store(lim)
	ln, err := hops.Listen(dir, hopCallee, table, log.Printf)
	if err != nil {
		fmt.Fprintf(os.Stderr, "edge: %v\n", err)
		os.Exit(1)
	}
	request := lim.cfg.Secs("request_secs_max")
	srv := &http.Server{
		Handler:           callerGate(e.handler()),
		ConnContext:       hops.ConnContext,
		ReadHeaderTimeout: request,
		ReadTimeout:       request,
		IdleTimeout:       request,
		// A reply may take a whole fetch: the longest the owner's bound allows, a page's or a
		// source download's, and the time to write it.
		WriteTimeout: time.Duration(max(lim.bounds["fetch_timeout_secs_max"], lim.bounds["source_secs_max"]))*time.Second + request,
	}
	if host := egress.JourneyPrivateHost(); host != "" {
		log.Printf("edge: egress: private hosts %q admitted for the journey", host)
	}
	log.Printf("edge: listening on %s", hops.SocketPath(dir, hopCallee))
	go func() {
		if err := srv.Serve(ln); err != nil && err != http.ErrServerClosed {
			log.Fatalf("edge: %v", err)
		}
	}()

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGHUP, syscall.SIGTERM, os.Interrupt)
	for got := range sig {
		if got != syscall.SIGHUP {
			break
		}
		next, err := load(os.Getenv)
		if err != nil {
			log.Printf("edge: reload refused, the old settings stay: %v", err)
			continue
		}
		if key := restartKnob(e.lim.Load(), next); key != "" {
			log.Printf("edge: reload refused, the old settings stay: %s changed and needs a restart", key)
			continue
		}
		e.lim.Store(next)
		log.Printf("edge: reload applied")
	}
	ctx, cancel := context.WithTimeout(context.Background(), lim.cfg.Secs("shutdown_grace_secs_max"))
	defer cancel()
	if err := srv.Shutdown(ctx); err != nil {
		log.Printf("edge: shutdown: %v", err)
	}
}

// probe asks the running edge for /healthz over its own socket, naming who holds it.
func probe(dir string, table hops.Table, lim *limits) int {
	client := http.Client{Timeout: lim.cfg.Secs("request_secs_max"), Transport: &http.Transport{
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			return hops.DialVerified(ctx, dir, hopCallee, table)
		}}}
	resp, err := client.Get("http://edge/healthz")
	if err != nil {
		fmt.Fprintf(os.Stderr, "edge: healthcheck failed: %v\n", err)
		return 1
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		fmt.Fprintf(os.Stderr, "edge: healthcheck HTTP %d\n", resp.StatusCode)
		return 1
	}
	return 0
}
