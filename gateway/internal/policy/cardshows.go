package policy

import (
	"fmt"
	"strings"

	"openassist/gateway/internal/digest"
)

// A CALL WHOSE CARD CANNOT SHOW IT IS REFUSED, NOT HELD.
//
// An approval must show the action it is asking about, and a card is bounded. Almost every call fits; a call that does not is
// either one long file content or body, which the card cuts and marks, or one the card cannot lay out at all. The second
// kind is what is refused here: it is a pause turned into a denial after the chain, before any card exists, so an owner is never
// asked to approve what the card cannot put in front of them (digest.CardGap says which).
//
//   - more arguments than a card holds. A card that listed the ones it dropped would let the call's padding choose, by its
//     argument names, what the owner is not told, so the card is not raised. No real call comes near the number;
//   - a part of a send that must be whole and would be cut: its recipients, its subject, an attachment or any argument but the
//     body. A `to` of two thousand addresses and one more would show the owner the first of them.
//   - one recipient or attachment argument spelled more than once in different cases (`CC` beside `cc`). The card ranks those
//     arguments by name, folded to lowercase, so forty spellings of `recipient` would each rank above the bcc and fill the block
//     that opens the card. No real call spells an argument twice.
//   - a working directory longer than a path can be, on any card (a search's too).
//   - any argument but file content and a body that the card would cut, under any name; on a tool whose spec seals it as a send, those too
//     (the call is then a send whatever its argument names, and digest.CardGap is told so).
//
// The reason names the arguments and never repeats a value, so the model that reads it can fix the call and nothing a page put in
// a value travels back through it.

// withCardThatShows is the verdict, or the refusal that replaces a pause whose card cannot show the call.
func withCardThatShows(d Decision, c ToolCall, sealedSend bool) Decision {
	if d.Decision != DecisionNeedApproval {
		return d
	}
	var what []string
	if !digest.PlaceShowsWhole(c.Cwd) {
		what = append(what, "its approval card cannot show its working directory whole")
	}
	var omitted, cut, clash []string
	if CardIsOfArguments(c, d) {
		omitted, cut, clash = digest.CardGap(c.Tool, c.ToolInput, d.CardLead, c.Cwd, sealedSend)
	}
	if len(what) == 0 && len(omitted) == 0 && len(cut) == 0 && len(clash) == 0 {
		return d
	}
	if len(omitted) > 0 {
		what = append(what, fmt.Sprintf("its approval card cannot show %d of its arguments, %s", len(omitted), quotedNames(omitted)))
	}
	if len(cut) > 0 {
		what = append(what, "its approval card cannot show all of "+quotedNames(cut))
	}
	if len(clash) > 0 {
		what = append(what, "it spells one recipient or attachment argument more than once in different cases ("+quotedNames(clash)+")")
	}
	d.Decision = DecisionDeny
	d.Rule = RuleCardCannotShow
	d.Reason = fmt.Sprintf("%s was refused before any card was raised: %s. A card that leaves part of a call out, or a call whose arguments it "+
		"cannot put in order, is one nobody can approve, so nothing was asked and nothing was run. Call it again with fewer or shorter "+
		"arguments, each spelled once.", c.Tool, strings.Join(what, ", and "))
	return d
}

// CardIsOfArguments reports whether the card for this pause is drawn from the call's arguments (digest.ActionLeading). One is not: a
// web search's, which names the host and the query it was held for. The audit package draws its spool by the same test.
func CardIsOfArguments(c ToolCall, d Decision) bool {
	if _, ok := c.ToolInput["query"].(string); ok && c.Tool == SearchToolName && d.Host != "" {
		return false
	}
	return true
}

// quotedNames is up to five argument names as they are read in a sentence, and how many more there were. A name is the call's own
// text, so each is held to forty bytes and one with the shape of a secret is not repeated.
func quotedNames(names []string) string {
	const most, longest = 5, 40
	shown := names
	if len(shown) > most {
		shown = shown[:most]
	}
	out := make([]string, len(shown))
	for i, name := range shown {
		// A name is the call's own text, and a secret in it is not sent back to the model that wrote it.
		if digest.HasSecretShape(name) {
			name = "«redacted»"
		}
		out[i] = fmt.Sprintf("%q", digest.Truncate(name, longest))
	}
	text := strings.Join(out, ", ")
	if len(names) > most {
		text += fmt.Sprintf(" and %d more", len(names)-most)
	}
	return text
}
