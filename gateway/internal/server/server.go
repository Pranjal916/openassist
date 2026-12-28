// Package server is the gateway's doors: the routes, the transport limits, the bearer, and
// the wiring that joins a decision to what performs it.
//
// It decides nothing and performs nothing. `internal/policy` answers what may happen,
// `internal/broker` does what was allowed, and `internal/ticket` carries a permission to a
// process that is not this one. This is the only package that names all of them. It is a
// package rather than a main so that a second harness can mount these routes.
package server

import (
	"crypto/ed25519"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"runtime/debug"
	"sort"
	"strings"
	"sync"
	"time"

	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/capability"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/execledger"
	"openassist/gateway/internal/exectoken"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/ticket"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/policy"
)

// Transport limits. Every one of them exists because the process on the other side of this
// socket is the one being contained: a compromised loop that cannot get a tool call past the
// rules can still try to stop the rules from answering at all.
const (
	// maxBodyBytes caps the request before it is decoded. Without it a single POST can
	// drive the decoder to allocate until the process that authorises every tool call is
	// killed by the OOM reaper, and a dead gateway denies everything.
	maxBodyBytes = 1 << 20 // 1 MiB

	// A connection that sends its request slowly, or reads its response slowly, holds a
	// goroutine and a file descriptor. These bound both ends.
	readHeaderTimeout = 5 * time.Second
	readTimeout       = 15 * time.Second
	idleTimeout       = 60 * time.Second
)

// writeTimeout bounds how long a deciding endpoint may take to answer. A brokered command
// gets its own deadline, extended to cover what was dispatched (extendWriteDeadlineFrom): under
// this bound a command that ran longer would be ledgered `completed` and audited `executed`
// while its answer went to a closed connection, and a retry would be told "already ran" with
// no output.
//
// A var so a test can shorten it instead of waiting out the real limit.
var writeTimeout = 15 * time.Second

// extendWriteDeadlineFrom pushes this one response's deadline out to cover a dispatch, counting from the instant
// supplied so a dispatch that waits on the edge reads the same clock for both of its bounds.
//
// Per RESPONSE, not per server: a slow command must not make every other endpoint patient.
// A connection whose deadline cannot be moved — an HTTP/2 stream, a wrapper that does not
// implement it — is left as it was rather than refused, because the command is still worth
// running and a short answer is better than none.
func extendWriteDeadlineFrom(w http.ResponseWriter, now time.Time, d time.Duration) {
	if err := http.NewResponseController(w).SetWriteDeadline(now.Add(d)); err != nil {
		log.Printf("openassist-gateway: this connection's write deadline could not be extended "+
			"to %s, so a command that runs longer than %s will answer nobody: %v",
			d, writeTimeout, err)
	}
}

// clock is the time a web dispatch's write deadline starts from: time.Now unless a test set now.
func (s *gatewayServer) clock() time.Time {
	if s.now != nil {
		return s.now()
	}
	return time.Now()
}

// Options is everything this package needs from whoever starts it. A struct so a positional
// constructor cannot swap two same-typed fields and serve the wrong policy. `main` supplies
// every field from flags and settings; nothing here reads the environment.
type Options struct {
	// PolicyPath is the file /reload re-reads. Policy is what is enforced until it does.
	PolicyPath string
	Policy     *policy.Policy
	Auditor    *audit.Auditor
	// TokenFile names the instance's bearer. One of TokenFile and Token is REQUIRED: an
	// unauthenticated gateway answers every local process, and the one question it answers
	// is what may run.
	TokenFile string
	// Token is the bearer itself, handed over by the deployment instead of named as a path:
	// the container image is `FROM scratch`, with nothing that could write a token file before
	// the binary starts, and demanding a file would need a writable volume mounted only to
	// hold one secret.
	//
	// It cannot be denylisted: `Secrets` redacts bearers by path and an environment value has
	// none, so a tool read of it is not refused by that mechanism. Whatever gives the cell a
	// shell must scrub the environment.
	Token string
	// Ledger makes a repeated call safe to receive. Nil is a gateway that only answers, and
	// then /execute refuses: a command this gateway cannot write down is one it will not
	// dispatch.
	Ledger *execledger.Ledger
	// TurnGrace is how long a capability keeps answering OK after /turns/end. Zero takes
	// capability.DefaultGrace.
	TurnGrace time.Duration
	// ExecSigningKey signs the exec ticket an allowed shell command is minted with — the
	// sentinel's own asymmetric key, the public half of which the runner verifies with and
	// holds nowhere else. Nil mints no ticket at all, which fails closed: the runner
	// requires one and refuses every command it is not handed.
	ExecSigningKey ed25519.PrivateKey
	// Outbound performs every web fetch and search: the edge, in production. Nil refuses both
	// with a sentence saying no edge is configured.
	Outbound outbound.Outbound
	// EdgeGrants answers the edge's redeem and redirect questions; nil leaves those routes at 404.
	EdgeGrants *outbound.Grants
	// EdgeBounds is the policy file's `edge` block at start; a reload that changes it is refused, naming the key.
	EdgeBounds outbound.Bounds
	// EdgeGrace is how long past a call's own budget the sentinel waits on the edge
	// (OPENASSIST_EDGE_REPLY_GRACE_SECS). It extends the caller's write deadline by the same.
	EdgeGrace time.Duration
}

// New builds the handler for every route this gateway answers. It is exported and returns
// an http.Handler so another harness can mount, wrap and test the routes without a listener.
func New(o Options) http.Handler { return newServer(o).routes() }

// gatewayServer holds the live (reloadable) policy plus the auditor. The policy pointer is
// swapped under mu on /reload and read under mu by every request.
type gatewayServer struct {
	policyPath string
	auditor    *audit.Auditor

	// tokenFile names the instance's bearer; it is empty when the deployment injected token
	// instead. One of the two is required (see Options).
	tokenFile string
	token     string

	// tickets are one-shot permissions for calls this gateway decides and does not perform:
	// a room start, redeemed by the process that holds the room's secrets. Always present: ticketing is not execution.
	tickets *ticket.Tickets

	// rooms are the tools each plugin a trace started a room for may be called with (roomstart.go).
	rooms *roomTools

	// ledger makes a repeated call safe to receive; nil refuses /execute (see Options.Ledger).
	ledger *execledger.Ledger

	// capabilities are the bearers minted per turn rather than per process (doctrine rule 3).
	// Always present: with nothing minted, /turns/check refuses everything.
	capabilities *capability.Store
	turnGrace    time.Duration

	// out performs web fetches and searches (never nil: a missing edge is a refusing stand-in).
	out        outbound.Outbound
	edgeGrants *outbound.Grants
	edgeBounds outbound.Bounds
	edgeGrace  time.Duration
	now        func() time.Time // the clock a web dispatch's write deadline starts from; nil is time.Now

	// execKey signs an exec ticket for an allowed shell command; nil mints none. execOutcomes
	// tracks which nonce each minted ticket carried, so /exec/outcome accepts exactly one
	// report per ticket this gateway signed. Both are always present: with no key,
	// /exec/outcome refuses everything because nothing was minted to match.
	execKey      ed25519.PrivateKey
	execOutcomes *exectoken.Outcomes

	mu     sync.RWMutex
	policy *policy.Policy
	// reloadMu makes one reload whole: the file read, the card's length bound and the policy
	// swap happen under it, so two concurrent reloads cannot leave the bound of one beside
	// the policy of the other. A second reload is refused (409), never queued.
	reloadMu sync.Mutex
	// lastTokenRead rate-limits the re-read in bearerOK. Zero means never read.
	lastTokenRead time.Time
}

// tokenRereadDue reports whether enough time has passed to look at the token file again, and
// marks the attempt.
func (s *gatewayServer) tokenRereadDue() bool {
	const cooldown = time.Second
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.lastTokenRead.IsZero() && time.Since(s.lastTokenRead) < cooldown {
		return false
	}
	s.lastTokenRead = time.Now()
	return true
}

func newServer(o Options) *gatewayServer {
	grace := o.TurnGrace
	if grace <= 0 {
		grace = capability.DefaultGrace
	}
	srv := &gatewayServer{
		policyPath: o.PolicyPath, policy: o.Policy, auditor: o.Auditor,
		// Seeded so an injected bearer is live on the first request: bearerOK falls back to
		// reading the file, and with no file there is nothing to fall back to.
		tokenFile: o.TokenFile, token: strings.TrimSpace(o.Token), ledger: o.Ledger,
		tickets:      ticket.NewTickets(),
		capabilities: capability.NewStoreRemembering(policy.TaskGrantTTL),
		turnGrace:    grace,
		execKey:      o.ExecSigningKey,
		execOutcomes: exectoken.NewOutcomes(),
		out:          withEdge(o.Outbound), edgeGrants: o.EdgeGrants,
		edgeBounds: o.EdgeBounds, edgeGrace: o.EdgeGrace,
	}
	srv.rooms = newRoomTools(srv.capabilities.Minted)
	return srv
}

func (s *gatewayServer) currentPolicy() *policy.Policy {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return s.policy
}

// routes builds the mux with the wrappers every handler needs. Wrapping happens here rather
// than inside each handler so a route added later cannot be the one that forgot.
func (s *gatewayServer) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/authorize", s.handleAuthorize)
	mux.HandleFunc("/verdict", s.handleVerdict)
	mux.HandleFunc("/execute", s.handleExecute)
	mux.HandleFunc("/redeem", s.handleRedeem)
	mux.HandleFunc("/exec/outcome", s.handleExecOutcome)
	mux.HandleFunc("/healthz", s.handleHealthz)
	mux.HandleFunc("/reload", s.handleReload)
	mux.HandleFunc("/grants", s.handleListGrants)
	mux.HandleFunc("/grants/release", s.handleReleaseGrants)
	mux.HandleFunc("/posture/inherit", s.handleInheritPosture)
	mux.HandleFunc("/posture/read", s.handleReadPosture)
	mux.HandleFunc("/grants/revoke", s.handleRevokeGrant)
	mux.HandleFunc("/turns/begin", s.handleTurnsBegin)
	mux.HandleFunc("/turns/end", s.handleTurnsEnd)
	mux.HandleFunc("/turns/check", s.handleTurnsCheck)
	mux.HandleFunc("/turns/child", s.handleTurnsChild)
	mux.HandleFunc("/turns/say", s.handleTurnsSay)
	mux.HandleFunc("/turns/answer", s.handleTurnsAnswer)
	mux.HandleFunc("/turns/thread", s.handleTurnsThread)
	mux.HandleFunc("/turns/summary", s.handleTurnsSummary)
	mux.HandleFunc("/turns/recalled", s.handleTurnsRecalled)
	mux.HandleFunc("/provenance/mint", s.handleProvenanceMint)
	mux.HandleFunc("/provenance/verify", s.handleProvenanceVerify)
	mux.HandleFunc("/provenance/backfill", s.handleProvenanceBackfill)
	mux.HandleFunc("/provenance/summary", s.handleProvenanceSummary)
	mux.HandleFunc("/parks/settle", s.handleParksSettle)
	mux.HandleFunc("/parks/close", s.handleParksClose)
	mux.Handle(outbound.EdgePrefix, s.edgeRoutes())
	return s.recoverPanics(s.serviceGate(mux))
}

// recoverPanics turns a panic into a 500 with a rule id and a logged stack. net/http
// already recovers a handler panic; the point is what the caller sees. A bare connection
// reset reads as a gateway that is not running, which core treats as deny, hiding a crash
// behind a routine-looking refusal.
func (s *gatewayServer) recoverPanics(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer func() {
			if v := recover(); v != nil {
				log.Printf("openassist-gateway: panic serving %s: %v\n%s", r.URL.Path, v, debug.Stack())
				writeJSON(w, http.StatusInternalServerError, v1.Response{
					Version: v1.Version,
					Decision: policy.Decision{
						Decision: policy.DecisionDeny,
						Rule:     policy.RuleGatewayPanic,
						Reason: "the gateway failed while deciding this call; nothing was " +
							"authorised",
					}})
			}
		}()
		next.ServeHTTP(w, r)
	})
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

// refuse records a denial and answers it. Every refusal is audited, including those before
// a body is parsed: a refusal that leaves no row is indistinguishable from a call that was
// never made.
//
// callerKey is audit.Unauthenticated for a refusal reached before authentication succeeds
// (bad method, no bearer) and the real derived key after — see bearerOrCapability.
func (s *gatewayServer) refuse(w http.ResponseWriter, status int, call policy.ToolCall,
	rule, reason string, start time.Time, callerKey audit.Attribution) {
	d := policy.Decision{Decision: policy.DecisionDeny, Rule: rule, Reason: reason}
	// A refusal that cannot be recorded is still a refusal — nothing was permitted — so
	// unlike the allow path this one logs and answers rather than changing the verdict.
	if err := s.auditor.RecordFactFor(callerKey, call, d, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: audit write failed on a refusal: %v", err)
	}
	// A v1.Response like every other answer: the schema requires `version`, which a bare
	// Decision lacks.
	writeJSON(w, status, v1.Response{Version: v1.Version, Decision: d})
}

func (s *gatewayServer) handleAuthorize(w http.ResponseWriter, r *http.Request) {
	start := time.Now()
	if r.Method != http.MethodPost {
		s.refuse(w, http.StatusMethodNotAllowed, policy.ToolCall{},
			policy.RuleBadMethod, "POST required", start, audit.Unauthenticated)
		return
	}
	capTrace, capParent, capParentSpan, capDepth, viaCapability, authed, callerKey := s.bearerOrCapability(r)
	if !authed {
		s.refuse(w, http.StatusUnauthorized, policy.ToolCall{}, policy.RuleUnauthenticated,
			"Authorization: Bearer <the instance's api token> required", start, callerKey)
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
	var call policy.ToolCall
	if err := json.NewDecoder(r.Body).Decode(&call); err != nil {
		s.refuse(w, http.StatusBadRequest, call, policy.RuleMalformedRequest,
			fmt.Sprintf("request body could not be parsed as a tool call: %v", err), start, callerKey)
		return
	}
	if viaCapability && (call.TraceID != capTrace || call.ParentTraceID != capParent ||
		call.ParentSpanID != capParentSpan) {
		s.refuse(w, http.StatusForbidden, call, policy.RuleTraceNotYours,
			fmt.Sprintf("this capability was minted for trace %s; it authorises only that "+
				"trace_id and the lineage it was minted under", capTrace), start, callerKey)
		return
	}
	if s.refuseCall(w, r, viaCapability, call, start, callerKey) {
		return
	}
	if viaCapability {
		// Depth comes from the capability's own recorded depth, overwritten before the rules see
		// it: a caller must not be able to claim a shallower depth than it was minted at.
		s.stampCaller(&call, r, capDepth)
	}
	if call.Tool == roomStartTool {
		s.decideRoomStart(w, call, viaCapability, callerKey, start)
		return
	}
	pol := s.currentPolicy()
	d := pol.Authorize(call)
	// The runner's ticket for an allowed shell command is minted before the record is written: a
	// decision that cannot be recorded never hands one out.
	execTicket := s.execTicketFor(call, d)

	// A decision whose record cannot be written is refused. Internal actions flow without a
	// human because they leave a durable record, so an allow with no row would be a permission
	// granted for a reason that did not happen: a full disk would turn the strictest posture
	// into the most permissive one. A denial with a rule id is also more legible to a caller
	// than a 200 that looks healthy.
	if err := s.auditor.RecordTicketedFor(callerKey, call, d, time.Since(start).Microseconds(), execTicket != ""); err != nil {
		log.Printf("openassist-gateway: audit write failed, refusing the call: %v", err)
		writeJSON(w, http.StatusServiceUnavailable, v1.Response{Version: v1.Version,
			Decision: policy.Decision{
				Decision: policy.DecisionDeny,
				Rule:     policy.RuleAuditUnwritable,
				Reason: "this call could not be recorded, and an action that leaves no " +
					"record is not one this machine takes: actions flow here because they " +
					"are audited, so an unwritable audit is a refusal rather than a warning",
			}})
		return
	}
	// Rule 8's side effect runs after the row is written: a read this machine could not record
	// is not one it recognises as having happened. Write-ahead or deny, as for the audit row:
	// an allow whose taint row cannot be written durably is not handed out, because a restart
	// before the next write would leave the trace clean with the read already delivered
	// (RecordRead has the full argument). The ticket does not go back; it was minted off the
	// allow this denial replaces, so the allow row above can say `ticket` for a permit that was
	// minted and never handed out: the denial row written beside it is the account of the call.
	if !pol.RecordRead(call, d) {
		s.denyTaintLedgerUnwritable(w, call, start, callerKey)
		return
	}
	writeJSON(w, http.StatusOK, v1.Response{
		Version: v1.Version, Decision: d, ExecTicket: execTicket,
		// Effects and Posture are what this gateway understood, so a caller draws its approval
		// card from that reading rather than from its own reading of the raw arguments.
		Effects: pol.EffectsOf(call), Posture: postureOfCall(pol, call),
	})
}

// handleHealthz says whether this gateway is up and, to a caller holding the bearer, what it
// is enforcing. Liveness is answered to anybody. The loaded policy, its hash and the owner's
// brain names describe the boundary and the machine, so they are not handed to every process
// that can open a socket. The detail is what `core.memory.brains` asserts against after a
// reload.
func (s *gatewayServer) handleHealthz(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.ReloadResponse{Version: v1.Version, Error: "GET required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusOK, v1.HealthResponse{Version: v1.Version, Status: "ok"})
		return
	}

	pol := s.currentPolicy()
	names := make([]string, 0, len(pol.Namespaces))
	for name := range pol.Namespaces {
		names = append(names, name)
	}
	sort.Strings(names)
	live := 0
	if s.tickets != nil {
		live = s.tickets.Live()
	}
	execPub := ""
	if s.execKey != nil {
		execPub = exectoken.PublicKeyBase64(s.execKey)
	}
	writeJSON(w, http.StatusOK, v1.HealthResponse{
		Version: v1.Version,
		Status:  "ok",
		// Executes tells a supervisor a gateway that only answers from one that runs commands;
		// otherwise an adopted wrong process refuses every shell call at `broker-unavailable` with
		// nothing saying why.
		Executes:      s.ledger != nil,
		PolicyVersion: pol.Version,
		PolicySHA256:  pol.SHA256,
		TicketsLive:   live,
		Namespaces:    names,
		// The runner's other half, reported so a mismatch with OPENASSIST_EXEC_PUBLIC_KEY is
		// diagnosable rather than surfacing only as every shell call refused bad_signature.
		ExecPublicKey: execPub,
		// Which plugins of the store are off here and why: the console lists a plugin as installed from the files it wrote.
		Plugins: pol.PluginHealth(),
	})
}

// handleReload re-reads the policy from disk. On error it keeps serving the policy it has
// and answers 500: a gateway running with no policy at all is the one state worse than a
// gateway running with a stale one.
func (s *gatewayServer) handleReload(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed,
			v1.ReloadResponse{Version: v1.Version, Error: "POST required"})
		return
	}
	if !s.bearerOK(r) {
		writeJSON(w, http.StatusUnauthorized, v1.ReloadResponse{Version: v1.Version,
			Error: "Authorization: Bearer <the instance's api token> required"})
		return
	}

	// A reload already in flight is not queued behind: a load that blocks (a FIFO at the policy
	// path) would otherwise park every later request.
	if !s.reloadMu.TryLock() {
		writeJSON(w, http.StatusConflict, v1.ReloadResponse{Version: v1.Version,
			Error: "a reload is in flight"})
		return
	}
	defer s.reloadMu.Unlock()
	newPolicy, err := policy.LoadPolicy(s.policyPath)
	if err != nil {
		log.Printf("openassist-gateway: reload failed, keeping existing policy: %v", err)
		writeJSON(w, http.StatusInternalServerError,
			v1.ReloadResponse{Version: v1.Version, Error: err.Error()})
		return
	}
	// Carried across the reload: the bearer's path comes from a flag, not the file, so a fresh
	// load knows nothing of it, and dropping it would turn a rule off.
	newPolicy.Secrets = s.currentPolicy().Secrets

	// The fairness bounds are fixed at start: the auditor's queues are sized and reserved once,
	// so a reload that changes either would claim a bound nothing enforces and is refused,
	// naming the key.
	running := s.currentPolicy()
	for _, key := range []struct {
		name     string
		old, new int
	}{{"max_live_caller_keys", running.MaxLiveCallerKeys, newPolicy.MaxLiveCallerKeys},
		{"per_caller_queue_depth", running.PerCallerQueueDepth, newPolicy.PerCallerQueueDepth}} {
		if key.old != key.new {
			err := fmt.Errorf("restart to change %s (running %d, file says %d)", key.name, key.old, key.new)
			log.Printf("openassist-gateway: reload failed, keeping existing policy: %v", err)
			writeJSON(w, http.StatusInternalServerError,
				v1.ReloadResponse{Version: v1.Version, Error: err.Error()})
			return
		}
	}

	if !s.holdSettingsToTheNewBounds(w, newPolicy) {
		return
	}
	// The card's length bound is part of the policy, so a reload applies it as startup does. A
	// value the digest refuses refuses the reload; the old policy and the old bound stay live.
	if err := digest.SetMaxActionLen(newPolicy.MaxActionLen); err != nil {
		log.Printf("openassist-gateway: reload failed, keeping existing policy: %v", err)
		writeJSON(w, http.StatusInternalServerError,
			v1.ReloadResponse{Version: v1.Version, Error: err.Error()})
		return
	}
	if err := policy.SetRunGrantTTLSecs(newPolicy.RunGrantTTLSecs); err != nil {
		log.Printf("openassist-gateway: reload failed, keeping existing policy: %v", err)
		writeJSON(w, http.StatusInternalServerError,
			v1.ReloadResponse{Version: v1.Version, Error: err.Error()})
		return
	}

	s.mu.Lock()
	s.policy = newPolicy
	s.mu.Unlock()
	writeJSON(w, http.StatusOK, v1.ReloadResponse{Version: v1.Version,
		Status: "reloaded", PolicyVersion: newPolicy.Version})
}

// holdSettingsToTheNewBounds is what /reload checks before it swaps anything: the turn grace, the edge's
// bounds and the service grants against the new policy. A failure is answered here (500, naming the key)
// and false returned.
func (s *gatewayServer) holdSettingsToTheNewBounds(w http.ResponseWriter, newPolicy *policy.Policy) bool {
	// THE TURN GRACE IS FIXED AT START: a reload whose bound is under it is refused naming the key.
	err := CheckTurnGrace(s.turnGrace, false, newPolicy.Boxes)
	if err == nil {
		err = s.checkEdgeBounds()
	}
	if err == nil {
		err = s.checkServiceGrants(newPolicy)
	}
	if err != nil {
		log.Printf("openassist-gateway: reload failed, keeping existing policy: %v", err)
		writeJSON(w, http.StatusInternalServerError, v1.ReloadResponse{Version: v1.Version, Error: err.Error()})
		return false
	}
	return true
}

// NewHTTPServer wires the mux with the transport limits above. Exported with New: a
// listener configured without them is a gateway one slow connection can hold open.
func NewHTTPServer(addr string, h http.Handler) *http.Server {
	return &http.Server{
		Addr:              addr,
		Handler:           h,
		ReadHeaderTimeout: readHeaderTimeout,
		ReadTimeout:       readTimeout,
		WriteTimeout:      writeTimeout,
		IdleTimeout:       idleTimeout,
	}
}
