package digest

import (
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"unicode"
)

// A CARD THAT CANNOT LOSE AN ARGUMENT TO PADDING, AND SAYS WHEN IT RUNS PAST ITS BOX.
//
// The approval card used to be the lines of a call joined and cut at max_action_len. The cut falls on the END, and the end is
// where a send's `cc`, `bcc` and `attachments` sit once a body, which the model writes, is long enough to push them past the
// bound: the call still carried the bcc and the owner never saw it. The card box shows about ten rows and scrolls, so the same body
// kept inside the bound, or a few hundred bytes and four hundred newlines, hides the bcc as well as a cut does. That is the rule
// "an approval must show the action it is asking about" failing in the one place an attacker chooses the length.
//
// So a card that does not fit, and every send, is laid out, not cut:
//
//   - every line is a whole argument (`name: value`), and each is redacted BEFORE it is escaped or cut, so a secret after a
//     newline is replaced and one that straddles a cut is replaced whole, never half shown;
//   - the lines share the bound by max-min fairness: a line shorter than the common cap is shown in full, and the long
//     lines are cut to that cap, so no line, however long, takes room another needs;
//   - a cut line ends in a marker that says it was cut and how long it was, and a card with any cut opens with a notice, so a
//     short card is never mistaken for a whole one;
//   - small lines (isLong says what is not, counting the rows the box draws them in) are printed before the long ones, and for a
//     send the order is fixed whatever else the call carries: the recipients, cc, bcc, reply-to, reply-all, attachments and forward id
//     by name, then the rest, then the body last (namedRank, rankBody); a recipient block that passes the box is named in one row;
//   - if the call has so many arguments that not every one can keep even cutFloor bytes, the lines that fit are shown, the
//     sentinel's lead and the headline first, and the card ends in a line that names how many arguments are not shown.
//
// THE LAST CASE IS NOT ONE A CARD IS RAISED FOR. A call whose card cannot show every argument it must, or in whose send a
// recipient, a subject or an attachment had to be cut, is refused by the policy before any card exists (policy.RuleCardCannotShow,
// from CardGap), because the line that says "not shown" lets an attacker choose, by the names of padding arguments, what it
// does not show, and an owner cannot approve what the card does not put in front of them. The closing line stays as the second
// wall for a caller that did not ask.
//
// A CARD THAT RUNS PAST ITS BOX SAYS SO ON ROW ONE (continuesNotice), and that is a FLOOR: rows are counted by what the box draws
// (drawnWidth: a wide character takes two columns, a character the console writes out as `\u200b` takes six), at a width and a height
// chosen to say it early. The console measures the real render (`scrollHeight > clientHeight`) and says it itself, outside the scroller,
// whatever the padding, the character width or the phone; this row is for a reader that has no box to measure. The notice is decided
// over the whole card as it is spooled, the working directory included (ActionLeadingIn).
//
// The result is deterministic: it depends only on the lines and the bound, never on map order or time, and the card of a call that
// is not a send and fits is byte-for-byte what it was before this file existed.
const (
	// cutFloor is the least a cut line keeps: its name, the head of its value and the marker.
	cutFloor = 96
	// rowWidth is the columns the card's box wraps a line at, counted low on purpose: a narrow box is the one that hides most.
	rowWidth = 60
	// shortRows is the most rows, wrapped at rowWidth, a small line may take. The box shows about ten.
	shortRows = 3
	// boxRows is the rows the card's box shows before it scrolls, less one: a floor, so the row that says a card continues comes early.
	boxRows = 9
	// goesToRoom bounds the row that names the recipient block, in bytes.
	goesToRoom = 240
	// omissionRoom bounds the closing line that names the arguments not shown (and is itself bounded by a quarter of the card).
	omissionRoom = 400
	// omittedName bounds one argument's name in that line.
	omittedName = 40
	// continuesNotice is row one of a card that runs past its box (boxRows): the box scrolls, and what is beyond the first screen is said to be.
	continuesNotice = `[CONTINUES BELOW: scroll, this card is longer than its box]`
	// goesToPrefix opens the row that names a send's recipient block.
	goesToPrefix = "[goes to: "
	// cutNotice opens a card in which anything was cut or left out.
	cutNotice = `[SHORTENED CARD: lines marked "[cut" are in part]`
)

// Where a line of a send prints. Lower first; the lines of a call that is not a send are all rankRest.
const (
	rankRecipients      = -100 // who it goes to
	rankSecondRecipient = -90  // another recipient key beside the one picked, or the reprint of a mixed list
	rankNamedBase       = -50  // cc, bcc, reply-to, attachments, forward id: namedRank adds their order
	rankRest            = 0    // the subject and everything else, small lines before long
	rankBody            = 100  // the body, a line of its own, last
)

// namedRank is where an argument that names who else gets a message, or what travels with it, prints in a send: right after the
// recipients, by name, whatever else the call holds. The names are the card's own recipient keys (a second one beside the `to` it
// picked), the console's (`RECIPIENT_ROWS` in mailfields.ts: cc, bcc, reply-to), `reply_all`, which adds recipients, and the
// attachments. A name this does not know prints with the rest, which is why a send is refused when it has more arguments than a
// card holds.
func namedRank(name string) int {
	switch lower := strings.ReplaceAll(strings.ToLower(name), "-", "_"); lower {
	case "cc":
		return rankNamedBase
	case "bcc":
		return rankNamedBase + 1
	case "reply_to", "replyto":
		return rankNamedBase + 2
	case "reply_all":
		return rankNamedBase + 3
	case "attachments", "attachment", "include_forwarded_attachments":
		return rankNamedBase + 4
	case "forward_message_id":
		return rankNamedBase + 5
	default:
		if slices.Contains(SendKeys, FoldKey(name)) {
			return rankSecondRecipient
		}
	}
	return rankRest
}

// cardLine is one argument of the call as the card prints it.
type cardLine struct {
	name   string // the argument, for the line that names what could not be shown
	text   string // `name: value`, or the headline; unredacted until layoutCard
	raw    string // the text redacted and not yet spelled out (redactLines)
	alike  bool   // a host field whose lookalike was spelled out before the line was built (HostField)
	path   bool   // a path field's line: its value spelled out as a path (PathField), so a file name's accented letters stay readable
	label  string // the `name: ` a path line's value follows, spelled as text; "" for the headline, whose whole text is the value
	pinned bool   // the lead and the headline: the last to go when the card cannot show everything
	whole  bool   // a line of a send that may not be cut: a recipient, the subject, an attachment, anything but the body
	rank   int    // where it prints, among the lines of a send
}

// cardResult is a laid-out card and what it could not show.
type cardResult struct {
	text    string
	omitted []string // arguments left out altogether
	cut     []string // lines that had to be whole and were cut
	clash   []string // arguments of a send that spell a recipient or attachment argument another does, in another case
	anyCut  bool
	// rawFirst is the card's first row before its characters were spelled out (visible.go): whether a card must open with the call's own
	// line is decided on what the call wrote, not on its escapes.
	rawFirst string
}

// rows is how many rows of rowWidth columns the text takes in the box, counting what the box DRAWS: a newline starts a row and a long line
// wraps, a wide character takes two columns, a combining mark none, and a character the console writes out as what it is (`\t`,
// `\x1b`, `\u200b`, `\u00a0`: `kernel/lib/visible.ts`) takes as many columns as that spelling. A zero-width space is six columns of padding,
// not zero.
func rows(text string) int {
	n := 0
	for rest := text; ; {
		line, more, found := strings.Cut(rest, "\n")
		cols := 0
		for _, r := range line {
			cols += drawnWidth(r)
		}
		n += max(1, (cols+rowWidth-1)/rowWidth)
		if !found {
			return n
		}
		rest = more
	}
}

// drawnWidth is the columns one character takes in the box. The console draws a character that acts (a control, a format character, a
// separator, any space but " ") as its own spelling; the rest is the character itself, two columns where it is wide, none where it is a mark.
func drawnWidth(r rune) int {
	switch {
	case r == ' ':
		return 1
	case !unicode.IsGraphic(r) || unicode.Is(unicode.Zs, r):
		switch {
		case r == '\t' || r == '\r':
			return 2
		case r < 0x100:
			return 4
		case r < 0x10000:
			return 6
		default:
			return 10
		}
	case unicode.Is(unicode.Mn, r) || unicode.Is(unicode.Me, r):
		return 0
	case isWide(r):
		return 2
	}
	return 1
}

// wideRanges are the code points drawn two columns wide in a monospace box (East Asian wide and fullwidth, and the emoji blocks). The same
// table is in core/security/cardframe.py, pinned by gateway/testdata/card-frame.json.
var wideRanges = [][2]rune{
	{0x1100, 0x115F}, {0x2E80, 0x303E}, {0x3041, 0x33FF}, {0x3400, 0x4DBF}, {0x4E00, 0x9FFF}, {0xA000, 0xA4CF}, {0xA960, 0xA97F},
	{0xAC00, 0xD7A3}, {0xF900, 0xFAFF}, {0xFE10, 0xFE19}, {0xFE30, 0xFE6F}, {0xFF00, 0xFF60}, {0xFFE0, 0xFFE6},
	{0x1F300, 0x1F64F}, {0x1F680, 0x1F6FF}, {0x1F900, 0x1F9FF}, {0x1FA70, 0x1FAFF}, {0x20000, 0x2FFFD}, {0x30000, 0x3FFFD},
}

func isWide(r rune) bool {
	for _, span := range wideRanges {
		if r >= span[0] && r <= span[1] {
			return true
		}
	}
	return false
}

// isLong reports whether a line takes more rows than a small one, which is all it takes to carry the lines after it out of sight.
func isLong(l cardLine) bool { return rows(l.text) > shortRows }

// layoutCard is the card for `lines` within `budget` bytes. The card of a call that is not a send, whose lines fit, is joined as it
// came. Any other is laid out: the lines of a send in their fixed order, the rest small lines first, each long line cut to its fair
// share.
func layoutCard(lines []cardLine, budget int, send bool) cardResult {
	if !send {
		if whole := redactLines(lines); joinedLen(whole) <= budget {
			return cardResult{text: joinLines(whole), rawFirst: firstRaw(whole)}
		}
	}
	order := arrange(redactLines(lines))
	// The rows that open the card take their room from it, so the bound still holds; a smaller room only cuts more.
	var top []string
	if row := goesToRow(order); row != "" {
		top = append(top, row)
		budget -= len(row) + 1
	}
	card := fit(order, budget)
	if card.anyCut || len(card.omitted) > 0 {
		top = append(top, cutNotice)
		card = fit(order, budget-len(cutNotice)-1)
	}
	if len(top) > 0 {
		card.text = strings.Join(top, "\n") + "\n" + card.text
		card.rawFirst = top[0]
	}
	return card
}

// firstRaw is the first line's text as redacted, before it was spelled out.
func firstRaw(lines []cardLine) string {
	if len(lines) == 0 {
		return ""
	}
	return lines[0].raw
}

// goesToRow is the one row that opens a send whose recipient block (the recipients and what names who else gets it or what travels
// with it) runs past ten rows: it names every argument of the block, and says how many rows a long one takes. The block is padded
// before it is read as a list of people, and the names stay on the first screen when the values do not. "" when the block fits.
func goesToRow(order []cardLine) string {
	var names []string
	total := 0
	for _, l := range order {
		if l.rank >= rankRest {
			continue
		}
		n := rows(l.text)
		total += n
		name := l.name
		if l.rank == rankRecipients {
			name = "to"
		}
		name = leadValue(Truncate(redactSecrets(name), omittedName))
		if n > shortRows {
			name += " (" + strconv.Itoa(n) + " rows)"
		}
		names = append(names, name)
	}
	if total <= boxRows {
		return ""
	}
	row := goesToPrefix + strings.Join(names, ", ") + "]"
	if len(row) > goesToRoom {
		row = Truncate(row[:len(row)-1], goesToRoom-1) + "]"
	}
	return row
}

// arrange is the print order: the lines ranked before the rest (a send's recipients and what names who else gets it), small before
// long and by rank within each, so a short bcc is above a padded cc; then the rest, small before long, each group in the order it
// came; then the lines ranked after (the body).
func arrange(lines []cardLine) []cardLine {
	var before, rest, after []cardLine
	for _, l := range lines {
		switch {
		case l.rank < rankRest:
			before = append(before, l)
		case l.rank > rankRest:
			after = append(after, l)
		default:
			rest = append(rest, l)
		}
	}
	byRank := func(ls []cardLine) { sort.SliceStable(ls, func(i, j int) bool { return ls[i].rank < ls[j].rank }) }
	byRank(before)
	byRank(after)
	return append(append(smallFirst(before), smallFirst(rest)...), after...)
}

// fit shares `budget` among the lines, which are already in print order.
func fit(order []cardLine, budget int) cardResult {
	shown, omitted := admit(order, budget)

	avail := budget - (len(shown) - 1)
	closing := ""
	if len(omitted) > 0 {
		closing = omissionLine(omitted, min(omissionRoom, budget/4))
		avail -= 1 + len(closing)
	}
	sizes := make([]int, len(shown))
	for i, l := range shown {
		sizes[i] = len(l.text)
	}
	limit := fairCap(sizes, avail)
	// Bytes the cap leaves over go, one each, to the lines that were cut, in print order, so a cut card fills its bound exactly.
	spare := avail - cappedSum(sizes, limit)

	card := cardResult{}
	out := make([]string, 0, len(shown)+1)
	for _, l := range shown {
		width := len(l.text)
		if width > limit {
			width = limit
			if spare > 0 {
				width++
				spare--
			}
		}
		if width < len(l.text) {
			card.anyCut = true
			if l.whole {
				card.cut = append(card.cut, l.name)
			}
		}
		out = append(out, cutLine(l.text, width))
	}
	if closing != "" {
		out = append(out, closing)
	}
	for _, l := range omitted {
		card.omitted = append(card.omitted, l.name)
	}
	card.text = strings.Join(out, "\n")
	card.rawFirst = firstRaw(shown)
	return card
}

// spelled is text as this line spells it out (visible.go): as a path for a path field's line, else as any text is.
func (l cardLine) spelled(text string) (string, bool) {
	if l.path {
		if l.label == "" {
			return PathField(text)
		}
		if rest, ok := strings.CutPrefix(text, l.label); ok {
			label, labelAlike := visible(l.label)
			value, valueAlike := PathField(rest)
			return label + value, labelAlike || valueAlike
		}
	}
	return visible(text)
}

func redactLines(lines []cardLine) []cardLine {
	out := make([]cardLine, len(lines))
	for i, l := range lines {
		// Redacted first, so a secret is replaced before its characters are spelled out; then every character that acts and every lookalike
		// letter is written as its escape (visible.go), before the line is measured or cut.
		l.raw = redactSecrets(l.text)
		l.text, _ = l.spelled(l.raw)
		out[i] = l
	}
	return out
}

func joinLines(lines []cardLine) string {
	texts := make([]string, len(lines))
	for i, l := range lines {
		texts[i] = l.text
	}
	return strings.Join(texts, "\n")
}

func joinedLen(lines []cardLine) int {
	n := len(lines) - 1
	for _, l := range lines {
		n += len(l.text)
	}
	return n
}

// smallFirst is the lines with the small ones before the long ones, each group in the order it came.
func smallFirst(lines []cardLine) []cardLine {
	out := make([]cardLine, 0, len(lines))
	for _, long := range []bool{false, true} {
		for _, l := range lines {
			if isLong(l) == long {
				out = append(out, l)
			}
		}
	}
	return out
}

// admit is the lines the card can show at cutFloor each, in print order, and the ones it cannot, in the order they were refused.
// Every line is admitted unless the floors alone do not fit the bound; then the lead and the headline are admitted first, and
// the rest in print order, until the room (less the line that names what is left out) is used. A line that does not fit is
// skipped, not the end of the scan: a short line after it may still.
func admit(order []cardLine, budget int) (shown, omitted []cardLine) {
	need := func(l cardLine) int { return min(len(l.text), cutFloor) + 1 }
	total := -1
	for _, l := range order {
		total += need(l)
	}
	if total <= budget {
		return order, nil
	}
	room := budget - 1 - min(omissionRoom, budget/4)
	admitted := make([]bool, len(order))
	used := 0
	for _, pinned := range []bool{true, false} {
		for i, l := range order {
			if l.pinned != pinned || used+need(l) > room {
				continue
			}
			used += need(l)
			admitted[i] = true
		}
	}
	for i, l := range order {
		if admitted[i] {
			shown = append(shown, l)
		}
	}
	for _, pinned := range []bool{true, false} {
		for i, l := range order {
			if !admitted[i] && l.pinned == pinned {
				omitted = append(omitted, l)
			}
		}
	}
	return shown, omitted
}

// fairCap is the largest cap c with the sum of min(size, c) within avail: the common width the long lines are cut to.
func fairCap(sizes []int, avail int) int {
	lo, hi := 0, 0
	for _, n := range sizes {
		hi = max(hi, n)
	}
	for lo < hi {
		mid := (lo + hi + 1) / 2
		if cappedSum(sizes, mid) <= avail {
			lo = mid
		} else {
			hi = mid - 1
		}
	}
	return lo
}

func cappedSum(sizes []int, limit int) int {
	sum := 0
	for _, n := range sizes {
		sum += min(n, limit)
	}
	return sum
}

// cutLine is text held to width bytes, marker included. A text that is that short already is returned as it is.
func cutLine(text string, width int) string {
	if len(text) <= width {
		return text
	}
	marker := "… [cut: " + strconv.Itoa(len(text)) + " bytes in all]"
	keep := width - len(marker)
	// Cut on a rune boundary, as Truncate does.
	for keep > 0 && !isRuneStart(text[keep]) {
		keep--
	}
	return text[:max(keep, 0)] + marker
}

// omissionLine says how many arguments the card does not show, and names as many as the room holds. A name is the call's own text,
// so it is redacted, held to omittedName bytes and escaped where it holds a control or format character, as a lead value is.
func omissionLine(omitted []cardLine, room int) string {
	line := fmt.Sprintf("[%d more argument(s) NOT SHOWN:", len(omitted))
	for i, l := range omitted {
		name := leadValue(Truncate(redactSecrets(l.name), omittedName))
		sep := " "
		if i > 0 {
			sep = ", "
		}
		// Room is kept for the " …]" that says the list goes on, unless this name is the last.
		reserve := len("]")
		if i < len(omitted)-1 {
			reserve = len(", …]")
		}
		if len(line)+len(sep)+len(name)+reserve > room {
			if i == 0 {
				return line + " …]"
			}
			return line + ", …]"
		}
		line += sep + name
	}
	return line + "]"
}
