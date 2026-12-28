package policy

import (
	"fmt"
	"sort"
	"strings"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/shell"
)

// WHAT ASKS FIRST — the owner's standing answer, per family, to a question the rails would
// otherwise put to the owner on a card.
//
// Each family is `ask` or `deny`, written by the Settings screen into the overlay's `ask`
// block and loaded with it. `ask` is the pause the rails already hold; `deny` refuses without
// a card. THE LEVER ONLY NARROWS: it never lets through a call the rails would pause, so an
// irreversible act still waits for a person unless the owner refused it in advance, and a call this
// gateway cannot read still waits whatever the lever says. The one thing that sets a pause aside
// is the owner's own Allow on one plugin tool (pluginrule.go), and a lever set to deny still
// refuses that tool.
//
//   - read:  a fetch from a host not on the allowlist (readUnlisted). Its default is `allow` (the fetch passes, the private-data
//     check having read what it sends); `ask` shows the exact url on a card, and `deny` refuses without one
//   - write: an irreversible tool that is not a shell (ruleHold)
//   - shell: an irreversible shell command (ruleHold)
//   - send:  any call carrying content off the machine, declared (ruleEgress) or found in
//     its arguments (ruleSmuggledDestination), refused on `deny`
//   - spend: read by the loop's metered-call admission, never by this gateway
const (
	AskRead  = "read"
	AskWrite = "write"
	AskSend  = "send"
	AskSpend = "spend"
	AskShell = "shell"
	// AskUnattended is what a task's pause on a plugin tool becomes when nobody is there to ask: `park` files it as a card for the
	// morning (parks.go), `deny` refuses it as an unattended run's pause always was. Absent is `park`.
	AskUnattended = "unattended"
	// AskPrivate is "Private data leaving": `deny` refuses a call the private-data check would have held for a tap (an ID shape, a mark of the owner's notes),
	// so nothing asks and nothing leaves. No grant and no earlier tap lets one through (only the owner's own typed words do), and while the marks are missing or stale
	// (outbound.go strictPrivateStrings) what would have carded is refused too. A credential is refused whatever this says.
	AskPrivate = "private"

	PostureAsk  = "ask"
	PostureDeny = "deny"
	PosturePark = "park"
)

var askFamilies = map[string]bool{AskRead: true, AskWrite: true, AskSend: true,
	AskSpend: true, AskShell: true, AskPrivate: true, AskUnattended: true}

// validateAsk refuses a family or a posture this build does not know. Loud, because a typo
// here is a lever the owner believes is in force and is not. `read` and `spend` also take `allow`: for `read` it is the default (a
// public host not on the list is fetched), and for `spend`, whose reader is the loop, it means "within the daily ceiling".
func validateAsk(ask map[string]string) error {
	keys := make([]string, 0, len(ask))
	for k := range ask {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, family := range keys {
		if !askFamilies[family] {
			return fmt.Errorf("json: ask: unknown family %q", family)
		}
		got := ask[family]
		if family == AskUnattended {
			if got == PosturePark || got == PostureDeny {
				continue
			}
			return fmt.Errorf("json: ask: %s must be park or deny, got %q", family, got)
		}
		if got == PostureAsk || got == PostureDeny || ((family == AskSpend || family == AskRead) && got == "allow") {
			continue
		}
		return fmt.Errorf("json: ask: %s must be ask or deny (or allow, for read and spend), got %q", family, got)
	}
	return nil
}

// refuses reports whether the owner set this family to deny.
func (p *Policy) refuses(family string) bool {
	return p.Ask[family] == PostureDeny
}

// refusedFirst is the refusal for a call the rails would have paused, when its family is
// set to deny; false leaves the card standing.
func refusedFirst(r *request, family, what string) (Decision, bool) {
	if !r.policy.refuses(family) {
		return Decision{}, false
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleAskFirst,
		Reason: fmt.Sprintf("%s — and you set %s to deny in what asks first, so it was "+
			"refused without a card", what, family),
	}, true
}

// holdFamily is which lever answers for an irreversible call: a shell command, or any other
// irreversible tool.
func holdFamily(c ToolCall, fx []v1.Effect) string {
	if shell.IsTool(c.Tool) {
		return AskShell
	}
	if _, ok := commandLine(fx); ok {
		return AskShell
	}
	return AskWrite
}

// sendRefused is `send: deny`: no call may carry content off this machine, whatever the host.
func sendRefused(r *request, e v1.Effect, host string) (Decision, bool) {
	if !e.Sends || !r.policy.refuses(AskSend) {
		return Decision{}, false
	}
	field := strings.TrimSpace(e.SendField)
	if field == "" {
		field = "its arguments"
	}
	return Decision{
		Decision: DecisionDeny,
		Rule:     RuleAskFirst,
		Reason: fmt.Sprintf("%s carries content to %q in %s, and you set send to deny in "+
			"what asks first", r.call.Tool, host, field),
	}, true
}
