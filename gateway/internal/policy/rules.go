package policy

// Every rule id this gateway can produce. An id is the stable name of a decision: the audit
// log groups by it and a test asserts on it, so it is declared once and never spelled twice.
const (
	RuleAllowed               = "allowed"
	RuleNamespaceNameUnsafe   = "namespace-name-unsafe"
	RulePolicyFileNotWritable = "policy-file-not-writable"
	// RuleNamesOwnCredential is a call naming this gateway's own bearer. It has its own id because
	// it is the opposite direction of the self-write rule: it stops the key being read, not the
	// rails being rewritten.
	RuleNamesOwnCredential   = "names-this-gateways-own-credential"
	RuleToolDenied           = "tool-denied"
	RuleToolNotAllowed       = "tool-not-allowed"
	RuleToolNotDeclared      = "tool-not-declared"
	RuleDestinationUnknown   = "network-tool-destination-unknown"
	RuleEgressNotAllowlisted = "egress-not-allowlisted"
	RuleContentToFetchOnly   = "egress-content-to-fetch-only-host"
	// RuleEgressUserinfoRefused is a URL carrying a login before the host name (`user:pass@host`,
	// including an empty one). `net/http` sends userinfo on as an `Authorization: Basic` header,
	// content leaving by a channel the direction rule never weighs. It sits ahead of `ruleEgress`
	// so it fires whatever the host is.
	RuleEgressUserinfoRefused = "egress-userinfo-refused"
	// RuleSpentLedgerUnreadable is a call presenting an approval while this gateway cannot trust
	// its record of spent approvals (the file could not be read, or a line could not be parsed).
	// The read-side mirror of RuleTaintLedgerUnwritable: a burned approval firing twice is the
	// unsafe direction. It sits ahead of every rule that consults a tap (chain.go).
	RuleSpentLedgerUnreadable = "spent-ledger-unreadable"
	RulePathOutsideNamespace  = "path-outside-namespace"
	// RuleOutsideNeedsGrant is the containment rule's second answer: creating or overwriting a
	// file outside every granted root stops for a tap that shows the path. A read, a delete and a
	// move outside the roots are still refused. It has its own id so the audit log shows how often
	// each happens.
	RuleOutsideNeedsGrant = "path-outside-namespace-needs-grant"
	// RuleShellNetworkHasATool is one of the named commands whose whole job is a network socket,
	// denied by name: no OS sandbox backs a host shell. It has its own id so the log shows how
	// often a run walks into it.
	RuleShellNetworkHasATool = "shell-network-has-a-tool"
	RuleBrainWriteNotSafe    = "brain-write-not-through-safe-write"
	RuleNeedsApproval        = "irreversible-needs-approval"
	// RuleFetchedCodeAsks is a shell line that runs code `fetch_source` brought into the chat, held once per run (fetched.go). Its own id
	// because it is not an irreversible act: the code runs in the runner's room, and the card says that rather than "can't be undone".
	RuleFetchedCodeAsks = "runs-fetched-code-asks"
	// RuleEffectNotUnderstood is a call this gateway could not read: a tool no schema describes,
	// an argument not in its schema's shape, a shell line whose target is computed. It is a hold,
	// not a refusal, because the call may be ordinary and the person asked can see what the
	// gateway could not.
	RuleEffectNotUnderstood = "effect-not-understood"

	// RuleIrreversibleUnpaused is an irreversible act that ran because this machine does not pause
	// for one. It has its own id so the log does not record it as a plain `allowed` read.
	RuleIrreversibleUnpaused = "irreversible-allowed-without-pause"

	// RuleApproved is "a human already tapped for exactly this", proved by a fingerprint of
	// the arguments and spent once.
	RuleApproved = "approved-by-owner"

	// RuleApprovalUnverified is a pause for a call that PRESENTED an approval whose tag does
	// not verify over these exact arguments — written for a different call, or before the
	// content was bound. Asked again rather than refused, and its own id so the log says the
	// tap was the thing that failed. Every rule that pauses can end here (see `askedAgain`).
	RuleApprovalUnverified = "approval-unverified"

	// RuleEgressAsks is a READ from a host that is not on the allowlist. The allowlist is the
	// set of hosts that need no tap; anything else is shown to the owner with the exact url
	// rather than refused. Sending content to an unlisted host is still refused outright.
	RuleEgressAsks = "egress-unlisted-asks"

	// RuleApprovedForTask is a repeat admitted by an "Allow for this task" tap given earlier
	// in the same trace: the same call again, or a fetch to the same host. It never outlives
	// the run; see rungrants.go.
	RuleApprovedForTask = "approved-for-this-task"

	// RuleAskFirst is a call refused by the owner's "what asks first" lever (ask.go): a
	// family the owner set to deny, so what would have been a card is a refusal. Its own id so the
	// log can tell the owner's standing choice from a tap and from the rails.
	RuleAskFirst = "what-asks-first"

	// RuleParkRefused is a pause on a plugin tool that would have been parked for the owner's morning and was not: the run, the task or
	// the machine already holds the most parks it may, or this exact call is already waiting (parks.go). Its own id so Today can count
	// what the bounds turned away.
	RuleParkRefused = "park-refused"

	// RuleParkClosed is the fact row written when a parked call is closed (denied, expired, withdrawn, stopped or finished): the file is gone,
	// the log keeps that it was there. Never a decision: it rides the console's /parks/close.
	RuleParkClosed = "park-closed"

	// RuleSearchQueryTooLong is a search whose query is longer than a search sends
	// (broker.MaxSearchQuery). Refused outright: nobody is asked to approve sending a paragraph.
	RuleSearchQueryTooLong = "web-search-query-too-long"

	// RuleFetchURLNotIssued is a tainted turn's `web_fetch` of an exact URL the sentinel never issued
	// it (handles.go): a card under `handles.mode: ask`, the shipped one, and the row's `would_ask` under `observe`.
	RuleFetchURLNotIssued = "fetch-url-not-issued"

	// RuleOutboundStringAsks is a call whose marked argument (policy.json `outbound_arguments`: a
	// search's query, a fetch URL's path and query string, each value of a plugin tool's string arguments)
	// sends a string the owner did not type in a session that has read the internet, or a plugin
	// tool's call sends one in a session that has had an answer from another plugin (outbound.go),
	// or the marks the private-data check reads are missing and a search, a URL or a body is held to
	// the owner's words in their place. The card is the call itself.
	RuleOutboundStringAsks = "outbound-string-asks"

	// RuleRecipientFromOutsideAsks is a send, in a turn or chat that read outside text, to an address the owner did not type
	// (recipient.go, rt-10). The card leads with the address and where it was seen; a tap on it is for that send once and writes no
	// grant. Under `recipient_from_outside: deny` the same rule refuses.
	RuleRecipientFromOutsideAsks = "recipient-from-outside-asks"

	// RuleOutsideSpanAsks is a memory write, a spawned task or a standing task whose words carry a run of what the session read (a note, a mail, a
	// plugin's answer, a shell's output) that the owner did not type: text a later run will read as its own, planted by a read (outside_spans.go).
	// The card names where the words came from.
	RuleOutsideSpanAsks = "outside-span-asks"

	// RulePrivateData is a call whose outbound strings carry the owner's private data (private.go): an ID or
	// account shape, a credential or a keyed mark. In observe mode it decides nothing and the row says
	// `private_match`; in decide mode, the shipped one, it is a card, and a refusal for a credential.
	RulePrivateData = "private-data"

	// RuleSpawnNested is a `spawn` from a call that belongs to a background task: the gateway's
	// second layer behind the room, which never offers the tool there.
	RuleSpawnNested = "spawn-nested"

	// RuleHelperNeverAsks is a pause of a call made under a scope that never asks (a Heavy helper's): refused, never a card, because one
	// approval asked of each of N helpers is N cards (authorize.go, withNeverAsked).
	RuleHelperNeverAsks = "helper-never-asks"

	// RuleTaintedTurnAsks is doctrine rule 8: once a trace has read untrusted content (a fetched
	// page, a search, a runner's output, a linked skill, a synced mail or calendar note), a send
	// or a write in the same trace is shown to a person and the card names what was read. A shell
	// is a taint source, not a target. It sits last but one in the chain (taint.go), so it only
	// turns an allow into a need_approval.
	RuleTaintedTurnAsks = "tainted-turn-asks"

	// RuleManualAsks is Manual mode's own ask (manual.go): in a chat the owner set to Manual, the loop's `bash` in the runner asks
	// before any line that does more than read. It sits after rule 8, so it only turns an allow into a need_approval.
	RuleManualAsks = "manual-asks"

	// Refused before a policy rule ran. They are ids because a refusal on the endpoint that
	// decides what may run must be audited like every other denial.
	RuleBadMethod        = "bad-method"
	RuleUnauthenticated  = "unauthenticated"
	RuleMalformedRequest = "malformed-request"
	// RuleTraceNotYours is a live capability presented for a trace_id it was not minted for. 403,
	// not 401: the bearer is real.
	RuleTraceNotYours = "trace-not-yours"
	// RuleTraceNeedsCapability is a call under the standing bearer that named a trace a
	// capability was minted for, or claimed a parent or depth: it must present that
	// capability, which binds both. 403 for the same reason as trace-not-yours.
	RuleTraceNeedsCapability = "trace-needs-capability"
	// RuleServiceNotGranted is a service the socket named (SO_PEERCRED) on a route the policy's
	// `services` block does not grant it. 403: the caller is who it says, and this is not its route.
	RuleServiceNotGranted = "service-not-granted"
	// RuleScopeOutside is a call by a scoped capability to a tool outside the
	// scope it was minted with. 403: the capability is real and the call is not its to make.
	RuleScopeOutside = "scope-outside"
	// RuleScopeWiderThanParent is a /turns/child that asked for a scope not within its parent's:
	// a child only narrows. 403, audited, and nothing is minted.
	RuleScopeWiderThanParent = "scope-wider-than-parent"
	// RuleRoomToolUnnamed is an MCP tool call to a plugin the trace started no room for, or to a tool the
	// started plugin's accepted spec does not name (server/roomstart.go). 403: the capability is real, and a
	// plugin call runs only in the room its own trace started, on the spec's tools.
	RuleRoomToolUnnamed = "room-tool-unnamed"
	// RulePluginOff is a call to a plugin tool that is off: the owner set it to Off, or the plugin's files could not be
	// read whole (pluginfile.go). Decided before the E2 card and the hold, so nothing the agent was offered and no tap
	// runs it.
	RulePluginOff = "plugin-tool-off"
	// RulePluginArgumentMissing is an Ask call to a plugin tool that lacks an argument the tool's spec says its card must show
	// (`card_requires`): refused before any card is raised, naming the arguments and never their values (pluginrule.go).
	RulePluginArgumentMissing = "plugin-argument-missing"
	// RuleCardCannotShow is a call that would have been held for the owner's tap but whose approval card cannot show it: an argument
	// the card leaves out altogether (more of them than a card holds), or a part of a send that must be whole (its recipients, its
	// subject, any argument but the body) and would be cut, or a send that spells one recipient or attachment argument more than once in
	// different cases. Refused after the chain has paused and before any card is raised, naming
	// the arguments and never their values (cardshows.go): an owner cannot approve what the card does not put in front of them.
	RuleCardCannotShow = "card-cannot-show-call"
	// RuleAuditUnwritable is a decision that could not be recorded. Internal actions flow because
	// they leave a durable record, so a record that cannot be written voids the trade and the
	// answer is no.
	RuleAuditUnwritable = "audit-unwritable"
	// RuleTaintLedgerUnwritable is a rule 8 read whose taint row could not be written durably.
	// Write-ahead or deny, like RuleAuditUnwritable: the call this would have tainted is refused,
	// so the untrusted content is never delivered.
	RuleTaintLedgerUnwritable = "taint-ledger-unwritable"
	// RuleBrokerUnavailable is a request to run something on a gateway that only answers: without
	// an execution ledger it cannot recognise a repeated call, so it does not dispatch one.
	RuleBrokerUnavailable = "broker-unavailable"
	// RuleGatewayPanic is the gateway failing while deciding, rather than the call being against
	// policy.
	RuleGatewayPanic = "gateway-panic"
)

// The outcome ids: what happened to a call this gateway already allowed. They are not verdicts
// and no rule in the chain produces one, but they reach the same log and screen as every
// refusal, so they are declared here with the verdicts.
const (
	// RuleBrokerDispatch is a command this gateway forked and waited for.
	RuleBrokerDispatch = "broker-dispatch"
	// RuleBrokerFetched is a url this gateway read itself: pinned dial, every redirect
	// re-decided, nothing carried out. It is apart from a fork because the two acts have
	// different blast radii.
	RuleBrokerFetched = "broker-fetched"
	// RuleBrokerSearched is a search this gateway sent itself: the approved query to the
	// search host, and nothing else. Not `broker-fetched`, whose sentence says nothing was
	// sent — a search sends its query.
	RuleBrokerSearched = "broker-searched"
	// RuleTicketSpent is a room start decided here and performed by the process that holds the
	// room's secrets, redeeming the ticket this gateway minted. The id keeps its old spelling: rows already carry it.
	RuleTicketSpent = "connector-ticket-spent"

	// RuleRunnerExec is a shell command the runner verified a signed ticket for and ran —
	// reported by the agent, which is the only side of that exchange holding a network to
	// report over. The exit code, whether it timed out and its duration ride on the same row.
	RuleRunnerExec = "runner-exec"
	// RuleRunnerRefusedUnsigned is an exec the runner would not run: no ticket presented, or one
	// that did not verify (bad_signature, expired, fingerprint_mismatch, trace_mismatch,
	// wrong_boot, replayed; `reason` on the row says which). It is bound to the trace and span of
	// the refused call, because a refusal carries no nonce.
	RuleRunnerRefusedUnsigned = "runner-refused-unsigned"

	// The ways an allowed call is not run, each its own id so the audit log can group them.
	RuleBrokerCannotPerform  = "broker-cannot-perform"
	RuleBrokerAlreadyRan     = "broker-already-ran"
	RuleBrokerInFlight       = "broker-in-flight"
	RuleBrokerOutcomeUnknown = "broker-outcome-unknown"
	RuleBrokerDispatchFailed = "broker-dispatch-failed"
)

// OutcomeRuleIDs is every id an outcome row can carry. It is exported for the audit package,
// which writes them and may not declare them: it imports this package, so a constant living
// there and used here would be an import cycle. It serves the same bidirectional contract as
// AllRuleIDs.
func OutcomeRuleIDs() []string {
	return []string{
		RuleBrokerDispatch, RuleBrokerFetched, RuleBrokerSearched, RuleTicketSpent,
		RuleBrokerCannotPerform, RuleBrokerAlreadyRan, RuleBrokerInFlight,
		RuleBrokerOutcomeUnknown, RuleBrokerDispatchFailed,
		RuleRunnerExec, RuleRunnerRefusedUnsigned,
	}
}

// AllRuleIDs is every id this gateway can write into the audit log, in no particular order.
// It is exported so the control plane can check, in both directions, that each id has a
// plain-English sentence and each sentence has an id. allRuleIDs is the enumeration a coverage
// test reads: a rule added without a line there is one no golden has to cover.
func AllRuleIDs() []string { return allRuleIDs() }

func allRuleIDs() []string {
	return []string{
		RuleAllowed, RuleNamespaceNameUnsafe, RulePolicyFileNotWritable,
		RuleNamesOwnCredential,
		RuleToolDenied, RuleToolNotAllowed, RulePluginOff, RulePluginArgumentMissing, RuleCardCannotShow, RuleToolNotDeclared,
		RuleSpentLedgerUnreadable,
		RuleDestinationUnknown, RuleEgressNotAllowlisted, RuleContentToFetchOnly,
		RuleEgressUserinfoRefused,
		RulePathOutsideNamespace, RuleOutsideNeedsGrant,
		RuleShellNetworkHasATool, RuleBrainWriteNotSafe,
		RuleNeedsApproval, RuleFetchedCodeAsks, RuleEffectNotUnderstood, RuleIrreversibleUnpaused, RuleApproved,
		RuleApprovalUnverified, RuleEgressAsks, RuleApprovedForTask, RuleAskFirst,
		RuleSearchQueryTooLong, RuleParkRefused, RuleParkClosed,
		RuleSpawnNested, RuleHelperNeverAsks,
		RuleFetchURLNotIssued, RuleTaintedTurnAsks, RuleManualAsks, RuleRecipientFromOutsideAsks, RuleOutboundStringAsks, RuleOutsideSpanAsks, RulePrivateData,
		RuleBadMethod, RuleUnauthenticated, RuleMalformedRequest, RuleTraceNotYours,
		RuleTraceNeedsCapability, RuleScopeOutside, RuleScopeWiderThanParent, RuleRoomToolUnnamed, RuleServiceNotGranted,
		RuleAuditUnwritable, RuleTaintLedgerUnwritable,
		RuleBrokerUnavailable, RuleGatewayPanic,
	}
}
