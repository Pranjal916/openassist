package policy

import (
	"fmt"
	"strings"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/egress"
)

// WHAT PASSES (docs/specs/3-gateway.md, "What passes, asks and is refused"). A search, a `web_fetch` whose URL carries a query string or a path, and a GET of a host
// that is not on the allowlist are not questions: what could make one worth a card is the owner's private data, which the check ahead
// of this rule (private.go) has already answered. They are the sentinel's own `allowed`, ending the walk here, so a research turn that
// reads and searches raises no card and rule 8 never sees them. What still stops them, ahead of this and unchanged: a login in a URL, `send:
// deny`, a query over MaxSearchQuery, a host nobody can name, a private address, and (for a tool that is not `web_fetch`) the direction
// rule's refusal of a payload to a host that only serves. ONE EXCEPTION: in a tainted turn under `handles.mode: ask`, a `web_fetch` of a URL nobody issued
// is asked about whatever its host or shape (handles.go), so the two arms below that pass a fetch (`readUnlisted` and `webPasses`) answer it with the handle's
// card, after every refusal above them; a fetch of an issued URL, and any fetch in a turn that read nothing outside, passes as before.

// readUnlisted decides a `web_fetch` of a host the allowlist does not name, whether or not its URL carries a query or a path. A host
// only this machine or its network answers is refused here as the dial would refuse it (an address literal in a private range, a name
// whose last label no public resolver answers), so a refusal does not wait for a connection. Otherwise the owner's standing answer to
// `read` decides: `allow`, the default, passes; `ask` shows the exact url on a card, and `Allow for this task` admits that host for the
// run (rungrants.go); `deny` refuses without a card. A send to an unlisted host, or any other tool reaching one, is refused by the caller.
func readUnlisted(r *request, e v1.Effect, host string) (Decision, bool) {
	c := r.call
	if c.Tool != localFetchToolName || (e.Sends && !IsFetchQueryEffect(c.Tool, e)) {
		return Decision{}, false
	}
	if egress.PrivateHost(host) {
		reason := fmt.Sprintf("host %q is a name or an address only this machine or its network answers, and this gateway reaches "+
			"only the public internet", host)
		if ip, numeric := egress.NumericIPv4(host); numeric {
			// A NUMBER SPELLING IS AN ADDRESS: the row names the one it decodes to, never "a public host".
			reason = fmt.Sprintf("host %q is the address %s spelt as numbers, and this gateway reaches only public names", host, ip)
		}
		return Decision{Decision: DecisionDeny, Rule: RuleEgressNotAllowlisted, Reason: reason}, true
	}
	if r.policy.refuses(AskSend) {
		// The name of a host somebody else chose is itself something sent: a name server is asked for it before any page is.
		return refusedFirst(r, AskSend, fmt.Sprintf("host %q is not on the list of hosts this machine fetches from without asking, and its name is "+
			"chosen by whoever sent the link", host))
	}
	if r.policy.refuses(AskRead) {
		return refusedFirst(r, AskRead, fmt.Sprintf("host %q is not on the list of hosts this machine fetches from without asking", host))
	}
	if r.policy.Ask[AskRead] != PostureAsk {
		if awaitsAHandle(r) {
			return decideUnissuedFetch(r), true
		}
		return allowedWeb(fmt.Sprintf("fetching %s, a public host that is not on the allowlist", host)), true
	}
	if taintNarrowedGrant(r, c.TraceID, hostGrant(host), c.TraceID) { // never taintable here; one enforcement point
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApprovedForTask,
			Reason:   fmt.Sprintf("you allowed %q for this task earlier in this run", host),
		}, true
	}
	if t, ok := r.acceptTap(); ok {
		if c.ApprovalScope == ScopeRun {
			t.grants = append(t.grants, hostGrant(host))
		}
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApproved,
			Reason:   fmt.Sprintf("approval #%s authorises fetching %s, once", t.id, capForLedger(e.URL)),
		}, true
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleEgressAsks,
		Reason: fmt.Sprintf("host %q is not on the list of hosts this machine fetches from "+
			"without asking, so this fetch waits for you", host),
	}, true
}

// webPasses lets a search, and a `web_fetch` whose URL carries a query or a path, go to a host the allowlist names. A search longer than
// MaxSearchQuery is refused before anything else is asked.
func webPasses(r *request, e v1.Effect, host string) (Decision, bool) {
	c := r.call
	switch {
	case c.Tool == SearchToolName && e.Sends && e.SendField == "query":
		query, _ := c.ToolInput["query"].(string)
		if n := len([]rune(strings.TrimSpace(query))); n > MaxSearchQuery {
			return Decision{
				Decision: DecisionDeny,
				Rule:     RuleSearchQueryTooLong,
				Reason: fmt.Sprintf("this search query is %d characters and a search sends at "+
					"most %d; search again with only the words that matter", n, MaxSearchQuery),
			}, true
		}
		return allowedWeb("searching " + host), true
	case IsFetchQueryEffect(c.Tool, e):
		if awaitsAHandle(r) {
			return decideUnissuedFetch(r), true
		}
		return allowedWeb("fetching " + host + " with a query or a path"), true
	}
	return Decision{}, false
}

func allowedWeb(what string) Decision {
	return Decision{Decision: DecisionAllow, Rule: RuleAllowed, Reason: what + " needs no approval: the private-data check has read what it sends"}
}

// MaxSearchQuery is the longest query a search sends, in characters. The performer does not
// check it again: nothing reaches it that this rule did not admit.
const MaxSearchQuery = 256

// IsFetchQueryEffect reports whether a net effect's only cargo is a `web_fetch` URL's own
// query string, or its path carrying content: the sends `askAboutFetchQuery` asks about rather
// than refuses, and `fetchArmFor` (internal/server/execute.go) performs once approved. A tap
// (RuleApproved) fingerprints this exact URL; a run grant (RuleApprovedForTask) is
// host-scoped and covers the same cargo kind to that host for the rest of the run, with a
// different query or path.
func IsFetchQueryEffect(tool string, e v1.Effect) bool {
	return tool == localFetchToolName && e.Sends &&
		(e.SendField == effects.QueryStringSendField || e.SendField == effects.PathSendField)
}

// IsRegistrySearchEffect reports whether a net effect's only cargo is the registry search's own query, which `fetchArmFor` performs: no
// card asks about it, since `jobEgressDecision` has already held the whole query to the one shape the install job's row names and
// refused every other caller.
func IsRegistrySearchEffect(tool string, e v1.Effect) bool {
	return tool == RegistrySearchToolName && e.Sends && e.SendField == effects.QueryStringSendField
}
