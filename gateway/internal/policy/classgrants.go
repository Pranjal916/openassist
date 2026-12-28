package policy

import (
	"strings"

	"openassist/gateway/internal/shell"
)

// "ALLOW FOR THIS CHAT": a tap on a mode-controlled card that covers the rest of the chat, not one trace (docs/decisions.md, decision 13). The
// grant is keyed `session:<id>` as a mark grant is, lasts SessionGrantTTL and goes with Start clean (`/grants/release session:<id>`), so a
// new message in the same chat (a new trace) is still covered and a clean chat is not.
//
// Two shapes, each written only by spendTap after a tap whose signed scope says which (decisionTag signs `chat` and `chat-prefix`):
//
//	class   `class:<case>`  scope `chat`: the whole mode-controlled case (workspace edits, fetched code, unread commands, ...)
//	prefix  `prefix:<case>:<words>` scope `chat-prefix`: each command's prefix as the shell parser reads it (shell.Prefixes), for the case
//	        the card was tapped on; a later line is covered only when its own case is that one and every command of it starts with a prefix
//	        granted for it. A `python` tapped on a workspace write never runs fetched code. Never written for a destroy.
//
// WHAT A GRANT IS ON comes from this gateway's own reading of the tapped call (the case its chain reached, the prefixes its parser read),
// never from the card's row, which the room can write. A chat grant answers `allowed`, never `approved-for-this-task`: that id lifts the
// runner's PATH lock for one exact call (approved_for_task_shell_test.go), and a class covers many. It waives only the five mode-controlled
// cases, so every "never" rule still asks under it, and rule 8's narrowing does not void it: the owner granted a kind of workspace work in a
// chat whose reads the owner knows.

// ScopeChatPrefix is the tap scope that writes prefix grants; ScopeChat (grantlist.go) writes the class grant.
const ScopeChatPrefix = "chat-prefix"

// THE PROVENANCE CASES: the repeatable asks of a chat's research, offered "Allow … in this chat" as a class grant on their own rule's card,
// in a chat and never in a task's run. Each covers only its rule on its tool, so a send, a write, a private-data mark or a standing task still
// asks, and the grant is written only where the guard's own hold says the call was held for that rule.
const (
	CaseSearches   = "searches"    // outbound-string-asks on a web search
	CaseTaskBriefs = "task-briefs" // outside-span-asks on a spawn's brief
)

var provenanceRule = map[string]string{CaseSearches: RuleOutboundStringAsks, CaseTaskBriefs: RuleOutsideSpanAsks}

// provenanceCase is the case `rule`'s ask on this call is offered under, or "" where none is: outside a chat, in a task's run, or another tool.
func provenanceCase(c ToolCall, rule string) string {
	if s := SessionOfTrace(c.TraceID); s == "" || strings.HasPrefix(s, "task:") {
		return ""
	}
	switch {
	case rule == RuleOutboundStringAsks && (c.Tool == SearchToolName || c.Tool == cloudSearchToolName):
		return CaseSearches
	case rule == RuleOutsideSpanAsks && isSpawnTool(c.Tool):
		return CaseTaskBriefs
	}
	return ""
}

// provenanceWaives reports whether the chat's grant covers this provenance ask, and otherwise records its case for the card's offer.
func provenanceWaives(r *request, rule string) bool {
	kase := provenanceCase(r.call, rule)
	if kase == "" {
		return false
	}
	if grantedForRun(chatKey(r.call), classGrantName(kase)) {
		r.used = append(r.used, usedGrant{chatKey(r.call), classGrantName(kase)})
		return true
	}
	r.chatCase = kase
	return false
}

const (
	classGrantPrefix  = "class:"
	prefixGrantPrefix = "prefix:"
)

func classGrantName(kase string) string     { return classGrantPrefix + kase }
func prefixGrantName(kase, p string) string { return prefixGrantPrefix + kase + ":" + p }

// chatKey is the run key a chat grant of this call lives under, or "" for a call in no chat (a task's occurrence).
func chatKey(c ToolCall) string {
	if s := SessionOfTrace(c.TraceID); s != "" {
		return SessionKey(s)
	}
	return ""
}

// chatGrantCovers reports whether a live chat grant covers this case of this call, and in what words.
func chatGrantCovers(r *request, kase string) (string, bool) {
	key := chatKey(r.call)
	if key == "" {
		return "", false
	}
	if grantedForRun(key, classGrantName(kase)) {
		r.used = append(r.used, usedGrant{key, classGrantName(kase)})
		return caseWords[kase], true
	}
	if kase == CaseWorkspaceDestroy {
		return "", false
	}
	line, ok := commandLine(r.effects)
	if !ok {
		return "", false
	}
	granted := livePrefixGrants(key, kase)
	if shell.CoveredByPrefixes(line, granted) {
		return "`" + strings.Join(granted, "`, `") + "`", true
	}
	return "", false
}

// livePrefixGrants are the prefixes granted under `key` for case `kase` that have not expired.
func livePrefixGrants(key, kase string) []string {
	lockRunGrants()
	defer runGrantsMu.Unlock()
	now := runGrantClock()
	var out []string
	lead := key + runKeySep + prefixGrantName(kase, "")
	for entry, g := range runGrants {
		if strings.HasPrefix(entry, lead) && now.Before(g.until) {
			out = append(out, strings.TrimPrefix(entry, lead))
		}
	}
	return out
}

// chatGrantsFor are the grants a tap of `scope` on this call writes, under the chat's key: none outside a chat, for a call the chain did
// not hold for a mode-controlled case, or for a prefix grant on a destroy or a line the parser cannot split into prefixes.
func chatGrantsFor(r *request, scope string) []markAllow {
	key := chatKey(r.call)
	if key == "" || r.chatCase == "" {
		return nil
	}
	if rule, mine := provenanceRule[r.chatCase]; mine {
		if h, held := HeldNow(liveFingerprint(r.call)); !held || h.Rule != rule || scope != ScopeChat {
			return nil
		}
	}
	shown := shownFor(r.call)
	switch scope {
	case ScopeChat:
		return []markAllow{{key: key, what: classGrantName(r.chatCase), lasts: SessionGrantTTL,
			shown: grantShown{tool: shown.tool, target: caseWords[r.chatCase]}}}
	case ScopeChatPrefix:
		if r.chatCase == CaseWorkspaceDestroy {
			return nil
		}
		line, ok := commandLine(r.effects)
		if !ok {
			return nil
		}
		prefixes, ok := shell.Prefixes(line)
		if !ok {
			return nil
		}
		var out []markAllow
		for _, p := range prefixes {
			out = append(out, markAllow{key: key, what: prefixGrantName(r.chatCase, p), lasts: SessionGrantTTL, shown: grantShown{tool: shown.tool, target: p}})
		}
		return out
	}
	return nil
}

// chatReason is an allow's reason when its tap writes chat grants: what they cover, in the card's words.
func (t *tap) chatReason() string {
	var what []string
	for _, g := range t.chat {
		if strings.HasPrefix(g.what, prefixGrantPrefix) {
			what = append(what, "`"+g.shown.target+"`")
		} else {
			what = append(what, g.shown.target)
		}
	}
	return "approval #" + t.id + " allows " + strings.Join(what, ", ") + " in this chat, this call included"
}

// chatOffer is what this card's "Allow for this chat" would write, for the console to draw: the class, and the prefixes when a prefix
// grant may be offered. Words only: the grant is worked out again from the call when the tap is spent.
func chatOffer(r *request, d Decision) Decision {
	if d.Decision != DecisionNeedApproval || r.chatCase == "" || chatKey(r.call) == "" {
		return d
	}
	if rule, mine := provenanceRule[r.chatCase]; mine && d.Rule != rule {
		return d
	}
	d.ChatClass = r.chatCase
	if r.chatCase != CaseWorkspaceDestroy {
		if line, ok := commandLine(r.effects); ok {
			if prefixes, ok := shell.Prefixes(line); ok {
				d.ChatPrefixes = prefixes
			}
		}
	}
	return d
}
