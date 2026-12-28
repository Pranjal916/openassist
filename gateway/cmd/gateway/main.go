// Command gateway is the policy boundary: it answers, for one tool call, allow / deny /
// need_approval, and writes the durable row that decision leaves behind.
//
// It listens on loopback unless the deployment says otherwise (a hop socket, a wildcard
// inside a container, or an address OPENASSIST_ALLOW_REMOTE_GATEWAY waives; see
// checkBindAddr), requires a bearer, and holds no prompts, no model client and no credential
// but its own. See gateway/README.md for what it does and what it
// deliberately does not.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"sort"
	"strings"
	"syscall"
	"time"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/execledger"
	"openassist/gateway/internal/hops"
	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/policy"
	"openassist/gateway/internal/server"
)

// localHosts is every spelling of "reach this machine", host.docker.internal included;
// bindsLoopback is the stricter test.
var localHosts = map[string]bool{
	"localhost":            true,
	"127.0.0.1":            true,
	"::1":                  true,
	"[::1]":                true,
	"host.docker.internal": true,
}

// wildcardHosts are the spellings of "every interface", the empty host included.
var wildcardHosts = map[string]bool{"0.0.0.0": true, "::": true, "[::]": true, "*": true, "": true}

// resolveBindTimeout bounds the name lookup `bindsLoopback` makes. Short because the only
// name expected to reach it is one the machine answers from its own hosts file.
const resolveBindTimeout = 2 * time.Second

// lookupHost is the name lookup `bindsLoopback` makes, a variable so a test answers from a table
// instead of the machine's resolver.
var lookupHost = func(ctx context.Context, host string) ([]string, error) {
	return net.DefaultResolver.LookupHost(ctx, host)
}

// auditDirDefault is where the audit log lands when nothing names one, and beside it the
// three ledgers that outlive this process: spent approvals, holds and taint. It is never
// empty: an empty directory is what SetSpentLedgerDir, SetHoldsDir and SetTaintLedgerDir each
// read as "no ledger, in-memory only", which is the unit suite's behaviour and not what a
// production gateway started with no flag, no config file and no OPENASSIST_AUDIT_DIR should
// get. TestProductionsAuditDirDefaultIsNeverEmpty pins it.
const auditDirDefault = "./data/audit"

func envOr(key, fallback string) string {
	if v, ok := os.LookupEnv(key); ok && v != "" {
		return v
	}
	return fallback
}

// isLoopback reports whether addr's host part is local, and returns the host it extracted.
// Host and port are split first, so a bracketed IPv6 literal is read correctly.
//
// The third return says the address could not be parsed at all, and is kept apart from "not
// loopback" on purpose: folding them means guessing, and a guess here lands in the branch
// deciding whether the process that authorises every tool call is reachable off-box. An
// address this cannot read is refused rather than guessed at.
func isLoopback(addr string) (local bool, host string, parsed bool) {
	host, _, err := net.SplitHostPort(addr)
	if err != nil {
		// No port at all is a legible address; anything else is not.
		if strings.ContainsAny(addr, ":") {
			return false, addr, false
		}
		host = addr
	}
	return localHosts[host], host, true
}

func isWildcard(host string) bool { return wildcardHosts[strings.TrimSpace(host)] }

// bindsLoopback reports whether addr names an address on the loopback interface, resolving a
// name rather than recognising one.
//
// By address, never by spelling: `isLoopback`'s map holds every spelling of "reach this
// machine", the right set for the question it answers and the wrong one for this.
// `host.docker.internal` is how a container reaches the host, so it names the docker bridge,
// an interface every container on this machine can reach.
//
// A name that does not resolve is refused rather than assumed. An executor that cannot prove
// its address is local does not start, which costs a startup on a broken resolver and buys
// the guarantee that this process never listens somewhere it could not name.
func bindsLoopback(addr string) (ok bool, host string, parsed bool) {
	host, _, err := net.SplitHostPort(addr)
	if err != nil {
		if strings.ContainsAny(addr, ":") {
			return false, addr, false
		}
		host = addr
	}
	// A literal answers itself. `[::1]` arrives bracketed when there was no port to split.
	if ip := net.ParseIP(strings.Trim(host, "[]")); ip != nil {
		return ip.IsLoopback(), host, true
	}
	// Bounded, because this runs before the listener does: a resolver that never answers
	// would hang a start rather than refuse one.
	ctx, cancel := context.WithTimeout(context.Background(), resolveBindTimeout)
	defer cancel()
	found, err := lookupHost(ctx, host)
	if err != nil || len(found) == 0 {
		return false, host, true
	}
	// Every address, not the first: a name answering with one loopback address and one
	// routable one binds the routable one half the time.
	for _, candidate := range found {
		ip := net.ParseIP(candidate)
		if ip == nil || !ip.IsLoopback() {
			return false, host, true
		}
	}
	return true, host, true
}

// inContainer reports whether this process is inside a container, where a wildcard bind is
// scoped by the network namespace. `/.dockerenv` is the marker docker writes.
// `core/runtime.py:in_container` is its Python twin, and
// `tests/api/test_bind_and_suite_boundaries.py` pins the services to one rule.
func inContainer() bool {
	if _, err := os.Stat("/.dockerenv"); err == nil {
		return true
	}
	return os.Getenv("OPENASSIST_IN_CONTAINER") == "1"
}

// probeHealth GETs /healthz on a running gateway. Used by the container healthcheck, which
// cannot shell out because the image has no shell.
func probeHealth(addr string) int {
	if dir := os.Getenv(hops.HopDirEnv); dir != "" {
		// The table is read once: a probe that cannot name who holds the socket is unhealthy.
		table, err := hops.LoadTable()
		if err != nil {
			fmt.Fprintf(os.Stderr, "openassist-gateway: healthcheck failed: %v\n", err)
			return 1
		}
		return probeHealthOn(http.Client{Timeout: 3 * time.Second, Transport: &http.Transport{
			DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
				return hops.DialVerified(ctx, dir, hopCallee, table)
			}}}, "http://"+hopCallee+"/healthz")
	}
	host, port, err := net.SplitHostPort(addr)
	if err != nil {
		fmt.Fprintf(os.Stderr, "openassist-gateway: bad addr %q: %v\n", addr, err)
		return 1
	}
	if host == "" || isWildcard(host) {
		host = "127.0.0.1"
	}
	return probeHealthOn(http.Client{Timeout: 3 * time.Second},
		fmt.Sprintf("http://%s/healthz", net.JoinHostPort(host, port)))
}

// hopCallee is this process's name in the hop table (`deploy/uids.table`).
const hopCallee = "sentinel"

func probeHealthOn(client http.Client, url string) int {
	resp, err := client.Get(url)
	if err != nil {
		fmt.Fprintf(os.Stderr, "openassist-gateway: healthcheck failed: %v\n", err)
		return 1
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		fmt.Fprintf(os.Stderr, "openassist-gateway: healthcheck HTTP %d\n", resp.StatusCode)
		return 1
	}
	return 0
}

// printPolicyJSON prints what this checkout would actually enforce and exits. The policy is
// two files (base and overlay) and Python computes the same merge independently, so this
// answers "what is enforced here" without starting a server.
func printPolicyJSON(policyPath string) int {
	pol, err := policy.LoadPolicy(policyPath)
	if err != nil {
		fmt.Fprintf(os.Stderr, "openassist-gateway: %v\n", err)
		return 1
	}
	names := make([]string, 0, len(pol.Namespaces))
	for name := range pol.Namespaces {
		names = append(names, name)
	}
	sort.Strings(names)
	out, _ := json.Marshal(map[string]any{
		"policy_sha256":  pol.SHA256,
		"policy_version": pol.Version,
		"namespaces":     names,
		"overlay":        policy.OverlayPath(),
	})
	fmt.Println(string(out))
	return 0
}

// printRules prints the rule ids this build can produce, in the order they are evaluated.
// The order IS the security model, so it has to be inspectable without reading Go.
func printRules() int {
	for _, id := range policy.EvaluationOrder() {
		fmt.Println(id)
	}
	return 0
}

// printRuleIDs prints the whole vocabulary rather than the chain's order.
//
// The two differ by the refusals taken before any rule runs (a bad method, a missing bearer)
// and by the rows that report what an allowed call went on to do. All of them reach the
// audit log and are shown to the owner, so all of them need a sentence.
func printRuleIDs() int {
	ids := append(policy.AllRuleIDs(), audit.OutcomeRuleIDs()...)
	sort.Strings(ids)
	for _, id := range ids {
		fmt.Println(id)
	}
	return 0
}

// checkBindAddr refuses an address that would expose the process deciding every tool call.
//
// Loopback needs nothing. Everything else needs OPENASSIST_ALLOW_REMOTE_GATEWAY, and a
// wildcard needs that plus a container: `0.0.0.0` inside one is scoped by the network
// namespace and by whatever docker publishes, while on the host it is every interface the
// machine has. The waiver alone is not enough for a wildcard, because the waiver is set by
// docker-compose.yml and plausibly stays set on the host afterwards.
//
// An address that cannot be parsed is refused rather than guessed at.
//
// An executor is judged by address, not by spelling, with one exception. `-execute` does not
// fork a shell: a shell call is decided and answered `not_performed_here`
// (internal/server/execute.go). What stays worth guarding on a host is the bearer, which buys
// opinions about what may run, and a name that resolves off-box (`host.docker.internal` is
// the sharp one: it is the docker bridge, and every container on the machine can reach it)
// is not somewhere to put the process that authorises every tool call.
//
// The exception is a container, on the same two conditions as the answering branch below. In
// the container split the cell reaches this process across a compose network, which means a
// wildcard bind, so refusing it would leave no /execute at all. A wildcard in a namespace
// binds the networks the compose file attached; the marker alone is not enough, so the
// waiver is required too.
func checkBindAddr(addr string, executes bool) error {
	if executes {
		ok, host, parsed := bindsLoopback(addr)
		if parsed && ok {
			return nil
		}
		if parsed && isWildcard(host) && inContainer() &&
			os.Getenv("OPENASSIST_ALLOW_REMOTE_GATEWAY") != "" {
			return nil
		}
		return fmt.Errorf("refusing to bind %q while -execute is set. This process decides "+
			"and audits every tool call and performs the fetch arm, and "+
			"OPENASSIST_ALLOW_REMOTE_GATEWAY does not widen that one on a host: a bearer "+
			"that buys opinions is worth guarding, and a name that resolves off this box is "+
			"not something to put it on. Inside a container a wildcard is scoped by the "+
			"network namespace and is permitted with the waiver set", addr)
	}
	ok, host, parsed := isLoopback(addr)
	if !parsed {
		return fmt.Errorf("refusing to bind %q: it is not a host:port this guard can read, "+
			"and an address it cannot read is one it cannot tell is loopback. Name the "+
			"interface and the port, bracketing an IPv6 literal (\"[::1]:8788\")", addr)
	}
	if ok {
		return nil
	}
	if isWildcard(host) && !inContainer() {
		return fmt.Errorf("refusing to bind %q, and OPENASSIST_ALLOW_REMOTE_GATEWAY does not "+
			"widen this one. A wildcard binds every interface this machine has, and every "+
			"tool call the agent makes is authorised in this process. Inside a container it "+
			"is scoped by the network namespace and permitted; on the host, name the "+
			"interface you mean", addr)
	}
	if os.Getenv("OPENASSIST_ALLOW_REMOTE_GATEWAY") == "" {
		return fmt.Errorf("refusing to bind %q: host %q is not loopback (localhost, "+
			"127.0.0.1, ::1, host.docker.internal). Every tool call the agent makes flows "+
			"through this process, so exposing it off-box is a policy bypass waiting to "+
			"happen. Set OPENASSIST_ALLOW_REMOTE_GATEWAY=1 only if you genuinely mean it", addr, host)
	}
	return nil
}

func main() {
	// `-config` is the one setting that cannot come from the file.
	configPath := flag.String("config", envOr("OPENASSIST_GATEWAY_CONFIG", ""),
		"path to gateway.json: addr, policy, audit_dir, token_file, data_dir, brains_dir, "+
			"execute. A flag beats it, it beats the OPENASSIST_* environment names, "+
			"and those still work — they are aliases now rather than the interface")

	addr := flag.String("addr", "127.0.0.1:8788", "listen address (host:port)")
	policyPath := flag.String("policy", "./config/policy.json", "path to policy.json")
	auditDir := flag.String("audit-dir", auditDirDefault, "directory for audit JSONL logs")
	tokenFile := flag.String("token-file", "",
		"file holding the bearer /authorize and /reload require (mandatory)")
	execute := flag.Bool("execute", false,
		"answer POST /execute: authorize a tool call, and perform it only when this gateway "+
			"is the performer (fetch or search — a shell call is decided, then answered "+
			"not_performed_here; this process never forks one). Off by default — a gateway "+
			"that only answers is a smaller thing to hold a bearer for")
	healthcheck := flag.Bool("healthcheck", false, "probe a running gateway and exit 0/1")
	printPolicy := flag.Bool("print-policy", false, "print the effective policy as JSON and exit")
	rules := flag.Bool("print-rules", false, "print the rule ids in evaluation order and exit")
	everyRule := flag.Bool("print-rule-ids", false,
		"print EVERY rule id this gateway can write into the audit log, and exit. The "+
			"evaluation order above is the chain; this is the whole vocabulary, including "+
			"the refusals taken before any rule runs and the rows that report an outcome")
	flag.Parse()

	// Which flags were actually typed, because `-addr ""` and a flag nobody passed are
	// different instructions and a zero value cannot tell them apart.
	typed := map[string]bool{}
	flag.Visit(func(f *flag.Flag) { typed[f.Name] = true })

	file, err := loadSettings(*configPath)
	if err != nil {
		fmt.Fprintf(os.Stderr, "openassist-gateway: %v\n", err)
		os.Exit(1)
	}
	*addr = resolve(typed["addr"], *addr, file.Addr, "OPENASSIST_GATEWAY_ADDR", "127.0.0.1:8788")
	*policyPath = resolve(typed["policy"], *policyPath, file.Policy,
		"OPENASSIST_POLICY_PATH", "./config/policy.json")
	*auditDir = resolve(typed["audit-dir"], *auditDir, file.AuditDir,
		"OPENASSIST_AUDIT_DIR", auditDirDefault)
	*tokenFile = resolve(typed["token-file"], *tokenFile, file.TokenFile,
		"OPENASSIST_GATEWAY_TOKEN_FILE", "")
	// The value, not a path to one: this image is `FROM scratch`, with no shell or entrypoint
	// script to write a token to a path before this binary runs, and every other service is
	// handed its bearers as environment. Requiring a file here would mean mounting a writable
	// volume purely to hold one secret.
	//
	// There is deliberately no flag. A bearer on a command line is a bearer in `ps`.
	injectedToken := strings.TrimSpace(os.Getenv("OPENASSIST_GATEWAY_TOKEN"))
	*execute = resolveBool(typed["execute"], *execute, file.Execute,
		envOr("OPENASSIST_GATEWAY_EXECUTE", "") != "")
	// The two the leaves read out of the environment. Set here rather than threaded, because
	// `internal/paths` is the one derivation of where the brains are and every rule asks it;
	// handing it a second source would be two answers to one question.
	if dir := resolve(false, "", file.DataDir, "OPENASSIST_DATA_DIR", ""); dir != "" {
		os.Setenv("OPENASSIST_DATA_DIR", dir)
	}
	if dir := resolve(false, "", file.BrainsDir, "OPENASSIST_BRAINS_DIR", ""); dir != "" {
		os.Setenv("OPENASSIST_BRAINS_DIR", dir)
	}

	switch {
	case *healthcheck:
		os.Exit(probeHealth(*addr))
	case *printPolicy:
		os.Exit(printPolicyJSON(*policyPath))
	case *rules:
		os.Exit(printRules())
	case *everyRule:
		os.Exit(printRuleIDs())
	}

	// A container with no approval key verifies no decision, silently: see KeylessRefusal.
	// Before the bearer, so the one sentence that names the missing variable is the one seen.
	if err := policy.KeylessRefusal(inContainer()); err != nil {
		fmt.Fprintf(os.Stderr, "openassist-gateway: %v\n", err)
		os.Exit(1)
	}

	// A gateway with no bearer answers every local process, which makes the boundary a
	// suggestion to anything that can open a socket, and the one question it answers is
	// what may run. No deployment wants that, so a bearer is required rather than warned
	// about.
	if strings.TrimSpace(*tokenFile) == "" && injectedToken == "" {
		fmt.Fprintf(os.Stderr, "openassist-gateway: a bearer is required — either "+
			"-token-file (OPENASSIST_GATEWAY_TOKEN_FILE) or OPENASSIST_GATEWAY_TOKEN in "+
			"the environment. Without one, /authorize and /reload answer any process that "+
			"can reach this port, and the one question they answer is what may run.\n")
		os.Exit(1)
	}
	// On a socket or on a port, never both. With OPENASSIST_HOP_DIR set this process listens on
	// its socket alone, and only for the uids the hop table lists; a port beside it would be a
	// way in that never asks who is calling. A table it cannot read refuses the start.
	hopDir := os.Getenv(hops.HopDirEnv)
	var hopTable hops.Table
	if hopDir != "" {
		hopTable, err = hops.LoadTable()
		if err != nil {
			fmt.Fprintf(os.Stderr, "openassist-gateway: %v\n", err)
			os.Exit(1)
		}
	} else if err := checkBindAddr(*addr, *execute); err != nil {
		fmt.Fprintf(os.Stderr, "openassist-gateway: %v\n", err)
		os.Exit(1)
	}

	pol, err := policy.LoadPolicy(*policyPath)
	if err != nil {
		log.Fatalf("openassist-gateway: failed to load policy: %v", err)
	}
	// First, before anything reads it: the taint ledger's eager load below prunes by the bound,
	// so with a ledger file already on disk a later set would panic the restart.
	// TestTheRunGrantBoundIsSetBeforeTheTaintLedgerLoads pins the order.
	if err := policy.SetRunGrantTTLSecs(pol.RunGrantTTLSecs); err != nil {
		log.Fatalf("openassist-gateway: %v", err)
	}
	// The policy names what each caller of this socket may reach, and the hop table names who
	// the callers are: the two must agree, or the start is refused naming the key.
	if hopDir != "" {
		if err := checkServices(pol, hopTable); err != nil {
			log.Fatalf("openassist-gateway: %v", err)
		}
	}

	// The spent-approval ledger lives beside the audit log: both are this gateway's own
	// durable record of what it decided, and both must survive the process that decided it.
	policy.SetSpentLedgerDir(*auditDir)
	// Loaded eagerly for the start-up log line: a corrupt or unreadable ledger belongs in the
	// log an operator reads at start-up, not minutes later on whichever approval happens to
	// touch it first. This is not what keeps a broken ledger from refunding a replay:
	// brokenSpentLedger (approvals.go) loads the ledger itself before answering, so that
	// refusal holds even if this line is ever deleted.
	policy.LoadSpentLedger()
	// Beside the spent ledger, and for the same reason: the pause and the tap are minutes
	// or hours apart, and a restart between them is ordinary. A hold that did not survive
	// would turn every approval taken across a restart into a refusal.
	policy.SetHoldsDir(*auditDir)
	// The calls this gateway parked for the owner's morning live beside the holds (`parked/`), and a restart in between is ordinary: they
	// are read back from the files, so nothing about a park is in memory alone.
	policy.SetParksDir(*auditDir)
	// Beside both, because a restart must never drop an ask that doctrine rule 8 already owed
	// (attack rt-08); taint.go owns the ledger.
	policy.SetTaintLedgerDir(*auditDir)
	// Swept at startup, the one moment nothing is mid-decision. One synced line is appended
	// per pause and the whole file is read into memory on the way up, so without this it is
	// the install's entire history and the read grows with it. A failed sweep is not a reason
	// to refuse to start: the file being longer than it needs to be costs memory, never a
	// wrong answer.
	if err := policy.PruneHolds(policy.HoldRetention); err != nil {
		log.Printf("openassist-gateway: could not sweep old holds (%v); continuing with the "+
			"file as it is", err)
	}
	// Loaded eagerly too: a lazy first load would log a corrupt or unreadable taint ledger
	// minutes into the process's life, on whichever request touched it first, where an
	// operator reading start-up logs sees nothing.
	policy.LoadTaintLedger()
	if err := digest.SetMaxActionLen(pol.MaxActionLen); err != nil {
		log.Fatalf("openassist-gateway: %v", err)
	}
	auditor, err := audit.NewAuditor(*auditDir, audit.Limits{MaxLiveCallerKeys: pol.MaxLiveCallerKeys,
		PerCallerQueueDepth: pol.PerCallerQueueDepth, Callers: hopTable.Callers(hopCallee)})
	if err != nil {
		log.Fatalf("openassist-gateway: failed to open audit log: %v", err)
	}
	// Drop held-call spool entries past their retention, and the retired bridge bearer from
	// the audit directory, which the door mounts read-only and so cannot remove itself.
	auditor.SweepHeld(time.Now())
	audit.ForgetBridgeToken(*auditDir)

	// The bearer's path is a fact about this process, so it is given to the policy rather
	// than read from it. A policy file that could declare which files are secret could
	// declare that none are.
	//
	// Empty when the bearer was injected, and that is a real gap rather than a tidy default:
	// this list is how a tool read of the token is refused, and it refuses by path. An
	// environment-held bearer has none. `AbsClean("")` would resolve to the working
	// directory, denying reads of the whole tree, so the empty case is skipped rather than
	// passed through.
	pol.Secrets = nil
	if strings.TrimSpace(*tokenFile) != "" {
		pol.Secrets = []string{paths.AbsClean(*tokenFile)}
	}

	turnGrace, err := turnGraceFromEnv(pol.Boxes)
	if err != nil {
		log.Fatalf("openassist-gateway: %v", err)
	}
	execSigningKey := execSigningKeyFromEnv()

	edge := wireEdge(*policyPath, hopDir, hopTable)

	options := server.Options{
		Outbound: edge.out, EdgeGrants: edge.grants, EdgeBounds: edge.bounds, EdgeGrace: edge.grace,
		PolicyPath: *policyPath, Policy: pol, Auditor: auditor,
		TokenFile: *tokenFile, Token: injectedToken, TurnGrace: turnGrace,
		ExecSigningKey: execSigningKey,
	}
	if injectedToken != "" {
		// The fact, never the value; naming the file would say nothing in a deployment
		// that has none.
		log.Printf("openassist-gateway: /authorize and /reload require the bearer " +
			"injected as OPENASSIST_GATEWAY_TOKEN")
	} else {
		log.Printf("openassist-gateway: /authorize and /reload require the bearer in %s",
			*tokenFile)
	}

	if *execute {
		ledger, err := execledger.OpenLedger(*auditDir)
		if err != nil {
			log.Fatalf("openassist-gateway: cannot execute without an execution ledger: %v", err)
		}
		defer ledger.Close()
		// A ledger that read past damage says so once, here, where an operator is already
		// reading why this process started. Silence would make a power cut indistinguishable
		// from a clean start, and the call it lost track of is the one worth knowing about.
		if note := ledger.Recovered(); note != "" {
			log.Printf("openassist-gateway: %s", note)
		}
		options.Ledger = ledger
		log.Printf("openassist-gateway: /execute will perform the reads it is allowed; a shell " +
			"call is decided here and run in the room")
	}

	httpSrv := server.NewHTTPServer(*addr, server.New(options))
	listening := *addr
	var hopListener net.Listener
	if hopDir != "" {
		hopListener, err = hops.Listen(hopDir, hopCallee, hopTable, log.Printf)
		if err != nil {
			log.Fatalf("openassist-gateway: %v", err)
		}
		httpSrv.ConnContext = hops.ConnContext
		listening = hops.SocketPath(hopDir, hopCallee)
	}
	log.Printf("openassist-gateway listening on %s policy_version=%d namespaces=%d audit_dir=%s",
		listening, pol.Version, len(pol.Namespaces), *auditDir)

	go func() {
		var err error
		if hopListener != nil {
			err = httpSrv.Serve(hopListener)
		} else {
			err = httpSrv.ListenAndServe()
		}
		if err != nil && err != http.ErrServerClosed {
			log.Fatalf("openassist-gateway: listen error: %v", err)
		}
	}()

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, os.Interrupt, syscall.SIGTERM)
	<-sigCh

	log.Printf("openassist-gateway: shutting down")
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := httpSrv.Shutdown(ctx); err != nil {
		log.Printf("openassist-gateway: shutdown error: %v", err)
	}
	if err := auditor.Close(); err != nil {
		log.Printf("openassist-gateway: error closing audit log: %v", err)
	}
}
