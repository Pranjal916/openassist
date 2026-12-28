package server

import (
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"strings"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/audit"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/execledger"
	"openassist/gateway/internal/outbound"
	"openassist/gateway/internal/policy"
)

// handleExecute decides a call and, if it may, runs it, in one round trip. That is the
// design: authorize, hand back a token, execute with the token would put a second door on
// the dispatcher, and a door reachable with a token is reachable by whoever holds one. Here
// the chain and the dispatch are the same function, so no path to the broker avoids the chain.
//
// The order cannot be rearranged:
//
//  1. The rules decide, with the same policy and chain as /authorize, and spend nothing. An
//     approval the chain accepts is still unspent here.
//  2. The decision is recorded, and a decision that cannot be recorded is not taken. An
//     internal action flows here without a human because it leaves a durable record, so an
//     unwritable log is a refusal rather than a warning.
//  3. A tap needs a pause this process held, and 4. the call needs an arm this gateway
//     performs or decides for the room. Either one failing answers without spending the
//     tap: burning it on a call that then does not run costs the owner a second tap for
//     nothing.
//  5. The tap is spent, atomically: of two presentations of one tap, one gets past here.
//  6. Only then is the execution ledger told the call is about to run, which syncs to the
//     disk before it answers, so a crash after this point leaves a call that may have run
//     and is never retried. Only then does the call run.
//
// The outcome is a second audit row: one row written afterwards would leave no record,
// after a crash mid-command, that the gateway allowed it at all.
func (s *gatewayServer) handleExecute(w http.ResponseWriter, r *http.Request) {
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
	if s.ledger == nil {
		s.refuse(w, http.StatusNotImplemented, policy.ToolCall{}, policy.RuleBrokerUnavailable,
			"this gateway answers questions and does not run commands; it was started "+
				"without an execution ledger, and a command it cannot write down is a "+
				"command it will not dispatch", start, callerKey)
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
		// Depth, principal and scope are DERIVED from the capability, never the caller's own claim (see handleAuthorize): a job's own
		// read (policy/jobegress.go) is decided on the principal, here as on /authorize, so it is performed only for the job its row names.
		s.stampCaller(&call, r, capDepth)
	}

	pol := s.currentPolicy()
	verdict := pol.Decide(call)
	decision := verdict.Decision
	if !s.recorded(w, call, decision, start, callerKey) {
		return
	}
	if decision.Decision != policy.DecisionAllow {
		s.answerUnallowed(w, call, decision, pol)
		return
	}

	// A tap spent here needs a pause this gateway held. The chain has accepted the approval
	// (the tool matches, the tag verifies over the fingerprint of these arguments, the tap is
	// unspent) but cannot know whether this process ever asked anybody. On /authorize that buys
	// an opinion; here it buys a shell. So this door asks the one question the chain cannot: is
	// there a hold, written when this gateway answered `need_approval`, for these exact
	// arguments and this tool.
	if verdict.Spends() {
		if _, held := pol.Spendable(call); !held {
			s.notRun(w, call, decision, start, callerKey, v1.NotPerformedHere,
				policy.RuleBrokerCannotPerform,
				"this call presents an approval and this gateway never asked anybody about "+
					"it. An approval is spent here only against a pause this process "+
					"recorded, so ask again and tap the card that comes back.")
			return
		}
	}

	// The arm is chosen before the spend and before the ledger. The effects the rules were given
	// decide what this gateway can perform, and a call it cannot perform must not burn a tap or a
	// ledger key, write an `executed` row or fork anything: it is answered, and the caller runs
	// it or does not.
	//
	// The arm comes from the effects, never from `tool_input["command"]`. That key is on the
	// shell's schema and nothing else, so a scan for it would run `/bin/bash -c ""` for any
	// allowed tool that carries one (`Read`, `read_note`), answer `ran: true, exit 0`, burn a
	// ledger key, land an `executed` row, and run an inert connector tool whose manifest lists a
	// `command` argument as a real shell.
	arm, why := s.armFor(call.Tool, pol.EffectsOf(call))
	if arm == armNone {
		// Rule 8's side effect on this return path too. This branch returns before the spend and
		// before the moment `RecordRead` is normally called, so an allowed read this gateway does not
		// perform (an MCP tool, `recall_output`, `load_skill`, `memory_read`) would
		// arrive untainted through /execute rather than /authorize, a route choice a hijacked agent
		// makes on purpose. `decision` is final here, the spend below never running for this arm, but
		// write-ahead or deny still applies: an allow whose taint row cannot be written durably is
		// refused as /authorize refuses it, before the caller is told it may perform the read itself.
		if !pol.RecordRead(call, decision) {
			s.denyTaintLedgerUnwritable(w, call, start, callerKey)
			return
		}
		s.notRun(w, call, decision, start, callerKey, v1.NotPerformedHere, policy.RuleBrokerCannotPerform, why)
		return
	}

	// THE SPEND. A shell spends here too, though nothing forks for it: the room performs the
	// shell, and this allow is its permission, so the verdict that authorises it is the one
	// that burns the tap.
	if verdict.Spends() {
		if fresh, spent := pol.Spend(call, verdict); !spent {
			// ANOTHER PRESENTATION SPENT IT FIRST, or the burn could not be made durable. The
			// allow recorded above stands as what was decided; this row is what the call got.
			if !s.recorded(w, call, fresh, start, callerKey) {
				return
			}
			if fresh.Decision != policy.DecisionAllow {
				s.answerUnallowed(w, call, fresh, pol)
				return
			}
			decision = fresh
		}
	}

	// Rule 8's side effect. `decision` is confirmed allow on every path above, so this is the
	// moment /authorize records a read at: after the decision row, before this gateway acts.
	// Write-ahead or deny: before the shell leaves below and before `dispatch` fetches or
	// searches, because those are the untrusted bytes this call would deliver, and a taint row
	// that cannot be written durably means refusing to deliver them rather than delivering them
	// unrecorded.
	if !pol.RecordRead(call, decision) {
		s.denyTaintLedgerUnwritable(w, call, start, callerKey)
		return
	}

	// The shell leaves here, through armNone's door rather than a refusal because the rules did
	// allow it: the answer says this gateway does not perform it, the sentence it gives any
	// allowed call it decides and does not run.
	//
	// It leaves before the ledger on purpose. The tap is the owner's permission and is spent
	// above; the ledger key says this process ran the call, and a key burned here would make
	// the caller's second ask "already ran" for a command that never ran.
	if arm == armShell {
		s.notRun(w, call, decision, start, callerKey, v1.NotPerformedHere,
			policy.RuleBrokerCannotPerform,
			"shell runs in the room; this gateway decides and does not fork")
		return
	}

	s.dispatch(r, w, call, decision, pol, arm, start, callerKey)
}

// recorded writes the decision row, and answers the refusal itself when it cannot: a decision
// whose record cannot be written is not taken.
func (s *gatewayServer) recorded(w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, start time.Time, callerKey audit.Attribution) bool {
	if err := s.auditor.RecordFor(callerKey, call, decision, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: audit write failed, refusing the call: %v", err)
		writeJSON(w, http.StatusServiceUnavailable, v1.Response{Version: v1.Version, Decision: policy.Decision{
			Decision: policy.DecisionDeny,
			Rule:     policy.RuleAuditUnwritable,
			Reason: "this call could not be recorded, and an action that leaves no record " +
				"is not one this machine takes",
		}})
		return false
	}
	return true
}

func (s *gatewayServer) answerUnallowed(w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, pol *policy.Policy) {
	answer := v1.Response{Version: v1.Version, Decision: decision, Effects: pol.EffectsOf(call),
		Posture: postureOf(call.TraceID)}
	if decision.Decision == policy.DecisionNeedApproval {
		// THE PAUSE HAS A NAME. Spending the approval on this door needs a hold this
		// process recorded, so the caller is told which one to come back with rather than
		// having to reconstruct it.
		answer.HoldID = call.SpanID
	}
	writeJSON(w, http.StatusOK, answer)
}

// dispatch runs an allowed call on the arm `handleExecute` picked, once.
func (s *gatewayServer) dispatch(r *http.Request, w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, pol *policy.Policy, arm arm, start time.Time, callerKey audit.Attribution) {
	// The key binds the call, not just its name: a caller reusing one id for two different
	// commands would otherwise have the second answered "already ran". With the arguments bound,
	// a repeat is recognised and a different command is a different call with its own decision.
	key := call.TraceID + ":" + call.SpanID + ":" + call.ToolUseID + ":" +
		digest.InputSHA256(call.Tool, call.ToolInput,
			digest.Context{Ns: call.Ns, Cwd: call.Cwd})

	verdict, prior, err := s.ledger.Begin(key)
	if err != nil {
		s.notRun(w, call, decision, start, callerKey, v1.DispatchFailed, policy.RuleBrokerDispatchFailed,
			fmt.Sprintf("this command was not dispatched: %v", err))
		return
	}
	switch verdict {
	case execledger.Already:
		s.notRunWith(w, call, decision, prior.ExitCode, start, callerKey,
			v1.AlreadyRan, policy.RuleBrokerAlreadyRan,
			"this exact call has already run on this machine, and its output went to "+
				"whichever caller asked first. It is not run a second time.")
		return
	case execledger.InFlight:
		s.notRun(w, call, decision, start, callerKey, v1.InFlight, policy.RuleBrokerInFlight,
			"this exact call is running right now. A second copy is not started.")
		return
	case execledger.Unknown:
		s.notRun(w, call, decision, start, callerKey, v1.OutcomeUnknown, policy.RuleBrokerOutcomeUnknown,
			"this exact call was in flight when a previous gateway stopped. Whether it ran "+
				"cannot be recovered, so it is not repeated — ask for it again deliberately "+
				"if it needs to happen.")
		return
	}

	if arm == armSearch {
		s.search(r, w, call, decision, pol, key, start, callerKey)
		return
	}
	// What is left is armFetch: handleExecute answered armNone and armShell before calling
	// dispatch, and the two arms above returned, so this is the read this gateway performs
	// itself (fetch takes NetEffects(fx)[0] on that promise).
	s.fetch(r, w, call, decision, pol, key, start, callerKey)
}

type arm int

const (
	armNone arm = iota // this gateway cannot perform it; it is answered and not run
	armShell
	armFetch
	armSearch
)

// armFor picks the arm from the effects, and says why when there is none.
//
// The shell arm is exactly one exact exec effect. A filesystem effect may accompany it (a
// redirect derives both), but two commands or an uncertain one is not something this gateway
// can be sure it is running once. A call with no exec effect is fetchArmFor's question.
func (s *gatewayServer) armFor(tool string, fx []v1.Effect) (arm, string) {
	if tool == policy.SearchToolName {
		return searchArmFor(fx)
	}
	execs := policy.ExecEffects(fx)
	switch {
	case len(execs) == 0:
		return s.fetchArmFor(tool, fx)
	case len(execs) > 1:
		return armNone, "this call would run more than one program, and this gateway " +
			"dispatches one. Nothing was run."
	}
	if execs[0].Certainty != v1.Exact {
		return armNone, "this gateway could not read what this call would run, so it did " +
			"not run it: " + execs[0].Why
	}
	if line, ok := policy.CommandLine(fx); !ok || strings.TrimSpace(line) == "" {
		return armNone, "this call declares a command and carries no command line, so " +
			"there is nothing to run."
	}
	return armShell, ""
}

// fetchArmFor decides whether a call with no exec effect is one this gateway fetches.
//
// The arm is exactly one exact net effect that carries nothing out, with two named
// exceptions. `Sends` is what the direction rule weighs, and this arm is the one that does
// not send: no body, GET or HEAD, except a `web_fetch` URL's own query string or a path
// carrying content (`policy.IsFetchQueryEffect`), which `policy.askAboutFetchQuery` already
// showed the owner on a card before this runs, and the registry search's query
// (`policy.IsRegistrySearchEffect`), which only the install job's row admits, in its one shape. A call carrying any other content is not a
// fetch this gateway makes on anyone's behalf, whatever host it names: the send side goes
// through hostd's provider wire, where the credential is.
func (s *gatewayServer) fetchArmFor(tool string, fx []v1.Effect) (arm, string) {
	nets := policy.NetEffects(fx)
	switch {
	case len(nets) == 0:
		return armNone, "this call was allowed and is not something this gateway performs. " +
			"It runs no command and reads no url here, so nothing was dispatched and no " +
			"execution was recorded — perform it wherever it belongs."
	case len(nets) > 1:
		return armNone, "this call would reach more than one destination, and this gateway " +
			"fetches one. Nothing was fetched."
	}
	e := nets[0]
	switch {
	case e.Certainty != v1.Exact:
		return armNone, "this gateway could not say where this call goes, so it did not go " +
			"there: " + e.Why
	case e.Sends && !policy.IsFetchQueryEffect(tool, e) && !policy.IsRegistrySearchEffect(tool, e):
		return armNone, "this call carries content out, and this gateway performs reads. " +
			"Nothing was sent from here."
	case e.Cred != "":
		// A credentialled effect is never performed here: this process holds no credential.
		return armNone, "this call is signed with a credential this gateway does not hold, " +
			"so it is decided here and performed by the process that does."
	case e.Method != "" && e.Method != http.MethodGet && e.Method != http.MethodHead:
		return armNone, "this gateway performs GET and HEAD, and this call is a " + e.Method
	}
	if tool == policy.SourceToolName {
		// THE SOURCE ACL, before the ledger: a download goes to a source host or nowhere, whatever the allowlist admits for a page.
		if err := outbound.SourceURLAllowed(e.URL); err != nil {
			return armNone, err.Error() + ". Nothing was fetched."
		}
	}
	return armFetch, ""
}

// searchArmFor admits a `web_search` whose one effect is the query going to the search host.
// The name picks the performer, and the effect must still be the one the rules decided:
// exactly one exact net effect whose cargo is `query` and nothing signed.
func searchArmFor(fx []v1.Effect) (arm, string) {
	nets := policy.NetEffects(fx)
	if len(nets) != 1 || len(fx) != 1 {
		return armNone, "this search would do more than send one query to one host, so " +
			"nothing was sent."
	}
	e := nets[0]
	if e.Certainty != v1.Exact || !e.Sends || e.SendField != "query" || e.Cred != "" {
		return armNone, "this search carries something other than its query, so nothing " +
			"was sent."
	}
	return armSearch, ""
}

// search sends the approved query to the search host and answers with the results, or with
// the search's own sentence for why there are none.
//
// `Ran` IS TRUE FOR A REFUSAL PAGE TOO: the request left and the engine answered, so the
// ledger key is spent and the outcome row says what came back. `Note` carries the sentence;
// `Body` is empty, so a caller cannot mistake a refusal for results.
func (s *gatewayServer) search(r *http.Request, w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, pol *policy.Policy, key string, start time.Time, callerKey audit.Attribution) {
	fx := pol.EffectsOf(call)
	target := policy.NetEffects(fx)[0]
	query, _ := call.ToolInput["query"].(string)

	timeout := call.Budget()
	// TWO GRACES: the wait on the edge ends at (a little after the start) + budget + grace, and the
	// typed answer for a hung edge is written after that; the second grace is the time to write it.
	extendWriteDeadlineFrom(w, s.clock(), timeout+2*s.edgeGrace)

	result, err := s.out.Search(r.Context(), outbound.SearchRequest{
		Base: target.URL, Query: query, Timeout: timeout,
	})
	if err != nil {
		if ledgerErr := s.ledger.Finish(key, 0, false, true); ledgerErr != nil {
			log.Printf("openassist-gateway: the execution ledger could not record an outcome: %v",
				ledgerErr)
		}
		s.notRun(w, call, decision, start, callerKey, v1.DispatchFailed,
			policy.RuleBrokerDispatchFailed, err.Error())
		return
	}
	pol.IssueDelivered(call.TraceID, nil, strings.Join(result.Lines, "\n")) // each line carries its result's link
	s.answerSearch(w, call, decision, fx, key, result, start, callerKey)
}

// answerSearch records a search the engine answered and writes the answer: the ledger, the
// audit outcome and the wire all from the one `result`, so the `outcome` a caller branches
// on is the value the counter counted, never a second classification of the same page.
func (s *gatewayServer) answerSearch(w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, fx []v1.Effect, key string, result outbound.SearchResult,
	start time.Time, callerKey audit.Attribution) {
	if ledgerErr := s.ledger.Finish(key, result.Status, result.TimedOut, false); ledgerErr != nil {
		log.Printf("openassist-gateway: the execution ledger could not record an outcome: %v",
			ledgerErr)
	}
	if err := s.auditor.RecordOutcomeFor(callerKey, call, audit.Outcome{
		Rule: policy.RuleBrokerSearched, ExitCode: &result.Status, TimedOut: result.TimedOut,
		Outcome: result.Outcome, Results: len(result.Lines),
	}, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: the outcome of an allowed search was not recorded: %v", err)
	}
	writeJSON(w, http.StatusOK, v1.Response{
		Version: v1.Version, Decision: decision, Ran: true, Effects: fx,
		Status: result.Status, FinalURL: result.URL, TimedOut: result.TimedOut,
		Body: strings.Join(result.Lines, "\n"), Note: result.Refused, Outcome: result.Outcome,
		Posture: postureOf(call.TraceID),
	})
}

func (s *gatewayServer) fetch(r *http.Request, w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, pol *policy.Policy, key string, start time.Time, callerKey audit.Attribution) {
	fx := pol.EffectsOf(call)
	target := policy.NetEffects(fx)[0]

	source := call.Tool == policy.SourceToolName
	timeout := call.Budget()
	if source {
		timeout = sourceBudget(call.TimeoutS, s.edgeBounds)
	}
	// TWO GRACES: the wait on the edge ends at (a little after the start) + budget + grace, and the
	// typed answer for a hung edge is written after that; the second grace is the time to write it.
	extendWriteDeadlineFrom(w, s.clock(), timeout+2*s.edgeGrace)

	// A SOURCE STREAMS THROUGH (outbound/frames.go): once the edge has the host's answer, this
	// reply opens as frames with the decision in its head, and the bytes pass on as they arrive.
	var sink func(outbound.FetchResult) io.Writer
	streamed := false
	if source {
		sink = func(head outbound.FetchResult) io.Writer {
			streamed = true
			w.Header().Set("Content-Type", outbound.SourceContentType)
			w.WriteHeader(http.StatusOK)
			_ = outbound.WriteJSONFrame(w, outbound.FrameHead, v1.Response{
				Version: v1.Version, Decision: decision, Ran: true, Effects: fx,
				Status: head.Status, ContentType: head.ContentType, FinalURL: head.FinalURL,
				Posture: postureOf(call.TraceID)})
			return outbound.NewDataFrames(w)
		}
	}
	result, err := s.out.Fetch(r.Context(), outbound.FetchRequest{
		URL: target.URL, Method: target.Method, Timeout: timeout, Source: source, Sink: sink,
		// THE RULE CHAIN, AS A CLOSURE. The broker never learns what a policy is; it asks
		// this for the first url and again for every redirect, so a permission granted for
		// one destination is not a permission for wherever that destination points.
		Decide: func(url string) error { return s.mayReach(call, pol, url) },
	})
	if err != nil && streamed {
		// THE REPLY HAS OPENED, so the failure is its tail: the call ran and did not finish.
		if ledgerErr := s.ledger.Finish(key, 0, false, true); ledgerErr != nil {
			log.Printf("openassist-gateway: the execution ledger could not record an outcome: %v",
				ledgerErr)
		}
		if auditErr := s.auditor.RecordOutcomeFor(callerKey, call, audit.Outcome{
			Rule: policy.RuleBrokerDispatchFailed, Failed: err.Error(),
		}, time.Since(start).Microseconds()); auditErr != nil {
			log.Printf("openassist-gateway: the outcome of an allowed fetch was not recorded: %v", auditErr)
		}
		_ = outbound.WriteJSONFrame(w, outbound.FrameTail, outbound.SourceTail{Error: err.Error()})
		return
	}
	if err != nil {
		if ledgerErr := s.ledger.Finish(key, 0, false, true); ledgerErr != nil {
			log.Printf("openassist-gateway: the execution ledger could not record an outcome: %v",
				ledgerErr)
		}
		s.notRun(w, call, decision, start, callerKey, v1.DispatchFailed,
			policy.RuleBrokerDispatchFailed, err.Error())
		return
	}
	if ledgerErr := s.ledger.Finish(key, result.Status, result.TimedOut, false); ledgerErr != nil {
		log.Printf("openassist-gateway: the execution ledger could not record an outcome: %v",
			ledgerErr)
	}

	if err := s.auditor.RecordOutcomeFor(callerKey, call, audit.Outcome{
		Rule: policy.RuleBrokerFetched, ExitCode: &result.Status,
		TimedOut: result.TimedOut, Dropped: result.Dropped,
	}, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: the outcome of an allowed fetch was not recorded: %v", err)
	}
	if source {
		pol.IssueFetched(call.TraceID, result.FinalURL, "") // a tarball names no link a later fetch could be issued
		if !streamed {
			sink(result) // an answer with no body (an edge that sent JSON) still opens as frames
		}
		_ = outbound.WriteJSONFrame(w, outbound.FrameTail, outbound.SourceTail{Dropped: result.Dropped,
			TimedOut: result.TimedOut, Total: result.Total, Cap: result.Cap})
		return
	}
	pol.IssueFetched(call.TraceID, result.FinalURL, result.Body) // the page's own links are page links (policy/picked_link.go)
	writeJSON(w, http.StatusOK, v1.Response{
		Version: v1.Version, Decision: decision, Ran: true, Effects: fx,
		Status: result.Status, ContentType: result.ContentType, FinalURL: result.FinalURL,
		Body: result.Body, Dropped: result.Dropped, TimedOut: result.TimedOut,
		Posture: postureOf(call.TraceID),
	})
}

// sourceBudget is how long a `fetch_source` download may take: the caller's ask, clamped to
// [1s, edge.source_secs_max] rather than to a command's ceiling (`v1.DefaultTimeout`), because a
// large tarball is minutes. The edge clamps it again to its own working value.
func sourceBudget(askedS float64, bounds outbound.Bounds) time.Duration {
	ceiling := time.Duration(bounds["source_secs_max"]) * time.Second
	if ceiling <= 0 {
		ceiling = v1.DefaultTimeout
	}
	asked := time.Duration(askedS * float64(time.Second))
	switch {
	case askedS <= 0 || asked > ceiling:
		return ceiling
	case asked < time.Second:
		return time.Second
	}
	return asked
}

// mayReach asks the rule chain about one destination, as the same call with that url. A
// redirect target is decided by re-deriving the whole call with the new destination and
// walking the chain (allowlist, direction split, everything), not by a host comparison
// written here: a second reading of "may this go there" is how two come to disagree.
func (s *gatewayServer) mayReach(call policy.ToolCall, pol *policy.Policy, url string) error {
	// THE URL THE CHAIN JUST DECIDED IS NOT ASKED AGAIN. Asking would present the same
	// approval a second time, and a tap is spent once: an approved fetch to a host that asks
	// would refuse itself on its own first dial.
	if prior, _ := call.ToolInput["url"].(string); prior == url {
		return nil
	}
	hop := call
	hop.ToolInput = map[string]any{}
	for key, value := range call.ToolInput {
		hop.ToolInput[key] = value
	}
	hop.ToolInput["url"] = url
	// A REDIRECT CARRIES NO TAP. The owner approved one url; wherever it points is decided
	// fresh, which admits an allowlisted host or one allowed for this task, and nothing else.
	hop.ApprovalID, hop.ApprovedTool, hop.ApprovedDigest, hop.ApprovedSHA256 = "", "", "", ""
	hop.ApprovalMAC, hop.ApprovalDecidedAt, hop.ApprovalScope = "", "", ""
	// THE HOP IS THE SERVER'S, so the issued-URL rule does not ask about it (policy.AuthorizeRedirect); every other rule does.
	d := pol.AuthorizeRedirect(hop)
	if d.Decision == policy.DecisionNeedApproval {
		// A hop that would be a card cannot be one mid-fetch: the model is told how to ask, by fetching that address itself.
		return fmt.Errorf("the page redirected to %s, which this fetch does not follow without asking (%s); fetch that address itself "+
			"to ask the owner", url, d.Reason)
	}
	if d.Decision != policy.DecisionAllow {
		return fmt.Errorf("this gateway will not fetch %s: %s", url, d.Reason)
	}
	return nil
}

// notRun answers an allowed call that this gateway did not perform. The answer is typed:
// the decision is still an allow and the status still 200, so it is not a refusal, but why
// it was not run is a closed enum the other side can branch on, and the outcome row carries
// a declared rule id rather than a prose `Failed` string nobody can count.
func (s *gatewayServer) notRun(w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, start time.Time, callerKey audit.Attribution, why v1.NotRun, rule, note string) {
	s.notRunWith(w, call, decision, 0, start, callerKey, why, rule, note)
}

// notRunWith is notRun carrying an exit code somebody else's run produced: the ledger's
// record of the first caller's outcome.
func (s *gatewayServer) notRunWith(w http.ResponseWriter, call policy.ToolCall,
	decision policy.Decision, exitCode int, start time.Time, callerKey audit.Attribution,
	why v1.NotRun, rule, note string) {
	if err := s.auditor.RecordOutcomeFor(callerKey, call, audit.Outcome{
		NotRun: true, Rule: rule, ExitCode: &exitCode, Failed: note,
	}, time.Since(start).Microseconds()); err != nil {
		log.Printf("openassist-gateway: the outcome of an allowed call was not recorded: %v", err)
	}
	writeJSON(w, http.StatusOK, v1.Response{
		Version: v1.Version, Decision: decision, Ran: false, NotRun: why,
		ExitCode: exitCode, Note: note, Effects: s.effectsFor(call),
		Posture: postureOf(call.TraceID),
	})
}

func (s *gatewayServer) effectsFor(call policy.ToolCall) []v1.Effect {
	return s.currentPolicy().EffectsOf(call)
}
