package policy

import (
	"fmt"
	"net/url"
	"strings"
	"unicode/utf8"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/digest"
	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/egress"
)

// Authorize answers, for one tool call, allow / deny / need_approval, and which rule said so.
// It walks `chain` in order and returns the first decision: a rule that returns false means
// "not my question", never "allowed", and only the last rule allows. Everything derived is
// derived once, above the walk, so two rules cannot disagree about what a call touches; an
// effect nobody could resolve comes back Unknown and is answered by the hold. It spends the
// tap it accepts before returning, since `/authorize`'s opinion is the spend; `/execute` uses
// Decide and Spend itself.
func (p *Policy) Authorize(c ToolCall) Decision {
	d, _ := p.Spend(c, p.Decide(c))
	return d
}

// Verdict is a decision and the approval it still has to spend to stand, if any.
type Verdict struct {
	Decision Decision
	tap      *tap
}

// Spends reports whether this verdict is an allow that holds only once its tap is burned.
func (v Verdict) Spends() bool { return v.tap != nil }

// Decide walks the chain and answers, and spends nothing: no approval is burned and no run
// grant is written until Spend. The one thing it records is that the grants an allow rested on
// covered a call (noteGrantUsed): the allow it returns, never a card or a refusal.
func (p *Policy) Decide(c ToolCall) Verdict { return p.decide(c, true) }

// AuthorizeRedirect is Authorize for one hop of a fetch the chain already allowed: the URL is the one the page's server answered with, so the
// model chose none of it and it is no address the turn has to have been issued (handles.go, unissuedFetch). Every other rule decides it as a
// fetch of its own (a private address, an unlisted host under `read: ask`, a login, the private-data check). Only the server's redirect check
// calls it, and only with a hop it read off a response.
func (p *Policy) AuthorizeRedirect(c ToolCall) Decision {
	d, _ := p.Spend(c, p.decideOf(c, true, true))
	return d
}

// decide is Decide; `note` false is a question (Preview), which marks no grant used.
func (p *Policy) decide(c ToolCall, note bool) Verdict { return p.decideOf(c, note, false) }

// decideOf is decide; `hop` is a redirect's hop (AuthorizeRedirect).
func (p *Policy) decideOf(c ToolCall, note, hop bool) Verdict {
	brainRoot, roots := grantedRoots(p, c)
	r := &request{
		call:      c,
		policy:    p,
		hop:       hop,
		effects:   p.effectsOf(c),
		brainRoot: brainRoot,
		roots:     roots,
		brains:    brainsOnly(p, c),
	}
	if view, stored := p.plugins.view(c.Tool); stored {
		r.plugin = &view
	}

	for _, rule := range chain {
		if decision, decided := rule.eval(r); decided {
			decision = r.unreadableStaysUnreadable(decision)
			decision = chatOffer(r, decision)
			// What this decision was about, from the effects the rules were given rather than
			// re-extracted from the arguments, so a denial about a tool with an unusual schema still
			// records its path or destination.
			decision.Host, decision.Path = subject(r.effects)
			decision.Host = r.plugin.destinations(decision.Host)
			decision.WouldAsk, decision.PrivateMatch = r.wouldAsk, r.private
			decision.Strict, decision.StrictReason = p.strictShadow(r)
			if decision.Decision == DecisionAllow && r.outsideNote != nil && decision.WouldAsk == "" && decision.PrivateMatch == nil {
				decision.WouldAsk, decision.PrivateMatch = RuleOutsideSpanAsks, r.outsideNote
			}
			if decision.PrivateMatch == nil {
				// A plugin write's pause wears the read it carries (read_check.go), without becoming a private-data pause.
				decision.PrivateMatch = p.pluginWriteLabel(r, decision)
			}
			// What a search or a fetch sends, its private values masked, for the audit row History reads (leaving.go).
			decision.Leaving = p.leavingLine(c, decision)
			decision = withNobodyToAsk(p.withNeverAsked(askedAgain(decision, c), c), c)
			if decision.Decision == DecisionNeedApproval {
				decision = withTaintedAlso(r, decision)
				decision.CardLead = r.cardLead()
				// After the lead is known, because the card it would raise is drawn with it.
				decision = withCardThatShows(decision, c, p.Declared[c.Tool].Direction == effects.DirectionSend)
				// A task's pause on a plugin tool, whose card can show it, is parked for the morning (parks.go).
				decision = p.withParked(decision, c)
			}
			if decision.Decision == DecisionAllow {
				decision = r.performSpendsItsTap(decision)
			}
			if decision.Decision == DecisionAllow && note {
				for _, g := range r.used {
					noteGrantUsed(g.trace, g.what)
				}
			}
			if decision.Decision == DecisionAllow {
				decision.Contained = r.mustLandInWorkspace()
			}
			decision.Reason = shownReason(decision.Reason, decision.Host)
			v := Verdict{Decision: decision}
			// Any allow that accepted a tap spends it: the outbound rule accepts the tap for a
			// call a later rule allows without one. That allow is recorded as the approval it is,
			// so the log carries the approval id and the input the owner saw.
			if decision.Decision == DecisionAllow && r.tap != nil {
				v.tap = r.tap
				if decision.Rule == RuleAllowed {
					v.Decision.Rule = RuleApproved
					v.Decision.Reason = fmt.Sprintf("approval #%s authorises this exact %s call, once",
						r.tap.id, c.Tool)
				}
				// A tap whose spend writes chat grants is "Allow … in this chat", whichever rule took it: its reason and audit row say so, never "once".
				if len(r.tap.chat) > 0 {
					v.Decision.Scope, v.Decision.Reason = c.ApprovalScope, shownReason(r.tap.chatReason(), "")
				}
			}
			return v
		}
	}

	// Unreachable: the last rule always decides. Panic rather than a silent allow, which would
	// invent a permission.
	panic("gateway: the rule chain returned no decision; the terminal rule is missing")
}

// performSpendsItsTap is the single use of a parked call (docs/specs/park-resume.md, "One tap, one call"), held at the verdict and not by any rule: a call under a perform
// capability is allowed only when it presents a tap that acceptTap takes (this tool, this fingerprint, the tag over it, an open unspent park for
// this trace and span) and Decide hands that tap to Spend. Left to the chain it depended on which rule still paused: a tool at Allow parks on a
// rule that reads the session (rule 8), and by the morning the session is released and the taint has lapsed, so ruleAllowed answered and
// nothing was spent, to be run again by the card filed again, or by the agent for the capability's two minutes. A call that pays no tap is refused
// under the scope's own rule, as a call outside what the capability was minted for.
func (r *request) performSpendsItsTap(d Decision) Decision {
	if r.call.Kind != KindPerform || r.tap != nil {
		return d
	}
	if _, ok := r.acceptTap(); ok {
		return d
	}
	d.Decision = DecisionDeny
	d.Rule = RuleScopeOutside
	d.Parked = false
	d.Reason = fmt.Sprintf("this capability runs one parked call, once, on the tap the owner gave for it, and %s carries no tap that is open, "+
		"unspent and signed for these exact arguments: nothing is run on it", r.call.Tool)
	return d
}

// Spend burns the verdict's tap and answers the decision that stands: the verdict's own when
// the tap was spent here, or — when another presentation spent it first, or the burn could
// not be made durable — the call decided again as though it carried no tap. `spent` is false
// only in that second case.
func (p *Policy) Spend(c ToolCall, v Verdict) (d Decision, spent bool) {
	if v.tap == nil {
		return v.Decision, true
	}
	if err := spendTap(v.tap, c.TraceID); err != nil {
		return p.Decide(withoutTap(c)).Decision, false
	}
	return v.Decision, true
}

func withoutTap(c ToolCall) ToolCall {
	c.ApprovalID, c.ApprovedTool, c.ApprovedDigest, c.ApprovedSHA256 = "", "", "", ""
	c.ApprovalMAC, c.ApprovalDecidedAt, c.ApprovalScope = "", "", ""
	return c
}

// askedAgain names the tap as the reason a call that presented one is paused again. An
// unverified tap gets a pause, never a refusal: the approval may be genuine and older than
// content binding, and asking again costs one tap. It runs after the chain, like
// `withNobodyToAsk`, so every pausing rule is covered, and only where a key is held (without
// one nothing is verified).
func askedAgain(d Decision, c ToolCall) Decision {
	if d.Decision != DecisionNeedApproval || c.ApprovalID == "" || !decisionTagRequired() ||
		decisionTagMatches(c, liveFingerprint(c)) {
		return d
	}
	d.Rule = RuleApprovalUnverified
	d.Reason = fmt.Sprintf("approval #%s does not verify against these exact arguments — it "+
		"was signed for a different call, or before approvals covered the content of a call "+
		"— so this is asked again: %s", c.ApprovalID, d.Reason)
	return d
}

// withNobodyToAsk turns a pause into a refusal when the run says there is nobody to ask: a
// pause put to an empty room ends the run as `needs_approval` and discards every later step,
// while a refusal costs the same action and keeps them. It runs after the chain so every
// pausing rule is covered. It is safe to take from the request because it can only turn a
// pause into a refusal, never reach an allow or soften a deny, so a lying caller can only
// refuse itself (the argument `declared_tools` makes too). The rule id does not change; the
// reason gains why nobody saw the card.
//
// A TASK IS ALWAYS UNATTENDED, and that comes from the capability's principal, which the caller cannot state, and not from the body's
// flag: a task whose body said `unattended: false` is not one a person is watching. The one pause it lets through is a parkable one
// (a plugin tool's at depth 0, parks.go), which withParked files as a card or refuses with this sentence.
func withNobodyToAsk(d Decision, c ToolCall) Decision {
	task := isTaskCall(c)
	if (!c.Unattended && !task) || d.Decision != DecisionNeedApproval {
		return d
	}
	if task && parkable(c, d) {
		return d
	}
	return refusedForNobody(d)
}

// withNeverAsked turns a pause into a refusal when the capability's scope never asks (a Heavy helper's `heavy-read`). The scope is stamped
// from the capability, never taken from the body, so a helper cannot raise a card by leaving a flag out. The rule becomes its own id and the
// reason keeps the pause's rule, so the audit row says what would have been asked.
func (p *Policy) withNeverAsked(d Decision, c ToolCall) Decision {
	if d.Decision != DecisionNeedApproval || !p.scopeNeverAsks(c.Scope) {
		return d
	}
	d.Decision = DecisionDeny
	d.Parked = false
	d.Reason = fmt.Sprintf("this would ask [%s]: %s — not available in Heavy, whose helpers never ask. Say in your report what it would "+
		"need and why; the main chat tells the user, and never acts on a report's request.", d.Rule, d.Reason)
	d.Rule = RuleHelperNeverAsks
	return d
}

// refusedForNobody is a pause nobody can answer, refused with its own rule id and sentence.
func refusedForNobody(d Decision) Decision {
	d.Decision = DecisionDeny
	d.Parked = false
	d.Reason += " — and this run has nobody to ask, so it is refused rather than held. " +
		"The action does not happen; the run carries on without it and reports what it " +
		"could not do."
	return d
}

// EffectsOf is what a call would do, for a caller that wants to show it: the reading the rules
// were given, not a second derivation.
func (p *Policy) EffectsOf(c ToolCall) []v1.Effect { return p.effectsOf(c) }

// effectsOf is a method so a unit test drives the same derivation the engine does.
func (p *Policy) effectsOf(c ToolCall) []v1.Effect {
	return effects.Derive(effects.Call{
		Tool: c.Tool, Args: c.ToolInput,
		Declared: p.Declared, ToolHost: p.ToolHosts[c.Tool], Cwd: c.Cwd,
	})
}

// maxAuditPathLen caps the path the ledger records per decision. The query string is dropped
// outright, since a secret can be parked in one; the path says what was reached, so its leading
// shape is kept and the cut is marked "…", and a path-carried value the owner approved never
// lands in the permanent ledger in full. The ledger writes `Decision.Reason` verbatim beside
// the path, so every writer of a Reason that names a URL, path or query must wrap it in
// `capForLedger` itself; nothing applies it centrally.
const maxAuditPathLen = 128

// capForLedger is `s` cut to maxAuditPathLen bytes, marked "…" when cut.
func capForLedger(s string) string {
	if len(s) <= maxAuditPathLen {
		return s
	}
	cut := s[:maxAuditPathLen]
	// Back off to a rune boundary: a byte cut mid-rune would write invalid UTF-8 into the
	// permanent log.
	for len(cut) > 0 && !utf8.ValidString(cut) {
		cut = cut[:len(cut)-1]
	}
	return cut + "…"
}

// subject is the host and path this call is about, for the record: the first of each, since
// a row is a summary. A call with neither contributes neither.
func subject(fx []v1.Effect) (host, path string) {
	for _, e := range fx {
		if host == "" && e.URL != "" {
			host = egress.HostOf(e.URL)
			// A net call's path is inside its URL. The query string is dropped: the log is permanent and
			// shown on a screen, and a query is somewhere a secret can be parked.
			path = urlPath(e.URL)
		}
		if e.Path != "" {
			// A filesystem path wins, as `path` means on every other row.
			path = e.Path
		}
	}
	return host, capForLedger(path)
}

func urlPath(raw string) string {
	parsed, err := url.Parse(raw)
	if err != nil || parsed.Path == "" || parsed.Path == "/" {
		return ""
	}
	return parsed.Path
}

// shownReason is a decision's reason as a person reads it: every rule's reason quotes the call's own text (a host, a path,
// a string it would send), and the card spells that out as it spells the call. The decision's host, where the reason holds it, is spelled
// out as a host (every non-ASCII character and its punycode, digest.HostField), and the rest as any card text is (digest.Visible), so a
// whole-script lookalike host or a right-to-left override in a quoted string reads as what it is. Escapes are ASCII, so a reason a rule
// already spelled out is unchanged.
func shownReason(reason, host string) string {
	if host != "" && !isASCII(host) && strings.Contains(reason, host) {
		spelled, _ := digest.HostField(host)
		reason = strings.ReplaceAll(reason, host, spelled)
	}
	return digest.Visible(reason)
}
