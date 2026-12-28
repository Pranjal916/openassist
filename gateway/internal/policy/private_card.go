package policy

import (
	"regexp"
	"strconv"
	"strings"
	"unicode"

	"openassist/gateway/internal/digest"
)

// THE FROM, TO AND WHAT-LEAVES OF A PRIVATE-DATA CARD (docs/specs/park-resume.md, "The private-data card").
//
// A private-data pause tells the owner what is leaving and where it came from: the structured match (class, source, would, masked, never the
// value), a line per thing that leaves, the labels of what the session read before this call, and the host the call goes to. They ride the held
// spool beside the action (audit/preview.go) and the preview tag covers all of them (PreviewMAC), so a room that rewrites one fails the card at
// the door. The card still shows the exact action (invariant 4); these blocks are the reading of it, and none of them holds the value.

// maxPrivateSources bounds the labels of what the session read that a card lists.
const maxPrivateSources = 8

// PrivateExtra is the block a private-data pause carries, or the zero value for any other decision: a call the private-data check did not pause
// for, or paused for and refused, has no card to draw it on. A plugin write's pause (rule 8, the hold) carries it too when the write carries a read.
func PrivateExtra(c ToolCall, d Decision) PreviewExtra {
	// A parked pause draws no block even when its decision carries a match (observe notes one on the row): the park file holds none, and the morning card
	// is made again from the file, so a tag over a block the file lacks would not verify (docs/specs/park-resume.md, "What can park").
	if d.Decision != DecisionNeedApproval || d.PrivateMatch == nil || d.Parked {
		return PreviewExtra{}
	}
	// A plugin write's pause wears the read it carries (read_check.go pluginWriteLabel), and so does a fetch's own pause (fetchLabelledRules): the other
	// rules that pause for either keep their own cards.
	labelled := labelledRules[d.Rule] || (fetchLabelledRules[d.Rule] && c.Tool == localFetchToolName)
	if d.Rule != RulePrivateData && !(labelled && d.PrivateMatch.Class == ClassRead) {
		return PreviewExtra{}
	}
	m := *d.PrivateMatch
	return PreviewExtra{Match: &m, Leaves: []string{leavesLine(&m)}, Sources: privateSources(c.TraceID), Host: d.Host}
}

// leavesLine is the line that says what leaves, from the match alone: a shape by its class and its last digits ("A social security number
// (•••-••-6789)"), a mark by its class and the note it came from ("A name from your notes (People › Sam Lee)"). It is built from fields that
// never hold the value, so it cannot.
func leavesLine(m *PrivateMatch) string {
	words := ""
	if !isReadClass(m) && m.Source == "shape" {
		words = shapeWords[m.Class]
		if words == "" {
			words = "private data"
		}
		if m.Masked != "" {
			words += " (" + m.Masked + ")"
		}
	} else {
		words = markWords(m)
	}
	r := []rune(words)
	if len(r) > 0 {
		r[0] = unicode.ToUpper(r[0])
	}
	return string(r)
}

// privateSources is what the trace and its session read before this call, for the card's From: the labels the taint ledger holds for the
// trace and the plugins its session has had an answer from (the session's flags have no TTL, the trace's entries do). Each label is read through
// the same masking the permanent ledger uses (maskedLabel, whatever the current match is), and at most maxPrivateSources are listed.
func privateSources(trace string) []string {
	labels := taintedSources(trace)
	plugins, _ := pluginsRead(trace)
	for _, plugin := range plugins {
		prefix := "mcp__" + plugin + "__"
		seen := false
		for _, label := range labels {
			if strings.HasPrefix(label, prefix) {
				seen = true
			}
		}
		if !seen {
			labels = append(labels, "mcp__"+plugin)
		}
	}
	var out []string
	for _, label := range labels {
		if len(out) == maxPrivateSources {
			break
		}
		out = append(out, maskedLabel(label))
	}
	return out
}

// shapesOnly reads a label for ID shapes whatever the call's own match is: RedactPrivate takes only the match's source from it.
var shapesOnly = &PrivateMatch{Source: "shape"}

// maskedLabel is a label of something the session read, as a person is shown it, WHICHEVER MATCH IS CURRENT. A label is the ledger's, and a search's label
// is its query, so it can hold an ID the owner once allowed a search to carry; the call this card is about may match a mark (a name) and not a shape, and
// masking by "the current match is a shape" left that number on the card, in the stored block and on the morning card. So every label passes the same
// two steps: a label with the shape of a secret is not kept, and every ID shape in it is its masked form ("•••-••-6789"), a shape found only after
// decoding leaves nothing of the line, and it is cut to the ledger's bound. A bare run of six or more digits is no shape (a nine-digit number with no
// separators is also an order number), but the check calls it a long number (readGrams), and a label shows its end only, as it does an ID's.
func maskedLabel(label string) string {
	if digest.HasSecretShape(label) {
		return capForLedger("[a key, not kept]")
	}
	return capForLedger(reLongNumber.ReplaceAllStringFunc(RedactPrivate(label, shapesOnly), maskTail))
}

// reLongNumber is a run of digits as long as the read check's long number (longNumberDigits).
var reLongNumber = regexp.MustCompile(`\d{` + strconv.Itoa(longNumberDigits) + `,}`)
