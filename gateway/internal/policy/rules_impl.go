package policy

import (
	"fmt"
	"net/url"
	"strings"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/egress"
	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

// ruleNamespaceName checks the namespace's shape rather than that the file names it: a brain
// is a folder, so an unnamed namespace derives the same root a named one would, with the
// machine's allow list, egress allowlist and containment. The shape matters because the root
// is join(brains dir, ns) and join cleans, so `ns = "../../etc"` would derive a root outside
// the brains directory and containment would then contain the run to it. One lowercase path
// segment admits every brain and no traversal.
func ruleNamespaceName(r *request) (Decision, bool) {
	if safeNsName(r.call.Ns) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleNamespaceNameUnsafe,
		Reason: fmt.Sprintf("namespace %q is not a usable brain name: a brain is a folder, "+
			"so its name must be a single lowercase path segment (letters, digits, - and _). "+
			"A name that can traverse would decide which directory this run is contained to.",
			r.call.Ns),
	}, true
}

// ruleNamesOwnCredential refuses any call that names this gateway's own bearer. It is a deny
// rather than a hold: the token is how every other process on this machine proves it may ask
// what may run, so there is nothing for a person to weigh.
func ruleNamesOwnCredential(r *request) (Decision, bool) {
	named, found := namesOwnCredential(r.call, r.policy, r.effects)
	if !found {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleNamesOwnCredential,
		Reason: "this call names " + named + ", which is the bearer this gateway " +
			"authenticates with. Anything holding it can ask this gateway for anything " +
			"this gateway will answer, so no run reads it — whatever else the call does.",
	}, true
}

// rulePolicyNotWritable keeps the policy from rewriting itself. It runs before the allow
// list, which is what it protects: `./data` is both the one directory this program may write
// and the directory an agent run is handed, so one ordinary redirection could write a
// namespace block granting everything, and the next reload would merge it in.
func rulePolicyNotWritable(r *request) (Decision, bool) {
	target, yes := writesPolicy(r.call, r.policy, r.effects)
	if !yes {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RulePolicyFileNotWritable,
		Reason: fmt.Sprintf("%s is the file that decides what is allowed, and nothing running "+
			"under a namespace may write to it — including this run. Change it through the "+
			"brains and grants surfaces, which leave an audit row; a direct write would take "+
			"effect on the next reload with nothing recording that it happened.", target),
	}, true
}

func ruleToolDenied(r *request) (Decision, bool) {
	if !matchAny(r.policy.Deny, refuses, r.call, r.effects) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleToolDenied,
		Reason: fmt.Sprintf("tool %q is on the deny list in config/policy.json (rule %s). "+
			"That list is not per-brain and no approval widens it — only the owner edits the "+
			"file, on this machine, and a reload picks it up.", r.call.Tool, RuleToolDenied),
	}, true
}

// The machine's ceiling; an empty list allows nothing. A tool some job's row lists is that job's alone
// (jobegress.go, jobread.go): decided in full here, never by this list.
func ruleToolNotAllowed(r *request) (Decision, bool) {
	if d, ok := r.policy.jobToolDecision(r.call); ok {
		return d, true
	}
	// A tool of an installed plugin is admitted by the store, not by this list: the owner's install is the consent, and
	// the next rule (plugins.go) decides it by the position the owner gave that tool.
	if r.plugin != nil || matchAny(r.policy.Allow, admits, r.call, r.effects) {
		return Decision{}, false
	}
	return Decision{Decision: DecisionDeny, Rule: RuleToolNotAllowed,
		Reason: fmt.Sprintf("tool %q is not on the allow list in config/policy.json (rule %s). It is not a "+
			"permission this brain is missing — the list is global, and only the owner edits the file — so "+
			"there is no other brain to route through and no tap that adds it.", r.call.Tool, RuleToolNotAllowed),
	}, true
}

func rulePluginPosture(r *request) (Decision, bool) { return decidePluginPosture(r) } // pluginrule.go

// ruleToolNotDeclared intersects the run's own declared tools with the global allow list; it
// never unions them. It is asked after the allow list because that list is the ceiling and
// this can only lower it. See ToolCall.DeclaredTools: nil and empty differ.
func ruleToolNotDeclared(r *request) (Decision, bool) {
	declared := r.call.DeclaredTools
	if declared == nil || matchAny(declared, admits, r.call, r.effects) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleToolNotDeclared,
		Reason: fmt.Sprintf("this run declared the tools it would use and %q is not among "+
			"them. That is the caller narrowing itself on purpose, so the answer is to do the "+
			"task within the declared set rather than to look for another route.", r.call.Tool),
	}, true
}

// ruleSpawnNested stops a background task starting another: the depth ceiling is
// `max_subagent_depth`. The agent never offers `spawn` to a task and refuses one itself; this
// is the second layer. It trusts the caller's claimed depth because it can only refuse
// (`isSubagentCall` compares it against the ceiling, not a bare zero); a caller that hides its
// depth is answered as the conversation's own run is, and the room's refusal holds there. It
// runs after the allow list, so a machine that allows no `spawn` says so, and before the run's
// narrowing, which would hide this rule behind "not among the declared tools".
func ruleSpawnNested(r *request) (Decision, bool) {
	c := r.call
	if !isSpawnTool(c.Tool) || !r.policy.isSubagentCall(c) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleSpawnNested,
		Reason: fmt.Sprintf("a background task cannot start another: this call belongs to a "+
			"task at depth %d under run %q. Do the work in this task, or report what else is "+
			"needed so the conversation can start it.", c.Depth, c.ParentTraceID),
	}, true
}

func ruleSpentLedgerUnreadable(r *request) (Decision, bool) { return decideSpentLedgerUnreadable(r) } // approvals.go: fail closed on a spent-approval ledger this process cannot trust

// ruleEgressUserinfo refuses outright a URL carrying a login before the host name, whatever
// the host. `effects.payload` reads only a query string or body argument, so
// `https://<login>@<host>/` on an allowlisted fetch-only host reads as a plain GET, while
// Go's `net/http` sends the login on as `Authorization: Basic ...`: content leaving by a
// header nothing else weighs. It runs ahead of `ruleEgress` so a host that admits content,
// such as the model provider, cannot let it through. It scans declared effects and every
// scheme in an undeclared argument (`effects.Destinations`). Any userinfo counts, empty or
// scheme-relative (`//<login>@host/`), because `url.Parse` sets `.User` from the authority
// alone; an email address, a `mailto:` URI or an `@` in a path, query or fragment leaves it
// nil.
func ruleEgressUserinfo(r *request) (Decision, bool) {
	deny := func(raw string) (Decision, bool) {
		parsed, err := url.Parse(raw)
		if err != nil || parsed.User == nil {
			return Decision{}, false
		}
		return Decision{
			Decision: DecisionDeny,
			Rule:     RuleEgressUserinfoRefused,
			Reason: fmt.Sprintf("it tried to fetch an address with a login in front of the "+
				"host name %q. A client sends that on as an Authorization header — a way "+
				"for content to leave unseen — so it is refused outright, not asked, and "+
				"the login itself is never repeated here.", parsed.Hostname()),
		}, true
	}
	for _, e := range netEffects(r.effects) {
		if d, denied := deny(e.URL); denied {
			return d, true
		}
	}
	call := effects.Call{Tool: r.call.Tool, Args: r.call.ToolInput, Declared: r.policy.Declared}
	for _, target := range effects.Destinations(call) {
		if d, denied := deny(target); denied {
			return d, true
		}
	}
	return Decision{}, false
}

// ruleEgress decides what leaves this box from the effects the call declares, not from its
// argument names, in three answers: a destination nobody can name, one the allowlist does not
// admit, and one that may be reached but may not receive.
func ruleEgress(r *request) (Decision, bool) {
	for _, e := range netEffects(r.effects) {
		host := egress.HostOf(e.URL)
		if host == "" {
			why := e.Why
			if why == "" {
				why = "the destination it names cannot be read as a host"
			}
			return Decision{
				Decision: DecisionDeny,
				Rule:     RuleDestinationUnknown,
				Reason: fmt.Sprintf("%s reaches the network and this call's destination "+
					"cannot be named, so the egress allowlist cannot be applied to it at "+
					"all: %s", r.call.Tool, why),
			}, true
		}
		if d, refused := sendRefused(r, e, host); refused {
			return d, true
		}
		if r.plugin.onItsNetwork(host) {
			continue // the plugin's own pinned host on the owner's network: send: deny has just been asked, and the public allowlist is not its to answer
		}
		if !egress.HostAllowed(host, r.policy.EgressAllowlist) && !r.plugin.admits(host) {
			if d, decided := readUnlisted(r, e, host); decided {
				return d, true
			}
			return Decision{
				Decision: DecisionDeny,
				Rule:     RuleEgressNotAllowlisted,
				Reason: fmt.Sprintf("host %q is not in this machine's egress allowlist. The "+
					"allowlist is global — one list for every brain — so there is no "+
					"namespace this call would be permitted from.", host),
			}, true
		}
		if d, decided := webPasses(r, e, host); decided {
			return d, true
		}
		// THE DIRECTION, which a flat allowlist cannot express: a host we FETCH FROM is not a
		// host brain content may go to. `Sends` counts the URL's own query string too. A plugin tool's own
		// position steps aside for the hold (postureYields) and no further: Allow is the owner's yes to that tool, and
		// Ask is a card the owner will see, whatever the pause. Every other send is refused here, never allowed.
		if e.Sends && !egress.HostAllowed(host, r.policy.ModelProviderHosts) && !r.postureYields() {
			return Decision{
				Decision: DecisionDeny,
				Rule:     RuleContentToFetchOnly,
				Reason: fmt.Sprintf("host %q is allowlisted to FETCH FROM, not to send to, "+
					"and this call carries a payload in %s. Only a model provider may receive "+
					"content from this machine; every other allowlisted host is fetch-only, "+
					"whatever it is.", host, e.SendField),
			}, true
		}
	}
	return Decision{}, false
}

// ruleSmuggledDestination requires every `scheme://host` in the arguments to be a host this
// machine admits. ruleEgress reads declared effects, which is incomplete for a connector's
// tool: a manifest declares what its tools do and which arguments they take, not what a call
// puts in them, so a tool given its target in `endpoint` declares no net effect. The scan cannot
// be complete and need not be, because it can only refuse.
func ruleSmuggledDestination(r *request) (Decision, bool) {
	call := effects.Call{Tool: r.call.Tool, Args: r.call.ToolInput, Declared: r.policy.Declared}
	for _, target := range effects.Destinations(call) {
		host := egress.HostOf(target)
		if host == "" {
			continue
		}
		// A destination in the arguments is where those arguments go, so `send: deny`
		// refuses it here as it does a declared send — allowlisted host or not.
		if d, refused := sendRefused(r, v1.Effect{Sends: true, SendField: "its arguments"},
			host); refused {
			return d, true
		}
		if egress.HostAllowed(host, r.policy.EgressAllowlist) || r.plugin.admits(host) {
			continue
		}
		return Decision{
			Decision: DecisionDeny,
			Rule:     RuleEgressNotAllowlisted,
			Reason: fmt.Sprintf("this call carries %q in its arguments and host %q is not in "+
				"this machine's egress allowlist. A destination does not stop being one "+
				"because the tool that carries it did not declare it.", target, host),
		}, true
	}
	return Decision{}, false
}

// ruleBrainWrite refuses, rather than pauses, a write into the owner's brain that cannot
// honour the safe-write contract: one tap would execute a wholesale overwrite (truncate,
// `created:` restamped, unknown frontmatter dropped, no divergence check). The brain accepts
// writes only through the tools that read, verify the sha and record the change, and
// everything else is told where to go. A call with no readable path falls through to the
// attention rail; `write_note` carries no path and creates through the write primitive.
func ruleBrainWrite(r *request) (Decision, bool) {
	target, yes := isBrainWrite(r.call, r.policy, r.effects)
	if !yes || isSafeWriteTool(r.call.Tool) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleBrainWriteNotSafe,
		Reason: fmt.Sprintf("this would write over %s wholesale, and notes in the %s brain are "+
			"only changed through %q — not because you lack permission, but because a bare "+
			"overwrite loses the note's other frontmatter, restamps `created:`, cannot detect "+
			"that the note changed since you read it, and leaves nothing to reconstruct the "+
			"change from. If %q is not in your toolbox, this agent cannot edit notes yet: say "+
			"what you would change and stop, rather than looking for another way to write the "+
			"file. Reading the %s notes is unaffected.",
			target, r.call.Ns, safeWriteToolName, safeWriteToolName, r.call.Ns),
	}, true
}

// ruleContainment is the second, independent enforcement point for containment: the memory
// layer contains paths on writes, and this gateway does not rely on the caller having done
// that correctly. The roots are the run's granted set, re-derived from namespace names, never
// taken from the request. Every path the call declares is checked, not the first (a move
// carries a source and a destination), and each is resolved first because a link is not
// visible in a spelling.
func ruleContainment(r *request) (Decision, bool) {
	for _, e := range fsEffects(r.effects) {
		// Which brain, before which path: an effect may name the namespace its path is under
		// (`move_note`'s `to_ns`), and a name this run was not granted is refused whatever the path
		// is. Asked first because an ungranted name would otherwise derive a root the path is then
		// contained to.
		if !grantedNamespace(r.call, e.Namespace) {
			return Decision{
				Decision: DecisionDeny,
				Rule:     RulePathOutsideNamespace,
				Reason: fmt.Sprintf("this call puts %q in the %q brain, which is not %s. A "+
					"brain is granted to a run before it starts, and a run cannot name one "+
					"it was not given — the notes in it belong to a namespace this run was "+
					"not asked about.", e.Path, e.Namespace,
					describeGrant(r.call, r.brainRoot)),
			}, true
		}
		candidate := r.policy.resolveEffectPath(e, r.brainRoot, r.call.Cwd)
		if containedAfterResolve(candidate, r.brainRoot, r.roots) {
			continue
		}
		if hold, yes := outsideWriteHolds(r, e, candidate); yes {
			return hold, true
		}
		return Decision{
			Decision: DecisionDeny,
			Rule:     RulePathOutsideNamespace,
			Reason: fmt.Sprintf("path %q resolves outside %s", e.Path,
				describeGrant(r.call, r.brainRoot)),
		}, true
	}
	return Decision{}, false
}

// outsideWriteHolds is the one path outside every root that stops for a tap rather than a
// refusal: creating or overwriting a file. It is the gateway surface of the four conditions
// for acting outside the repository: the approval names the real path and shows the real
// action, is per-path and revocable, deletes nothing out there, and leaves an audit row. A
// read, a delete and a move outside the roots stay denied: there is no road back from a read,
// nothing out there is ever deleted, and a move is a delete wearing a destination. Five trees
// are never held (forbiddenWriteRoots): the machine's launch and execution paths, this
// gateway's policy files, its credentials, the brains tree and the data root. No tap can be an
// informed one there.
func outsideWriteHolds(r *request, e v1.Effect, resolved string) (Decision, bool) {
	if e.Kind != v1.KindFsWrite || (e.Mode != v1.ModeCreate && e.Mode != v1.ModeOverwrite) {
		return Decision{}, false
	}
	if !r.policy.PauseIrreversible {
		// Nobody to ask, so nothing to hold for. The refusal below is the answer.
		return Decision{}, false
	}
	shown := resolved
	if shown == "" {
		shown = e.Path
	}
	// Case-folded (TouchesRoots, not WithinRoots), because true here means stop: a path that
	// reaches one of these trees in a different spelling must be refused, not held. Asked before
	// the tap is consulted, so an approval can never widen it: a tap buys the one write it was
	// shown, not the brains tree, the data root, the launch paths, this gateway's policy files or
	// its bearer.
	if paths.TouchesRoots(shown, "", r.policy.forbiddenWriteRoots()) {
		return Decision{}, false
	}
	// The tap already given for this exact write. Asked here as well as in `ruleHold` because
	// this rule runs earlier in the chain and first match wins: otherwise a call carrying a good
	// approval would be raised as a fresh pause and never reach the rule that spends it.
	// `acceptTap` binds the tap to the arguments and `Spend` burns it once, so this is the same
	// permission the other arm grants.
	if alreadyGrantedForRun(r) {
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApprovedForTask,
			Reason:   fmt.Sprintf("you allowed writing %s for this task earlier in this run", shown),
			Mutating: true,
		}, true
	}
	if t, ok := r.acceptTap(); ok {
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApproved,
			Reason: fmt.Sprintf("approval #%s authorises writing %s, which is outside %s, "+
				"once", t.id, shown, describeGrant(r.call, r.brainRoot)),
			Mutating: true,
		}, true
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleOutsideNeedsGrant,
		Reason: fmt.Sprintf("this writes %s, which is outside %s. Nothing out there is "+
			"deleted and nothing is moved — this is a file being created or replaced at "+
			"that exact path, and the tap is for that path and this run only.",
			shown, describeGrant(r.call, r.brainRoot)),
	}, true
}

// ruleShellNetwork redirects, rather than pauses, the commands named in
// `network_bash_patterns` (curl, wget, nc, telnet, ftp, ssh): `shell.NamedBy` matches those
// names, not what a command line does. Inline interpreter source and Bash's `/dev/tcp` are
// held instead (`shell.IsIrreversible`, `outsideWriteHolds`), while `openssl s_client`,
// `socat` and DNS lookups pass every rule here; in the container lane the cell has no route
// out (the journey's `assert_the_room_has_no_route_out`), but that containment is the room's,
// not this rule's.
//
// Denying beats pausing: `web_fetch` already answers "read this page", so asking a person to
// approve `curl` spends their attention on a question already answered. `scp` and `rsync` are
// deliberately absent, since their local-to-local forms send nothing outbound.
func ruleShellNetwork(r *request) (Decision, bool) {
	cmd, ok := commandLine(r.effects)
	if !ok || !shell.NamedBy(cmd, r.policy.NetworkBashPatterns) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleShellNetworkHasATool,
		Reason: fmt.Sprintf("that command names one of six tools rule %s denies by name — "+
			"curl, wget, nc, telnet, ftp, ssh, listed in network_bash_patterns in "+
			"config/policy.json, which only the owner edits — not every command that can "+
			"reach the network: on a bare host there is no OS sandbox to catch one that "+
			"isn't named. There IS a route for READING a page — call %q instead (named %q "+
			"on the cloud lane). This gateway performs that one itself: GET or HEAD only, "+
			"the host checked against the egress allowlist, the address pinned to the one "+
			"that was checked, every redirect re-decided, and the body capped.",
			RuleShellNetworkHasATool, localFetchToolName, cloudFetchToolName),
	}, true
}

// pluginOneTapPauses are the pauses the console lets a copied cookie allow in one tap on a plugin tool's card
// (`core.security.presence.PLUGIN_ONE_TAP_RULES`, held in lockstep by tests/api/test_presence_facts.py).
var pluginOneTapPauses = map[string]bool{
	RuleNeedsApproval: true, RuleEgressAsks: true, RuleFetchURLNotIssued: true, RuleOutboundStringAsks: true,
	RuleTaintedTurnAsks: true, RuleEgressNotAllowlisted: true, RuleContentToFetchOnly: true,
}

// unreadableStaysUnreadable files a pause on a plugin call this gateway cannot read as `effect-not-understood`, whichever rule
// raised it. A one-tap pause ahead of the hold (the outbound-string card once another plugin has answered, say) would otherwise
// be one tap, and its tap would then pay for the hold behind it: the model chooses both the extra argument and the session.
// The reason keeps the pause's own words, so the card still says what it would send.
func (r *request) unreadableStaysUnreadable(d Decision) Decision {
	if r.plugin == nil || d.Decision != DecisionNeedApproval || !pluginOneTapPauses[d.Rule] {
		return d
	}
	e, cannotTell := unresolved(r.effects)
	if !cannotTell {
		return d
	}
	d.Rule = RuleEffectNotUnderstood
	d.Reason = fmt.Sprintf("%s; and this gateway cannot say what %q would do: %s", d.Reason, r.call.Tool, e.Why)
	return d
}

// ruleHold asks a human about the two things that reach this point needing a tap, as one
// approval site: an irreversible action, and an effect this gateway could not read. The
// latter is a hold rather than a refusal because the call may be ordinary and the person
// asked can see what the gateway could not. Unknown is asked after every rule that could
// refuse outright, so a destination off the allowlist gets its own refusal.
func ruleHold(r *request) (Decision, bool) {
	c, p := r.call, r.policy
	// A SHELL CALL WITH NO LINE TO READ (`bash({"arguments": ...})`) is refused back to the model, never a card: nobody can approve what
	// cannot be shown, and the model can send it again with its `command`. A plugin's unreadable call keeps its card (Deny only on the console).
	if shell.IsTool(c.Tool) && r.plugin == nil {
		if _, ok := commandLine(r.effects); !ok {
			if e, unknown := unresolved(r.effects); unknown {
				return Decision{Decision: DecisionDeny, Rule: RuleEffectNotUnderstood,
					Reason: fmt.Sprintf("this %s call cannot be read (%s), so it is refused rather than shown to anyone: send it again with the line in `command`", c.Tool, e.Why)}, true
			}
		}
	}
	// A line that runs code `fetch_source` brought into this run asks once per run (fetched.go), ahead of the rest of the hold.
	if d, decided := fetchedCodeHold(r); decided {
		return d, true
	}

	// Both questions are asked, not the first that answers: a call that is irreversible and
	// unreadable must still set `holdDenies`, or with the pause dial off the chain would fall
	// through to the terminal allow.
	holdRule, holdReason, holdDenies := "", "", false
	e, cannotTell := unresolved(r.effects)
	if cannotTell {
		holdRule = RuleEffectNotUnderstood
		holdReason = fmt.Sprintf("this gateway cannot say what %q would do, so it is being "+
			"shown to you rather than decided: %s", c.Tool, e.Why)
		// The pause dial being off does not make this allowed: it says this machine does not stop
		// irreversible actions for a human, not that an action nobody can read is fine, and with no
		// one to ask the answer is no.
		holdDenies = true
	}
	irreversible := isIrreversible(c, p, r.effects)
	// The owner's Ask outranks the global pause: a plugin tool set to Ask is a card with the pause off too.
	asked := r.plugin != nil && r.plugin.posture == postureAsk
	if r.plugin != nil {
		// A plugin tool is held by the position its owner gave it, never by irreversible_tools: Ask is a card whatever the
		// tool does, and Allow sets this half of the hold aside for that tool alone. What the gateway cannot read of a
		// call (above) stays a hold under either.
		irreversible = asked
	}
	// A PLUGIN CALL NOBODY CAN READ STAYS `effect-not-understood` AT ASK: the console files the Ask hold as one tap
	// (`core.security.presence.PLUGIN_ONE_TAP_RULES`), and one argument the schema does not list makes the effect unreadable,
	// so overwriting the rule here would let the model turn a password card into a one-tap one. Ask is never weaker than Allow.
	if irreversible && !(cannotTell && r.plugin != nil) {
		// Reported under the irreversible id, because that is the sentence a person can act
		// on. Whether it DENIES with nobody to ask was settled above and is not reset here.
		holdRule = RuleNeedsApproval
		holdReason = fmt.Sprintf("tool %q is irreversible, and this machine pauses "+
			"irreversible actions for a person", c.Tool)
		if r.plugin != nil {
			holdReason = fmt.Sprintf("tool %q is set to Ask, so it waits for you each time", c.Tool)
		} else if line, ok := commandLine(r.effects); ok && !shell.Destroys(line, p.IrreversibleBash) {
			// WORDS ONLY (Preview.Unread): a line held for code this gateway cannot read is not said to be one that cannot be undone.
			holdReason = fmt.Sprintf("tool %q runs code this machine cannot read, and this machine pauses "+
				"that for a person", c.Tool)
		}
	}
	if holdRule == "" {
		return Decision{}, false
	}
	// THE OWNER'S STANDING NO, asked before the pause and before the unpaused pass: a family
	// the owner set to deny is refused whether or not this machine would have stopped to ask. A plugin
	// tool's levers were asked by its own rule (pluginrule.go), by what the tool does and not by
	// the card it would be.
	if irreversible && r.plugin == nil {
		if d, refused := refusedFirst(r, holdFamily(c, r.effects), fmt.Sprintf(
			"tool %q is irreversible", c.Tool)); refused {
			return d, true
		}
	}

	if p.PauseIrreversible || asked {
		// THE CHAT'S MODE, or an "Allow for this chat" grant, for the loop's `bash` in the runner only (modes.go): a waived hold is not
		// this rule's answer, so the rules behind it (rule 8 on a write) still ask what they ask.
		kase, operands := holdCase(r, holdRule, irreversible, cannotTell)
		if modeWaives(r, kase, operands) {
			return Decision{}, false
		}
		r.chatCase = kase
		// "Allow for this task", given earlier in this same trace for this same call.
		if alreadyGrantedForRun(r) {
			return Decision{
				Decision: DecisionAllow,
				Rule:     RuleApprovedForTask,
				Reason: fmt.Sprintf("you allowed this exact %s call for this task earlier "+
					"in this run", c.Tool),
				Mutating: true,
			}, true
		}
		// The tap already happened, for THIS action. Checked before the pause so a resumed run
		// completes the call the owner approved instead of asking twice — but only when the
		// call about to run is the call that was shown. `Spend` makes it one execution, not a
		// standing permission.
		if t, ok := r.acceptTap(); ok {
			return Decision{
				Decision: DecisionAllow,
				Rule:     RuleApproved,
				Reason: fmt.Sprintf("approval #%s authorises this exact %s call, once",
					t.id, c.Tool),
				Mutating: true,
			}, true
		}
		return Decision{Decision: DecisionNeedApproval, Rule: holdRule, Reason: holdReason}, true
	}
	if holdDenies {
		return Decision{Decision: DecisionDeny, Rule: holdRule, Reason: holdReason +
			" — and this machine does not pause for approval, so there is nobody to ask"}, true
	}
	// It flows, and says so: returning "not my question" here would drop the call into the
	// terminal allow and lose from the record the posture where the pause would have been.
	// Mutating is set here rather than left to `isMutating`, which reads only the audited shell
	// list and would tag an irreversible act like a read.
	return Decision{
		Decision: DecisionAllow,
		Rule:     RuleIrreversibleUnpaused,
		Reason: holdReason + " — and this machine does not pause for approval, so it ran " +
			"without one",
		Mutating: true,
	}, true
}

func ruleTaintedTurnAsks(r *request) (Decision, bool)      { return decideTaintedTurnAsks(r) }      // doctrine rule 8; see decideTaintedTurnAsks in taint.go
func ruleManualAsks(r *request) (Decision, bool)           { return decideManualAsks(r) }           // Manual's own ask; see manual.go
func ruleOutboundStrings(r *request) (Decision, bool)      { return decideOutboundStrings(r) }      // outbound.go
func ruleRecipientFromOutside(r *request) (Decision, bool) { return decideRecipientFromOutside(r) } // recipient.go
func ruleFetchURLNotIssued(r *request) (Decision, bool)    { return decideFetchURLNotIssued(r) }    // handles.go
func rulePrivateData(r *request) (Decision, bool)          { return decidePrivateData(r) }          // private.go
func ruleOutsideSpans(r *request) (Decision, bool)         { return decideOutsideSpans(r) }         // outside_spans.go

// The only rule that allows: every rule above returns false to pass, so first-match-wins is safe.
func ruleAllowed(r *request) (Decision, bool) {
	reason := "no policy rule blocked this call"
	if len(r.waived) > 0 {
		reason += ": " + strings.Join(r.waived, "; ")
	}
	return Decision{
		Decision: DecisionAllow,
		Rule:     RuleAllowed,
		Reason:   reason,
		Mutating: isMutating(r.call, r.policy, r.effects) || len(r.waived) > 0,
	}, true
}
