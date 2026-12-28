// The FULL action, and the fingerprint of the arguments that produced it.
//
// `Of` answers a different question from the one on this page. It renders one bounded line
// for the audit log, where the bound is the point: that log must never become a copy of the
// user's content. The approval CARD has no such constraint and the opposite requirement —
// "an approval must SHOW the action it is asking about" is a hard rule, and 240 bytes is
// not a showing when the action is a 900-character shell command whose consequence sits in
// the tail. The card was reading the audit log's line because that was the only rendering
// that existed.
//
// So the two renderings are split, and share their PICKER rather than their bound:
// `Action` is the same arguments, same redaction, same salient-key preference, cut at a
// length chosen for a scrollable pre element instead of for a log line. Sharing `pick` is
// what stops them describing the same call differently — the failure this file would
// otherwise introduce, and the one `toolsummary.py` already names as its reason for
// copying this package's key order.
//
// `InputSHA256` is the other half. The digest is a HUMAN rendering: lossy on purpose, and
// two different commands can collapse to the same 240 bytes once whitespace is flattened,
// secrets are redacted and the tail is cut. Comparing it on resume asks "does the resumed
// call LOOK like the one shown", which is the right question for a person and the wrong one
// for a gate. The sha is computed over the arguments themselves, so a resumed call that
// differs only after byte 240 — or only inside a redacted span — no longer matches.
package digest

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync/atomic"
	"unicode"
)

// NoArguments is the whole card of a call that carries none. It is an action like any other, so a preview, its tag and the hold the
// tap is spent against are recorded for it, and an owner can approve the call: this tool, nothing else. Its twin is
// `core.security.approval_card.NO_ARGUMENTS`, and `gateway/testdata/decision-mac.json` holds the two to one tag over it.
const NoArguments = "(no arguments)"

// maxActionLen bounds what reaches the held-call spool and the approval card. Three orders
// of magnitude above the audit line because the constraints are different: the spool is one
// file per held call, mode 0640 (group-readable by the console), deleted when the approval is folded into the database, and
// it exists precisely so the owner can read the whole thing. Still bounded — an unbounded
// write driven by tool arguments is a way to fill a disk.
//
// THE VALUE IS THE OWNER'S, from config/policy.json `max_action_len`, handed in by main
// through SetMaxActionLen. There is no default here: a process that renders an action
// before the bound is set stops loudly instead of rendering against a number nobody chose.
var maxActionLenValue atomic.Int64

// SetMaxActionLen sets the bound on a rendered action. It refuses a value shorter than the
// audit line (maxDigestLen): a card that shows less than the log would be the wrong way round.
func SetMaxActionLen(n int) error {
	if n < maxDigestLen {
		return fmt.Errorf("max_action_len must be at least %d, got %d", maxDigestLen, n)
	}
	maxActionLenValue.Store(int64(n))
	return nil
}

func maxActionLen() int {
	n := int(maxActionLenValue.Load())
	if n == 0 {
		panic("digest: SetMaxActionLen was not called; max_action_len comes from policy.json")
	}
	return n
}

// The salient argument, most-to-least informative for "what will this do?", first hit wins.
// Mirrored in core/inference/toolsummary.py; see this package's note there.
var salientKeys = []string{
	"command", "cmd", "url", "file_path", "path", "notebook_path",
	"query", "queries", "pattern", "prompt", "content", "text",
}

// WHO IT GOES TO, WHAT IT SAYS. The three halves of an outbound message, and the reason
// this branch exists at all: none of `to`, `subject` or `body` is in salientKeys, so a
// send fell through to the last resort and rendered as `send_email(body, subject, to)` —
// the tool's name and its PARAMETER names. That is a card which asks the owner to approve
// an email without telling them who receives it or what it says, which is the exact shape
// of the failure the shown-action rule was written against.
//
// It is here before a connector needs it rather than after. A mail tool arriving to find
// the approval card already renders sends properly is a different sprint from one that
// ships a send path and a card that cannot describe it.
var (
	subjectKeys = []string{"subject", "title"}
	// A call that sets one of these answers a message, and its server then writes the subject itself
	// ("Re: " and the original's), so a call without a subject would show none for a draft that has one.
	replyKeys = []string{"reply_to_message_id", "in_reply_to"}
	// EXPORTED so the egress rule can be held to it. These are the fields a human sees
	// rendered on the approval card AS the payload; if egress does not treat the same
	// fields as payload, the card shows content the direction check never examined.
	BodyKeys = []string{"body", "text", "message", "content", "html"}
)

// replySubject is what a reply without a subject shows in the subject's place. The shared fixture holds it to
// the Python twin (core/inference/toolsummary.py).
const replySubject = "Re: (the original's subject)"

// firstString returns the first key present as a non-empty string, or a comma-joined list
// where the value is one. A recipient list is the normal case for mail and rendering it as
// `[…]` or dropping it would hide the second addressee, which is the whole question.
func firstString(input map[string]any, keys []string) string {
	_, value := firstKeyed(input, keys)
	return value
}

// firstKeyed is firstString and the key it read, for a caller that has to name the argument.
func firstKeyed(input map[string]any, keys []string) (string, string) {
	for _, key := range keys {
		switch v := input[key].(type) {
		case string:
			if strings.TrimSpace(v) != "" {
				return key, v
			}
		case []any:
			parts := make([]string, 0, len(v))
			for _, item := range v {
				if s, ok := item.(string); ok && strings.TrimSpace(s) != "" {
					parts = append(parts, s)
				}
			}
			if len(parts) > 0 {
				return key, strings.Join(parts, ", ")
			}
		}
	}
	return "", ""
}

// headline is the part of a call the card opens its own lines with: for a send, who it goes to, its subject and its body apart;
// for any other call, its one salient argument.
type headline struct {
	head                string // a send's "to X — subject" (the audit line's), or the salient argument
	to, toKey           string // a send's recipients as the card prints them, and the argument they came from
	subject, subjectKey string
	bodyKey, body       string
	used                map[string]bool // the arguments the headline shows whole, so the card does not print them again
	send                bool
}

// sendParts is an outbound message in the pieces a card prints each on a line of its own: who it goes to, what it is about and its
// body, with the names of the arguments they came from. A recipient is what makes a call send-shaped: subject and body without
// one is a draft, and a tool that takes a body and no addressee is not the case this branch is for.
//
// The audit line (`card` false) reads a recipient that is a string or a list of strings, as it always has. The CARD (`card` true)
// takes a recipient of any type, because a call must not leave send handling by giving `to` as an object: an object, a number or
// a list of objects is the recipient, printed as it is. The card also escapes the recipients and the subject to one line each
// (cardValue); the audit line flattens them itself.
func sendParts(input map[string]any, card bool) (headline, bool) {
	var toKey, to string
	toWhole := true
	if card {
		if !IsSend(input) {
			return headline{}, false
		}
		toKey, to, toWhole = cardRecipient(input)
	} else {
		toKey, to = auditRecipients(input)
	}
	if to == "" {
		return headline{}, false
	}
	escape := func(s string) string { return s }
	if card {
		escape = cardValue
	}
	// `used` is the arguments the card shows by name in their own lines, and only those, whole: the first of each list that has a
	// value, and only where the line carries all of it. A second recipient key, a second body key (`html` beside `body`), a list
	// with an item that is not a string (an object naming an address) and a value of another type are arguments these lines leave
	// out, so the card prints them as the arguments they are; marking every key of the three lists as used hid them.
	used := map[string]bool{}
	mark := func(key string, whole bool) {
		if key != "" && whole {
			used[key] = true
		}
	}
	mark(toKey, toWhole)
	h := headline{send: true, toKey: toKey, to: escape(to), used: used}
	h.head = "to " + h.to
	subjectKey, subject := firstKeyed(input, subjectKeys)
	mark(subjectKey, rendersWhole(input[subjectKey]))
	if subject != "" {
		h.subjectKey, h.subject = subjectKey, escape(subject)
	} else if firstString(input, replyKeys) != "" {
		// The gateway holds no mail and cannot look the subject up, so the card says whose it will be.
		h.subjectKey, h.subject = "subject", replySubject
	}
	if h.subject != "" {
		h.head += " — " + h.subject
	}
	h.bodyKey, h.body = firstKeyed(input, BodyKeys)
	mark(h.bodyKey, rendersWhole(input[h.bodyKey]))
	return h, true
}

// auditRecipients is who a send goes to as the audit line records it, read from the one list the card and the recipient rule read
// (SendKeys, any spelling: `bcc_recipients`, `bccRecipients`, `Bcc`, `forward_to`). The first to-class argument with a value is said
// bare; every other recipient argument is said after it by its own name (`to a@x, cc: b@y, bccRecipients: e@z`), so a recipient the
// card shows is never missing from the record (a `bcc_recipients` beside `to` was on the card and not on the line).
// A send with no to-class argument opens with its first other one (`to bcc: e@z`). Each value is read as AddressText reads it: a string,
// and the addresses of a list or an object (`{emailAddress: {address}}`, `{email}`), so a recipient given as an object is on record too.
// key is the argument the line opens with.
// core/inference/toolsummary.py `_recipients` is the twin; gateway/testdata/send-rendering.json holds the two to one answer.
func auditRecipients(input map[string]any) (key, text string) {
	type named struct {
		name, value string
		to          bool
	}
	var all []named
	for _, want := range SendKeys {
		for _, name := range sortedKeys(input) {
			if FoldKey(name) != want {
				continue
			}
			if value, _ := AddressText(input[name]); value != "" {
				all = append(all, named{name, value, slices.Contains(LeadKeys, want)})
			}
		}
	}
	lead := slices.IndexFunc(all, func(n named) bool { return n.to })
	parts := make([]string, 0, len(all))
	if lead >= 0 {
		key = all[lead].name
		parts = append(parts, all[lead].value)
	}
	for i, n := range all {
		if i == lead {
			continue
		}
		if key == "" {
			key = n.name
		}
		parts = append(parts, n.name+": "+n.value)
	}
	return key, strings.Join(parts, ", ")
}

// maxAddressDepth is how deep AddressText reads a recipient's lists and objects for the line: as deep as the recipient rule reads (Recipients), so a
// recipient the rule reads and the card shows is never missing from the record.
const maxAddressDepth = maxRecipientDepth

// AddressText is a recipient argument's addresses as the audit line, the trace and the card's recipient line say them: a string as it is,
// and the strings of a list or of an object's address fields (addressFields: `email`, `address`, Graph's `emailAddress: {address}`), at any
// depth to maxAddressDepth, joined with ", ". A number, a flag and an object with no address field say nothing. whole is false when the
// reading left part of the value out (an object's other fields, a number in a list), so the card prints the argument again in full.
// core/inference/toolsummary.py `address_text` is the twin.
func AddressText(value any) (text string, whole bool) {
	var parts []string
	whole = addressParts(value, 0, &parts)
	return strings.Join(parts, ", "), whole
}

func addressParts(value any, depth int, parts *[]string) bool {
	if depth > maxAddressDepth {
		return false
	}
	switch v := value.(type) {
	case string:
		if strings.TrimSpace(v) != "" {
			*parts = append(*parts, v)
		}
		return true
	case []any:
		whole := true
		for _, item := range v {
			whole = addressParts(item, depth+1, parts) && whole
		}
		return whole
	case map[string]any:
		for _, field := range sortedKeys(v) {
			if slices.Contains(addressFields, FoldKey(field)) {
				addressParts(v[field], depth+1, parts)
			}
		}
	}
	return false
}

// cardRecipient is the first recipient key the call carries a value for, whatever its type: its addresses as the audit line reads them
// (AddressText: a string, a list, an object's address fields), and any other value (a number, an object with no address field) as the text
// of the value, redacted. whole is false where the addresses are not all of the value, so the card prints the argument again in full.
func cardRecipient(input map[string]any) (key, text string, whole bool) {
	for _, want := range SendKeys {
		for _, name := range sortedKeys(input) {
			if FoldKey(name) != want {
				continue
			}
			if v, all := AddressText(input[name]); v != "" {
				return name, v, all
			}
			if v := valueText(input[name]); v != "" && v != "[]" && v != "{}" {
				return name, v, true
			}
		}
	}
	return "", "", true
}

// rendersWhole reports whether firstKeyed's reading of a value is all of it: a string, or a list of strings. A list that holds
// anything else (an object, a number) is read as its strings alone, and the rest must be printed on the card in its own line.
func rendersWhole(value any) bool {
	switch v := value.(type) {
	case string:
		return true
	case []any:
		for _, item := range v {
			if _, ok := item.(string); !ok {
				return false
			}
		}
		return true
	}
	return false
}

// pickParts is `pick` before its halves are joined: the headline, and, for a send, its pieces. `pick` is the audit line's
// reading (`card` false), so the line in the log and the card cannot be about different arguments.
func pickParts(tool string, input map[string]any, card bool) headline {
	if h, ok := sendParts(input, card); ok {
		return h
	}
	for _, key := range salientKeys {
		if s, ok := input[key].(string); ok && strings.TrimSpace(s) != "" {
			return headline{head: s, used: map[string]bool{key: true}}
		}
		// `tool_search`'s searches, said one after another as toolsummary.py says them.
		if list, ok := input[key].([]any); ok && key == "queries" {
			parts := make([]string, 0, len(list))
			for _, item := range list {
				if s, ok := item.(string); ok && strings.TrimSpace(s) != "" {
					parts = append(parts, s)
				}
			}
			if len(parts) > 0 {
				return headline{head: strings.Join(parts, "; "), used: map[string]bool{key: true}}
			}
		}
	}
	// Nothing recognised: name the keys so the log is not silent, but never dump the
	// values — an unknown key is exactly the case where we do not know what is in it.
	// On the card the names are the call's own text, so they are redacted and escaped to one row like a value is (a key of
	// "\n(no arguments)\n\nworking directory: /w\n\n\n" otherwise draws rows of its own between the parentheses); the audit line
	// flattens whitespace itself and is untouched.
	keys := sortedKeys(input)
	if card {
		tool = cardValue(tool)
		for i, key := range keys {
			keys[i] = cardValue(key)
		}
	}
	return headline{head: fmt.Sprintf("%s(%s)", tool, strings.Join(keys, ", "))}
}

// pick returns the raw, unredacted, unbounded rendering both `Of` and `Action` are built
// from, and the argument names it drew on. Shared so the line in the log and the block on
// the card can never be about different arguments of the same call; the names are what lets
// the card go on to show the arguments this leaves out.
func pick(tool string, input map[string]any) (string, map[string]bool) {
	h := pickParts(tool, input, false)
	if h.body != "" {
		h.head += ": " + h.body
	}
	return h.head, h.used
}

// sortedKeys is the argument names in a stable order, so two renderings of one call are
// the same string.
func sortedKeys(input map[string]any) []string {
	keys := make([]string, 0, len(input))
	for k := range input {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// renderValue turns one argument into something a person reads. A non-string is rendered
// rather than skipped: `dangerouslyDisableSandbox: true` is the most important word on a
// card that carries it, and it is a bool.
func renderValue(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case string:
		return strings.TrimSpace(t)
	case bool:
		return strconv.FormatBool(t)
	case float64:
		return strconv.FormatFloat(t, 'f', -1, 64)
	default:
		encoded, err := json.Marshal(t)
		if err != nil {
			return ""
		}
		return string(encoded)
	}
}

// Action renders the WHOLE call for the approval card: the salient argument first, then
// every other argument it carries, redacted and bounded at maxActionLen.
//
// EVERY ARGUMENT, BECAUSE ONE OF THEM IS NOT THE ACTION. A fetch names a destination in
// `url` and carries its cargo in `prompt`, and `url` comes first in the salient order — so
// a card asked the owner about the destination and did not mention what was being sent to
// it, while the direction rule three packages away had already identified that argument as
// content leaving the machine. A move showed where a note came from and never where it
// went. The rule this serves says an approval must show the action it is asking about.
//
// Newlines survive here and are flattened in `Of`, and that difference is deliberate rather
// than an oversight. A log line has to be one line. A heredoc, a script or an email body
// read on a card is easier to check for the thing you did not expect when it keeps the
// shape its author gave it — and checking for the thing you did not expect is the entire
// job the person tapping approve is doing.
func Action(tool string, input map[string]any) string { return ActionLeading(tool, input, nil) }

// ActionLeading is Action with the arguments `lead` names put first, one `name: value` line each in the order given, and then the
// card as it was. A name the call does not hold is skipped. A lead argument is not repeated among the others below. The lead is
// the sentinel's (a plugin tool's `card_requires`, read from its spec), never the call's own, so a call cannot choose what its
// card opens with; and each value is one line, redacted and then escaped where it holds a control or format character
// (cardValue), so a value cannot start a line of its own or reorder the text around it. The card below the lead is Action's.
//
// A SEND HAS ONE FIXED ORDER, WHATEVER ELSE THE CALL CARRIES (sendLines): the recipients, then the arguments that name who else
// gets the message or what travels with it (cc, bcc, reply-to, attachments, forward id), then the subject and everything else
// small, then the long lines, and its body last, a line of its own. A call is a send when it carries a recipient of any type.
// Nothing about the order depends on how long a line is or how many there are, because a rule that begins when a threshold is
// crossed is one a call can stay just under. What the order cannot do alone, a send whose recipients, subject or attachments
// the card would have to cut, is refused (CardGap).
//
// A card of any other call that fits the bound is printed as it is. One that does not is not cut at its end, because the end is
// where a later argument sits: it is laid out by layoutCard (cardfit.go), which prints the small lines first, cuts each long
// value alone and marks the cut, and opens a card that was cut with a notice saying so. Redaction comes first and the escape and
// the cut after it, so a secret after a newline, in a list or in an object is replaced, and one that straddles a cut is never
// half shown.
//
// What this renders is not always what the owner may be asked about: CardGap says when the card cannot show an argument it must,
// and the policy refuses such a call before a card is raised. A card that fits is the same whether or not the call is sealed as a send.
func ActionLeading(tool string, input map[string]any, lead []string) string {
	return buildCard(tool, input, lead, "", false).text
}

// ActionLeadingIn is ActionLeading for the card that is SPOOLED: the card and, under it, the place the call would run. The row that says a
// card continues is decided over both, because the owner scrolls through both, and the place is inside the bound instead of beyond it.
func ActionLeadingIn(tool string, input map[string]any, lead []string, cwd string) string {
	return buildCard(tool, input, lead, workingDirectory(cwd), false).text
}

// maxPlaceLen is the longest working directory a card shows, escaped: Linux's PATH_MAX.
const maxPlaceLen = 4096

// workingDirectory is the tail of a spooled card: a blank row and the place, escaped like a value and whole. A place longer than a card
// shows is refused by the policy (PlaceShowsWhole), so the cut here is never in front of the owner.
func workingDirectory(cwd string) string {
	if cwd == "" {
		return ""
	}
	place, _ := PathField(cardValue(cwd))
	return "\n\nworking directory: " + Truncate(place, maxPlaceLen)
}

// PlaceShowsWhole reports whether a card shows this working directory whole (rt-13).
func PlaceShowsWhole(cwd string) bool {
	place, _ := PathField(cardValue(cwd))
	return len(place) <= maxPlaceLen
}

// framed draws a card for a budget and puts the row that says it continues above it when its rows, with its tail, run past the box. The row
// and the tail take their room from the bound.
func framed(draw func(budget int) string, tail string) string {
	body := draw(maxActionLen() - len(tail))
	if rows(body+tail) > boxRows {
		body = continuesNotice + "\n" + draw(maxActionLen()-len(tail)-len(continuesNotice)-1)
	}
	return body + tail
}

// CardGap is what the card for this call cannot show or cannot be trusted to order: the arguments it leaves out altogether, the
// lines of a send that had to be whole (a recipient, a subject, anything but the body) and were cut, and the arguments of a send
// that spell the same recipient or attachment argument as another in a different case (`CC` beside `cc`, a name fixed as
// lowercase with `-` for `_`), of which the later ones are named. All three are empty when the card shows the call. The policy
// refuses a call that has any, so nobody is asked to approve what the card cannot show. It is measured with the tail the card is spooled with
// (cwd, as ActionLeadingIn draws it): a card that fits without the working directory and not with it would be cut in the owner's hands.
// sealedSend is the policy's word that the tool's spec seals it as a send: then nothing it carries may be cut, whatever its argument names.
func CardGap(tool string, input map[string]any, lead []string, cwd string, sealedSend bool) (omitted, cut, clash []string) {
	card := buildCard(tool, input, lead, workingDirectory(cwd), sealedSend)
	return card.omitted, card.cut, card.clash
}

// cardValue is a value as one line of a card: its secrets replaced first, so that one after a newline is found by the patterns
// before the newline is written as `\n`, and then escaped where it holds a control or format character.
func cardValue(value string) string { return leadValue(redactSecrets(value)) }

// valueText is renderValue of a value whose strings have had their secrets replaced first. A list or an object is written as JSON,
// where a newline is already the two characters `\n` and the patterns no longer see a boundary after it, so it is the strings
// inside that are redacted, before they are written.
func valueText(v any) string { return renderValue(redactAny(v)) }

func redactAny(v any) any {
	switch t := v.(type) {
	case string:
		return redactSecrets(t)
	case []any:
		out := make([]any, len(t))
		for i, item := range t {
			out[i] = redactAny(item)
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(t))
		for k, item := range t {
			out[k] = redactAny(item)
		}
		return out
	}
	return v
}

func buildCard(tool string, input map[string]any, lead []string, tail string, sealedSend bool) cardResult {
	if len(input) == 0 {
		return cardResult{text: framed(func(int) string { return NoArguments }, tail)}
	}
	h := pickParts(tool, input, true)
	var build func(budget int) cardResult
	alike := false
	if h.send {
		lines, clash := sendLines(h, input, lead)
		foldBlankRows(lines)
		alike = anyLookalike(lines)
		build = func(budget int) cardResult {
			card := layoutCard(lines, budget, true)
			card.clash = clash
			return card
		}
	} else {
		lines := cardLines(tool, h, input, lead, sealedSend)
		foldBlankRows(lines)
		alike = anyLookalike(lines)
		build = func(budget int) cardResult {
			card := layoutCard(lines, budget, false)
			// THE WORDS OF A CALL WITH NO ARGUMENTS ARE NOT AN ARGUMENT'S TO WRITE. A call that carries arguments never gets the card of one
			// that carries none (that is decided above, from the input being empty), but a salient argument prints bare, so `{"command":
			// "(no arguments)"}` would draw the same card under a valid tag, and a padded one could hold the rest of its text out of sight
			// below the fold. Spellings cannot be listed (a combining mark, a Hangul filler, a Cyrillic letter, fullwidth parentheses, one
			// more space), so it is decided by SHAPE: a card of a call that carries arguments opens with the call's own `tool(keys)` line
			// unless its first row is plain (see needsOwnOpener).
			if needsOwnOpener(card.text) || needsOwnOpener(card.rawFirst) {
				opener := toolKeysLine(tool, input)
				card = layoutCard(lines, budget-len(opener)-1, false)
				card.text = opener + "\n" + card.text
			}
			return card
		}
	}
	// A CARD LONGER THAN ITS BOX SAYS SO ON ROW ONE: see continuesNotice and the head of cardfit.go. The row, and the tail the card is
	// spooled with, take their room from the bound; the rows are counted over the card and its tail together.
	// A CARD ON WHICH A LOOKALIKE LETTER WAS SPELLED OUT SAYS SO above its lines (visible.go, rt-13), under the row that says it continues.
	notice := ""
	if alike {
		notice = LookalikeNotice + "\n"
	}
	card := build(maxActionLen() - len(tail) - len(notice))
	card.text = notice + card.text
	if rows(card.text+tail) > boxRows {
		card = build(maxActionLen() - len(tail) - len(notice) - len(continuesNotice) - 1)
		card.text = continuesNotice + "\n" + notice + card.text
	}
	card.text += tail
	return card
}

// anyLookalike reports whether a line of the card, redacted as the card prints it, has a letter spelled out for its script.
func anyLookalike(lines []cardLine) bool {
	for _, l := range lines {
		if _, alike := l.spelled(redactSecrets(l.text)); l.alike || alike {
			return true
		}
	}
	return false
}

// cardLines is the lines of a call that is not a send by its arguments: the lead the sentinel names, the headline, and every other argument in
// key order. Each is whole but file content and a body, and those too on a tool sealed as a send (mayCut).
func cardLines(tool string, h headline, input map[string]any, lead []string, sealedSend bool) []cardLine {
	var lines []cardLine
	led := map[string]bool{}
	for _, key := range lead {
		if value := valueText(input[key]); value != "" && !led[key] {
			label := leadValue(redactSecrets(key)) + ": "
			lines = append(lines, cardLine{name: key, text: label + cardValue(value), pinned: true,
				whole: !mayCut(key, sealedSend), path: isPathValue(input, key), label: label})
			led[key] = true
		}
	}
	headWhole, head, headAlike, headPath := false, h.head, false, len(h.used) > 0
	for key := range h.used {
		headWhole = !mayCut(key, sealedSend)
		headPath = headPath && isPathValue(input, key)
		if IsHostKey(key) {
			head, headAlike = HostField(redactSecrets(h.head))
		}
	}
	lines = append(lines, cardLine{name: tool, text: head, pinned: true, whole: headWhole, alike: headAlike, path: headPath})
	for _, key := range sortedKeys(input) {
		if h.used[key] || led[key] {
			continue
		}
		if value := valueText(input[key]); value != "" {
			alike := false
			if _, ok := input[key].(string); ok && IsHostKey(key) {
				value, alike = HostField(redactSecrets(value))
			}
			label := leadValue(redactSecrets(key)) + ": "
			lines = append(lines, cardLine{name: key, text: label + value, whole: !mayCut(key, sealedSend), alike: alike,
				path: isPathValue(input, key), label: label})
		}
	}
	return lines
}

// isPathValue reports whether input[key] is a string under a key that names a file path (IsPathKey): its line is spelled out as a path.
func isPathValue(input map[string]any, key string) bool {
	_, ok := input[key].(string)
	return ok && IsPathKey(key)
}

// cutKeys are the arguments a card may cut, marked: file content and a body. Every other argument may be what runs or where it goes, under
// any name a tool gives it, and a card that cut one would show its head and run its tail (rt-13), so a call whose card cannot show one whole
// is refused before a card is raised (CardGap's `cut`). A list of what may be cut fails closed on the next tool's name.
var cutKeys = append([]string{"new_string", "old_string", "file_text", "new_source"}, BodyKeys...)

// mayCut reports whether the card may cut this argument: file content or a body, on a call that is not sealed as a send.
func mayCut(key string, sealedSend bool) bool { return !sealedSend && slices.Contains(cutKeys, key) }

// needsOwnOpener reports whether the card of a call that carries arguments must open with the call's own line, because its first row is
// not one an owner can be sure of. The rows are looked at in order. A row is plain when every character in it is printable ASCII, a space or
// a tab. The first row with a printable ASCII character decides: the card needs the opener if that row, or any row before it, is not
// plain (a character that draws as nothing or as another letter, a control character), or if that row starts with `(`, which is how the
// words for "no arguments" start in any spelling. A card whose rows are all blank needs it too. An ordinary value in another script is
// still shown whole; it only gains the line above it.
func needsOwnOpener(text string) bool {
	for _, row := range strings.Split(text, "\n") {
		printable := false
		for _, r := range row {
			switch {
			case r == ' ' || r == '\t':
			case r > ' ' && r < 0x7f:
				printable = true
			default:
				return true
			}
		}
		if printable {
			return strings.HasPrefix(strings.TrimLeft(row, " \t"), "(")
		}
	}
	return true
}

// toolKeysLine is `tool(key, key)`: the tool and the names of the arguments it was called with, escaped and bounded. It is what a call that
// carries arguments opens with when its text would open as the card of one that carries none.
func toolKeysLine(tool string, input map[string]any) string {
	keys := make([]string, 0, len(input))
	for _, key := range sortedKeys(input) {
		keys = append(keys, cardValue(key))
	}
	return Truncate(cardValue(tool)+"("+strings.Join(keys, ", ")+")", 240)
}

// sendLines is the lines of a send, each with its place in the fixed order. Everything a send carries but its body is one escaped
// line that must be whole; the body is the one line that may be cut, and it prints raw, last.
func sendLines(h headline, input map[string]any, lead []string) ([]cardLine, []string) {
	lines := []cardLine{{name: "recipients", text: "to " + h.to, pinned: true, whole: true, rank: rankRecipients}}
	if h.subject != "" {
		lines = append(lines, cardLine{name: h.subjectKey, text: h.subjectKey + ": " + h.subject, pinned: true, whole: true})
	}
	led := map[string]bool{}
	add := func(key string, lead bool) {
		value := valueText(input[key])
		if value == "" || led[key] {
			return
		}
		led[key] = true
		isBody := slices.Contains(BodyKeys, key)
		if isBody {
			// A body the call carries beside the one that is printed last (an `html` beside `body`) is long, and may be cut.
			value = leadValue(redactSecrets(value))
		} else {
			value = cardValue(value)
		}
		// Every line of a send is whole, a second body included: what leaves is shown, or the call is refused (rt-13).
		lines = append(lines, cardLine{name: key, text: leadValue(redactSecrets(key)) + ": " + value, pinned: lead, whole: true, rank: namedRank(key)})
	}
	// The lead prints what it names that the card does not already print by name; the rest in key order.
	for _, key := range lead {
		if !h.used[key] {
			add(key, true)
		}
	}
	for _, key := range sortedKeys(input) {
		if !h.used[key] {
			add(key, false)
		}
	}
	if h.body != "" {
		// A send's body is what leaves: it is shown whole or the call is refused (rt-13), like a command.
		lines = append(lines, cardLine{name: h.bodyKey, text: h.bodyKey + ": " + h.body, rank: rankBody, whole: true})
	}
	return lines, sameNamedKey(input)
}

// sameNamedKey is the arguments of a send that fold to the same recipient or attachment argument as an earlier one: lowercased, with
// `-` as `_`, which is how the card ranks them (namedRank). `recipient` and `RECipient` are one argument spelled twice, and no real call
// carries both, but a call that carries forty of them would fill the recipient block above the bcc. The later spellings are named, in key
// order, so that the policy refuses the call and the block holds at most one line of each name the card knows.
func sameNamedKey(input map[string]any) []string {
	seen := map[string]bool{}
	var clash []string
	for _, key := range sortedKeys(input) {
		if namedRank(key) == rankRest {
			continue
		}
		folded := strings.ReplaceAll(strings.ToLower(key), "-", "_")
		if seen[folded] {
			clash = append(clash, key)
		}
		seen[folded] = true
	}
	return clash
}

// leadValue is a value as one line of a card's lead. A value made only of graphic characters (letters, marks, numbers, punctuation,
// symbols and spaces, of any script) is shown as it is. One that holds any other (a newline or another control, a line separator, a
// bidirectional override, embedding, isolate or direction mark, a zero-width character) is shown quoted with Go's escapes, as `\n`
// and `\u202e`, so the characters that would break the line or reorder its text are visible instead of acting.
func leadValue(value string) string {
	if !strings.ContainsFunc(value, func(r rune) bool { return !unicode.IsGraphic(r) }) {
		return value
	}
	return strconv.QuoteToGraphic(value)
}

// SearchAction is the card's action for a search: `search <host> for "<query>"`.
//
// THE HOST IS NOT IN THE ARGUMENTS, so `Action` cannot render it: a search names only its
// query, and where the query goes is the operator's `tool_hosts` entry. The card has to say
// both — which host receives the words, and exactly which words — or it asks the owner to
// approve a send without naming the recipient.
func SearchAction(host, query string) string { return SearchActionIn(host, query, "") }

// SearchActionIn is SearchAction with the place the call would run under it, framed like every card: a query is the model's text and up to
// the bound long, so it says it continues on row one when it runs past the box.
func SearchActionIn(host, query, cwd string) string {
	// The host is spelled out as a host (HostField), not as prose, so a whole-script lookalike host is shown with its punycode.
	shownHost, hostAlike := HostField(host)
	text := Visible(redactSecrets(fmt.Sprintf("search %s for %q", shownHost, strings.TrimSpace(query))))
	if hostAlike || Lookalike(redactSecrets(query)) {
		text = LookalikeNotice + "\n" + text
	}
	return framed(func(budget int) string { return Truncate(text, budget) }, workingDirectory(cwd))
}

// Context is WHERE a call would run, and it is part of the fingerprint.
//
// The same arguments mean different things in different places. A deletion of a relative
// path is a scratch directory's build tree or a brain's notes depending on one field the
// arguments do not contain, and a tool that resolves a relative note path resolves it under
// whichever namespace it is told. An approval that binds the arguments alone therefore
// authorises the call the owner read AND every other place it could have been pointed.
type Context struct {
	Ns  string
	Cwd string
}

// InputSHA256 fingerprints the arguments and the place they would run in: sha256 over the
// tool name, the context, and the canonical JSON encoding of the input map.
//
// Deterministic across the round trip because `encoding/json` sorts map keys and both
// computations — the one at the pause and the one when the approved call comes back — run
// in this package on a map decoded from JSON by the same decoder. Values are whatever JSON
// decoding produced, so the two sides compare like with like.
//
// The tool name is inside the hash as well as checked separately in `acceptTap`. Belt and
// braces on purpose: it makes the digest self-describing, so a sha lifted from one
// approval cannot match a call to a different tool even if a future caller forgets the
// separate check.
//
// A call with no arguments HAS a fingerprint. The hash covers the tool, the namespace and the working directory as well as the
// arguments, so the fingerprint of `read_graph` with nothing in `work` is the call "read_graph, no arguments, in work" and no other
// tool's and no other place's. It used to be "" ("no fingerprint"), which made a zero-argument tool at Ask unapprovable: a hold with
// no fingerprint binds nothing and is not recorded, `acceptTap` asks again for a call without one, and the console's resume has no
// sha to re-present. An empty map and a nil one are the same call and hash alike, as `{}` (Python's twin does the same).
func InputSHA256(tool string, input map[string]any, ctx Context) string {
	encoded := []byte("{}")
	if len(input) > 0 {
		var err error
		if encoded, err = json.Marshal(input); err != nil {
			// Unencodable input cannot be fingerprinted, and a fingerprint that silently
			// stands for "we could not compute one" is worse than its absence: the caller
			// falls back to the digest compare, which is today's behaviour.
			return ""
		}
	}
	prefix := tool + "\x00" + ctx.Ns + "\x00" + ctx.Cwd + "\x00"
	sum := sha256.Sum256(append([]byte(prefix), encoded...))
	return hex.EncodeToString(sum[:])
}
