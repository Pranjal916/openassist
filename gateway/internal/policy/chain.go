package policy

import (
	v1 "openassist/gateway/api/v1"
)

// The rules, as an ordered list of values rather than an if/else chain. The order is the
// security model: two rules matching one call answer by which is asked first. As a slice it
// is printable (`gateway -print-rules`). A rule returns (decision, true) when it decides;
// false means "not my question", never "allowed", and only the last rule allows.

// request is one call plus everything derived from it once, so no rule re-derives and two
// rules cannot disagree about what a single call touches.
type request struct {
	call   ToolCall
	policy *Policy

	// hop is a redirect's hop of a fetch already allowed (AuthorizeRedirect): its URL is the server's, which no issue rule asks about.
	hop bool

	// plugin is what the plugin store says about this call's tool, nil for a tool that is no stored plugin's.
	plugin *pluginView

	// effects is what the call will do. Nil is impossible: the derivation always returns at
	// least one effect, and an unresolvable one is Unknown rather than absent.
	effects []v1.Effect

	// brainRoot is the run's own namespace root, which a relative note path resolves
	// against. roots is every root the granted set permits, including scratch. brains is the
	// note directories alone — a write into scratch is emphatically not a brain write.
	brainRoot string
	roots     []string
	brains    []string

	// tap is the approval a rule accepted for this call, unspent. Set by `acceptTap`, read by
	// Decide, burned by Spend — never by a rule.
	tap *tap

	// wouldAsk is the rule id an observing rule would have asked with; Decide copies it onto the row.
	wouldAsk string

	// private is what the private-data check found; Decide copies it onto the row.
	private *v1.PrivateMatch

	// outsideNote is what outside_spans.go found and let run (a page's words in observe; the words of a memory write under label). Decide puts it on the row of a call that is
	// allowed and no other: a card or a refusal a later rule makes is that rule's own and never wears a match it did not make.
	outsideNote *v1.PrivateMatch

	// gapCard is set when the private-data pause is the one for a session that can no longer vouch for what it read (read_check.go): a tap on it is
	// for the exact call, once, and writes no grant.
	gapCard bool

	// mark is the grant on a private mark that a run-scoped tap on this call's private-data card writes (private.go); acceptTap
	// hands it to the tap, which writes it only when it is spent.
	mark *markAllow

	// waived is why a mode-controlled ask was let through (modes.go): the chat's mode, or an "Allow for this chat" grant. The terminal
	// allow says it and tags the call as a change.
	waived []string
	// waivedCases are the cases those waivers let through, each once: Manual reads which kinds of a line a grant already answered.
	waivedCases []string
	// contained are the places a waived ask judged inside the runner's workspace on this gateway's disk (modeWaives): the allow's
	// Decision.Contained, which the exec ticket signs for the runner to check on its own.
	contained []string
	// chatCase is the mode-controlled case of the ask a rule is about to answer, for the "Allow for this chat" a tap on it writes
	// (classgrants.go). Set only by the rule that asks, right before it consults a tap.
	chatCase string

	// used is the run grants a rule honoured (taintNarrowedGrant). Decide marks them used only for
	// an allow it returns, so a rule evaluated on a copy of the request (refusedAhead) or one whose
	// answer was a card leaves every grant's "last used" alone.
	used []usedGrant
	// grantWords are the words a used read or mark grant answers for in this call (readCoveredWords, markCovered): a search's other words still
	// ask (privateSearchWord).
	grantWords map[string]bool
}

// coverWords notes the words of `text` as answered for by a grant this call used.
func (r *request) coverWords(text string) {
	if r.grantWords == nil {
		r.grantWords = map[string]bool{}
	}
	for _, w := range searchWords(text) {
		r.grantWords[w] = true
	}
}

// usedGrant names a run grant by its run key and what it admits (rungrants.go).
type usedGrant struct{ trace, what string }

type rule struct {
	// id is the audit name. It is what the log groups by and what a refusal is counted by.
	id string
	// eval returns a decision and true when this rule decides, or false to pass.
	eval func(r *request) (Decision, bool)
	// produces are the other ids this rule can answer with: a second answer to the same question.
	// They sit beside the rule so that adding an answer means editing the line above.
	produces []string
}

// chain is the evaluation order. Read it top to bottom; that is exactly what Authorize does.
// Why several sit where they do:
//
//   - The credential and self-write rails precede the allow list, which is what they protect:
//     one stops the key to the rails being read, the other the rails being rewritten (`./data`
//     is both the one directory the program may write and the one an agent run is handed).
//   - Egress is decided before containment: what leaves the box is the larger question.
//   - The spent-approval ledger is checked ahead of every rule that consults a tap, so one
//     early refusal replaces a check in each.
//   - Userinfo is refused ahead of `ruleEgress` because a login travels as an `Authorization`
//     header whatever the host, including hosts that may receive content.
//   - The outbound-string card is asked ahead of `ruleEgress`, which
//     would allow on a grant or a tap what the owner never typed, yet it yields to their refusals:
//     a tap on a card is for a call that can go, never for one refused after the tap. It is also
//     ahead of `ruleHold`, so a draft built from another plugin's answer asks here with the text it
//     would send, and the one tap on that card pays for the hold behind it.
//   - The safe-write rail precedes containment: for a path that is the brain in a different
//     spelling, "notes are only changed through edit_note" is true where "outside your
//     namespace" is not.
//   - Shell-network precedes the pause: no OS sandbox on a bare host would fail an approved
//     socket command, so it is refused by name instead of spending the owner's attention.
//   - A task's spawn is refused by depth after the ceiling, and a spawn that wants the web
//     asks just above the hold (subagents.go). The hold is fourth from last, followed by
//     fetch-url-not-issued, rule 8 and the terminal allow, so a destination off the allowlist
//     gets its own refusal and what remains is a call no rule could decide.
var chain = []rule{
	{id: RuleNamespaceNameUnsafe, eval: ruleNamespaceName},
	{id: RulePolicyFileNotWritable, eval: rulePolicyNotWritable},
	{id: RuleNamesOwnCredential, eval: ruleNamesOwnCredential},
	{id: RuleToolDenied, eval: ruleToolDenied},
	{id: RuleToolNotAllowed, eval: ruleToolNotAllowed},
	// A plugin tool's own position (plugins.go): Off and the owner's class levers refuse here, before the E2 card and the
	// hold, and Allow and Ask are noted on the request for the direction rule and the hold behind it.
	{id: RulePluginOff, eval: rulePluginPosture, produces: []string{RuleAskFirst, RulePluginArgumentMissing}},
	{id: RuleSpawnNested, eval: ruleSpawnNested},
	{id: RuleToolNotDeclared, eval: ruleToolNotDeclared},
	{id: RuleSpentLedgerUnreadable, eval: ruleSpentLedgerUnreadable},
	{id: RuleEgressUserinfoRefused, eval: ruleEgressUserinfo},
	// The private-data check, observe only: it notes a match on the request and never decides (private.go).
	{id: RulePrivateData, eval: rulePrivateData},
	// Text a later run will read as its own (a memory write, a spawn's brief, a standing task), carrying words the session read and the owner
	// did not type, asks and names where they came from (outside_spans.go). It stands ahead of the outbound-string rule, which has to sit
	// right ahead of the two rules it yields to.
	{id: RuleOutsideSpanAsks, eval: ruleOutsideSpans},
	// Ahead of `ruleEgress`, whose run grants and taps admit a host or an exact call and would
	// otherwise carry a page's string out: a grant never covers a string the owner did not type.
	// A plugin tool's strings are asked about here too, once another plugin has answered in the
	// session (outbound.go): the plugin tools carry no mark, so the rule reads them off the call.
	// It stands aside for what the next two rules refuse (refusedAhead): a call they refuse stays
	// a plain refusal, and only a call that would otherwise go or be asked about draws this card.
	// A send to an address the owner did not type, once the turn or chat read outside text, asks by name (recipient.go, rt-10). Ahead of
	// every rule whose grant allows a call outright, so no "for this task" grant carries a reply to an outsider, and it yields to their
	// refusals as the outbound rule does.
	{id: RuleRecipientFromOutsideAsks, eval: ruleRecipientFromOutside},
	{id: RuleOutboundStringAsks, eval: ruleOutboundStrings},
	{id: RuleDestinationUnknown, eval: ruleEgress,
		produces: []string{RuleEgressNotAllowlisted, RuleContentToFetchOnly, RuleEgressAsks,
			RuleApproved, RuleApprovedForTask, RuleAskFirst, RuleSearchQueryTooLong, RuleFetchURLNotIssued, RuleAllowed}},
	{id: RuleEgressNotAllowlisted, eval: ruleSmuggledDestination},
	{id: RuleBrainWriteNotSafe, eval: ruleBrainWrite},
	{id: RulePathOutsideNamespace, eval: ruleContainment,
		produces: []string{RuleOutsideNeedsGrant, RuleApproved, RuleApprovedForTask, RuleApprovalUnverified}},
	{id: RuleShellNetworkHasATool, eval: ruleShellNetwork},
	{id: RuleNeedsApproval, eval: ruleHold,
		produces: []string{RuleApproved, RuleApprovedForTask, RuleEffectNotUnderstood,
			RuleIrreversibleUnpaused, RuleAskFirst, RuleApprovalUnverified, RuleFetchedCodeAsks}},
	// JUST BEFORE DOCTRINE RULE 8, so it sees only a fetch every other rule let through.
	{id: RuleFetchURLNotIssued, eval: ruleFetchURLNotIssued},
	// Doctrine rule 8, last but one: every rule above has answered for a call ruleHold considers
	// its own, so this sees only a call nothing else objected to and turns that allow into a pause
	// when the trace read something untrusted first (taint.go).
	{id: RuleTaintedTurnAsks, eval: ruleTaintedTurnAsks,
		produces: []string{RuleApproved, RuleApprovedForTask, RuleApprovalUnverified}},
	// Manual's own ask, after rule 8 for the same reason: it sees only a call every rule above let through (manual.go).
	{id: RuleManualAsks, eval: ruleManualAsks, produces: []string{RuleApproved}},
	{id: RuleAllowed, eval: ruleAllowed},
}

// EvaluationOrder is the rule ids in the order they are asked, including the ids a single
// rule can produce beyond its own name. Derived from the chain rather than restated beside
// it: a list somebody has to remember to update is a list that goes stale.
func EvaluationOrder() []string {
	var out []string
	seen := map[string]bool{}
	add := func(id string) {
		if !seen[id] {
			seen[id] = true
			out = append(out, id)
		}
	}
	for _, r := range chain {
		add(r.id)
		for _, id := range r.produces {
			add(id)
		}
	}
	for _, id := range afterChainRules() {
		add(id)
	}
	return out
}

// afterChainRules are decided on a verdict the chain has already reached, not by an entry in it: a pause is turned into a refusal
// because the capability's scope never asks (authorize.go), because of the card it would have raised (cardshows.go), or because the bounds
// on parked calls are spent (parks.go). They run after the last rule, in this order.
func afterChainRules() []string {
	return []string{RuleHelperNeverAsks, RuleCardCannotShow, RuleParkRefused}
}

// transportRules are refused before any rule in the chain runs: a bad method, a missing
// bearer, a body that is not a tool call, a record that could not be written, a request to
// run something on a gateway that only answers. They are ids because they are audited like
// every other denial, and they are apart from the chain because no policy decided them.
func transportRules() []string {
	return []string{RuleBadMethod, RuleUnauthenticated, RuleMalformedRequest,
		RuleTraceNotYours, RuleTraceNeedsCapability, RuleScopeOutside, RuleScopeWiderThanParent, RuleRoomToolUnnamed,
		RuleServiceNotGranted, RuleAuditUnwritable, RuleParkClosed,
		RuleTaintLedgerUnwritable, RuleBrokerUnavailable, RuleGatewayPanic}
}
