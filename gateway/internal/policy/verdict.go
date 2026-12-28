package policy

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"strings"

	"openassist/gateway/internal/shell"
)

// verdictTagVersion is the first field of VerdictMAC's string (`core.security.modeverdict.VERSION`).
const verdictTagVersion = "verdict-v1"

// Preview is what this gateway would decide of a call, asked for a card a conversation's mode files before the call reaches it
// (core/loop/mode.py) and for a held call's card: the decision, its rule, and whether the call is one it holds as irreversible, or a shell
// line that may run code it cannot read. The console's password classifier reads it (core/security/modeverdict.py): an `ls` in an Ask chat is
// one tap, a `git clone` it holds for a write it cannot place and a `python3 -m pip` it holds for code it cannot read are one tap in the
// runner, an `rm -rf` asks for the password.
type Preview struct {
	Decision     string
	Rule         string
	Irreversible bool
	// Unread is a shell line held as irreversible only for code this gateway cannot read (`python3 -m pip`, a script by path), not for what it
	// would do (shell.Destroys): the card says "runs code this machine can't read", not "can't be undone", and in the runner its Allow once is
	// one tap (core/security/modeverdict.ordinary). UNDER THE TAG (VerdictMAC's irreversible field reads `u`), so a room that writes the row
	// cannot claim it for an `rm -rf`.
	Unread bool
	// ChatClass and ChatPrefixes are what "Allow for this chat" on the held call would write (classgrants.go): the button's words. UNDER THE TAG
	// (VerdictMAC), so a room that writes the row cannot offer the owner a grant under words the sentinel never said.
	ChatClass    string
	ChatPrefixes []string
	// decided is the whole decision, which the card is drawn from (`Decided`): the host a search names and the arguments its card opens with.
	decided Decision
}

// Decided is the decision Preview read, for drawing the call's card as a held call's is drawn (audit.Shown).
func (v Preview) Decided() Decision { return v.decided }

// Preview decides the call as Authorize would and keeps nothing: no tap is accepted or spent (the call is asked without one), no
// grant is marked used, and the caller writes no audit row and mints no ticket for it.
func (p *Policy) Preview(c ToolCall) Preview {
	c = withoutTap(c)
	d := p.decide(c, false).Decision
	fx := p.effectsOf(c)
	irreversible, unread := isIrreversible(c, p, fx), false
	if line, ok := commandLine(fx); ok && shell.IsTool(c.Tool) {
		// A GIT WORD THE LINE COMPUTES may be an option that runs a program (shell.StrictBackstop): the hold files it as an effect it cannot read, and
		// the console must not take it as a line read whole, so it is irreversible here, as code this gateway cannot read is.
		if _, held := shell.StrictBackstop(line); held {
			irreversible = true
		}
		unread = irreversible && !shell.Destroys(line, p.IrreversibleBash)
	}
	return Preview{Decision: d.Decision, Rule: d.Rule, Irreversible: irreversible, Unread: unread, ChatClass: d.ChatClass,
		ChatPrefixes: d.ChatPrefixes, decided: d}
}

// VerdictMAC binds a Preview to the call it is about, or "" where no key is held: the room writes the approvals row the verdict is
// stored on, so the console counts a verdict only when this tag verifies over the fingerprint it holds for the card. The trace is
// hashed on its own, as in PreviewMAC. A verdict that offers a chat grant carries one more field, the class and its prefixes hashed
// together; one that offers none is signed as before. Pinned by `gateway/testdata/decision-mac.json` (`verdict_cases`).
func VerdictMAC(trace, span, tool, content string, v Preview) string {
	key := approvalKey()
	if len(key) == 0 {
		return ""
	}
	irreversible := "0"
	if v.Irreversible && v.Unread {
		irreversible = "u"
	} else if v.Irreversible {
		irreversible = "1"
	}
	fields := []string{verdictTagVersion, span, tool, content, v.Decision, v.Rule, irreversible, canonHex([]string{trace})}
	if v.ChatClass != "" || len(v.ChatPrefixes) > 0 {
		fields = append(fields, canonHex(append([]string{v.ChatClass}, v.ChatPrefixes...)))
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(strings.Join(fields, "|")))
	return hex.EncodeToString(mac.Sum(nil))
}
