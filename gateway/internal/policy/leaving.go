package policy

import (
	"slices"
	"strings"

	"openassist/gateway/internal/digest"
)

// WHAT LEFT, AS HISTORY KEEPS IT. A call of a tool whose arguments the private-data check reads (a search, a fetch, a source's URL) carries its line
// on its audit row, an ordinary allow included, so History shows the URL or the query and not only the host. Each private value the check knows in it
// is masked to its first and last characters, whatever excused it: an ID, a long number or an address that the notes hold or this session's reads
// returned. An ID shape keeps its last digits (redactShapes). A finding the line cannot point at keeps nothing of the line: a name, a phrase, a run of
// words, a value found only once decoded or read backwards. With no marks in force the check cannot tell what is private, so the row keeps no line, as it never did.

// leak is a private value standing in a text: its byte span, and the value as the check reads it (folded, joined), so a decoded spelling of it is
// known to be the same value.
type leak struct {
	start, end int
	value      string
}

// leavingLine is the audit line for a call of a tool the private check reads; "" for any other call, whose row keeps the rule it had.
func (p *Policy) leavingLine(c ToolCall, d Decision) string {
	if p.PrivateCheck == nil || len(p.PrivateArguments[c.Tool]) == 0 {
		return ""
	}
	line := digest.Render(c.Tool, c.ToolInput)
	if line == "" || len(p.privateStrings(c)) == 0 {
		return line // nothing the check reads, as a bare allowlisted URL: nothing in it can be private, and the marks are not looked at
	}
	m := liveMarks(p.PrivateCheck.Path)
	if m == nil {
		return ""
	}
	notKept := "[private data, not kept]"
	if d.PrivateMatch != nil && d.PrivateMatch.Source != "shape" {
		notKept = "[" + markWords(d.PrivateMatch) + ", not kept]"
	}
	line, ok := redactShapes(line)
	if !ok {
		return line
	}
	snap := readSnapshotOf(c.TraceID)
	leaks, whole := leaksIn(line, m, snap)
	if whole {
		return notKept
	}
	shown := map[string]bool{}
	for _, l := range leaks {
		shown[l.value] = true
	}
	for _, layer := range mirrored(layers(line))[1:] {
		decoded, whole := leaksIn(layer, m, snap)
		if whole || slices.ContainsFunc(decoded, func(l leak) bool { return !shown[l.value] }) {
			return notKept
		}
	}
	return maskLeaks(line, leaks)
}

// leaksIn is every ID, long number and address of a text that the marks or the session's prints hold, and whether the text carries what cannot be
// pointed at: a name or a phrase of the notes, a run of words a read returned.
func leaksIn(text string, m *marks, snap readSnapshot) (out []leak, whole bool) {
	folded := fold(text) // the same bytes at the same places: only A-Z change
	held := func(class byte, gram []byte) bool {
		if _, _, ok := m.lookup(class, gram); ok {
			return true
		}
		if c, ok := snap.recalled[printOf(class, gram)]; ok && c == class {
			return true
		}
		return len(snap.prints) > 0 && len(ordinalsOf(snap.prints, printOf(class, gram))) > 0
	}
	for _, at := range reEmail.FindAllIndex(folded, -1) {
		if held('e', folded[at[0]:at[1]]) {
			out = append(out, leak{at[0], at[1], string(folded[at[0]:at[1]])})
		}
	}
	var toks [][]int
	for _, at := range reToken.FindAllIndex(folded, -1) {
		if folded[at[0]] < 0x80 {
			toks = append(toks, at)
		}
	}
	for i, at := range toks {
		if tok := folded[at[0]:at[1]]; len(tok) >= longNumberDigits && digitCount(tok) == len(tok) && held('d', tok) {
			out = append(out, leak{at[0], at[1], string(tok)})
		}
		// The runs eachID looks up, with where each stands.
		var id []byte
		digits := 0
		for j := i; j < len(toks) && j-i < idLookTokens; j++ {
			tok := folded[toks[j][0]:toks[j][1]]
			if id = append(id, tok...); len(id) > idMaxBytes {
				break
			}
			digits += digitCount(tok)
			if len(id) >= idMinBytes && digits >= idMinDigits && (j > i || digitCount(id) < len(id)) && held('i', id) {
				out = append(out, leak{at[0], toks[j][1], string(id)})
			}
		}
	}
	m.scan(text, func(h markHit) bool { whole = h.class == 'n' || h.class == 'p'; return whole })
	if !whole && len(snap.prints) > 0 {
		never := func(byte, []byte) bool { return false }
		whole = slices.ContainsFunc(candidatesIn([]printSet{{prints: snap.prints}}, snap.words, []string{text}, never, false),
			func(c readCandidate) bool { return c.class == 'r' })
	}
	return out, whole
}

// maskLeaks masks each leak where it stands, overlapping ones as one.
func maskLeaks(line string, leaks []leak) string {
	slices.SortFunc(leaks, func(a, b leak) int { return a.start - b.start })
	var b strings.Builder
	at := 0
	for i := 0; i < len(leaks); {
		start, end := leaks[i].start, leaks[i].end
		for i++; i < len(leaks) && leaks[i].start < end; i++ {
			end = max(end, leaks[i].end)
		}
		b.WriteString(line[at:start])
		b.WriteString(maskEnds(line[start:end]))
		at = end
	}
	b.WriteString(line[at:])
	return b.String()
}

// maskEnds hides every letter and digit of a value but its first and its last, and keeps its separators: "MARLOW-5823" reads "M•••••-•••3".
func maskEnds(s string) string {
	alnum := func(c byte) bool { return c >= '0' && c <= '9' || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' }
	first, last := -1, -1
	for i := 0; i < len(s); i++ {
		if alnum(s[i]) {
			if first < 0 {
				first = i
			}
			last = i
		}
	}
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if alnum(s[i]) && i != first && i != last {
			b.WriteString("•")
		} else {
			b.WriteByte(s[i])
		}
	}
	return b.String()
}
