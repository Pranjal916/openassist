package policy

import (
	"bytes"
	"encoding/base32"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"net/url"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"openassist/gateway/internal/egress"
)

// THE PRIVATE-DATA CHECK (docs/specs/3-gateway.md, "Private-data check"). What a search, a URL or a body sends is read for a shape
// (private_shapes.go) and for the console's keyed marks (private_marks.go), in every session, and a URL's host name is read as its path and query are. In observe mode
// a match goes on the audit row as `private_match`, its class, source and what a deciding check would do, never the value. In decide
// mode a credential is refused with no card, an ID shape cards whatever the owner typed, and a mark cards unless the owner typed its
// tokens in this session or a grant on it covers the call. A tap on a mark's card for "this task" is, in a chat, a grant on that one
// mark for that chat, which Start clean releases with the chat's key (and SessionGrantTTL bounds); outside a chat it is the run's. Under "Private data leaving: deny" no grant
// excuses a mark. With no marks to check (rt-48)
// the strings are held to the owner's words again (outbound.go strictPrivateStrings). It steps aside for a call refusedAhead refuses,
// as RuleOutboundStringAsks does, and keeps to its own file because E2c reaches into outbound.go.

// PrivateCheck is the policy's `private_check`: where the console's marks file is, and the mode (observe or decide). Absent, no check.
type PrivateCheck struct {
	Path string `json:"path"`
	Mode string `json:"mode"`
}

const (
	PrivateObserve = "observe"
	PrivateDecide  = "decide"
	// A string is read whole, in windows of privateWindow bytes that overlap by privateOverlap, so a key or a name cut by one window is
	// whole in the next (the overlap is longer than any shape and any run of words the check looks for). A string over privateHardCap is
	// refused rather than half read: a lookup costs a hash a word, and nothing a person types or a connector sends is that long.
	privateWindow  = 64 << 10
	privateOverlap = 4 << 10
	privateHardCap = 4 << 20
)

// validatePrivate: the check and its arguments come together, and a schema names the arguments.
func (p *Policy) validatePrivate() error {
	switch c := p.PrivateCheck; {
	case c == nil && len(p.PrivateArguments) > 0:
		return errors.New("private_arguments names what to read but private_check, which says where the marks are, is absent")
	case c != nil && c.Mode != PrivateObserve && c.Mode != PrivateDecide:
		return fmt.Errorf("private_check.mode must be %q or %q, got %q", PrivateObserve, PrivateDecide, c.Mode)
	case c != nil && !filepath.IsAbs(c.Path):
		return fmt.Errorf("private_check.path must be an absolute path, got %q", c.Path)
	case c != nil && len(p.PrivateArguments) == 0:
		return errors.New("private_check needs private_arguments, which name what it reads")
	}
	return p.validateMarked("private_arguments", p.PrivateArguments)
}

// decidePrivateData: observe notes a match on the request and passes; decide answers it.
func decidePrivateData(r *request) (Decision, bool) {
	p := r.policy
	if p.PrivateCheck == nil {
		return Decision{}, false
	}
	if p.PrivateCheck.Mode != PrivateDecide {
		m := p.privateMatch(r.call)
		if m == nil {
			if p.decideRecalled(r, false); r.private != nil {
				return Decision{}, false
			}
			return p.decideRead(r)
		}
		if !refusedAhead(r) {
			r.private = m
		}
		return Decision{}, false
	}
	// "Private data leaving" on deny means nothing private leaves: only the owner's own typed words excuse a mark then, never a grant or a task's
	// terms, so what the owner allowed before they set the lever stops too.
	covered := r.markCovered
	if p.refuses(AskPrivate) {
		covered = r.markTyped
	}
	found := p.privateFound(r.call, covered)
	if found == nil {
		if d, decided := p.refuseUnchecked(r); decided {
			return d, true
		}
		// A value the chat's recall handed over, which the marks may not name yet (recall_values.go).
		if d, decided := p.decideRecalled(r, true); decided || r.private != nil {
			return d, decided
		}
		// Credentials, ID shapes and marks found nothing; what the session read is the last thing the call is read against (read_check.go).
		return p.decideRead(r)
	}
	if refusedAhead(r) {
		return Decision{}, false
	}
	m := found.match
	if found.shape != "" {
		m.Masked = maskTail(found.shape)
	}
	r.private = &m
	if m.Would == DecisionDeny {
		return Decision{Decision: DecisionDeny, Rule: RulePrivateData, Reason: privateReason(r.call.Tool, &m, found.hit)}, true
	}
	if p.refuses(AskPrivate) {
		// The owner set "Private data leaving" to deny: the card is a refusal, with no tap to give, and it is reached before a grant or a tap is looked
		// at. A tap given before the owner set the lever, or a grant that covered this call, does not carry it out: it was given under a lever that asked.
		return Decision{Decision: DecisionDeny, Rule: RulePrivateData,
			Reason: refusedByTheLever(privateReason(r.call.Tool, &m, found.hit))}, true
	}
	r.mark = r.markAllowFor(found.hit, &m)
	if alreadyGrantedForRun(r) {
		return Decision{}, false
	}
	if _, ok := r.acceptTap(); ok {
		return Decision{}, false
	}
	return Decision{Decision: DecisionNeedApproval, Rule: RulePrivateData, Reason: privateReason(r.call.Tool, &m, found.hit)}, true
}

// issuedFetch reports whether the call fetches a URL a search, a page or the owner's message delivered, used unchanged (Issued). Such a URL skips
// the ID-shape match only (a slug reads as an ID): a credential, a mark, a recalled value, the read check and the Deny lever still hold, because
// a result can echo the owner's value back and opening it carries the value to a second host.
func issuedFetch(c ToolCall) bool {
	url, _ := c.ToolInput["url"].(string)
	return c.Tool == localFetchToolName && url != "" && Issued(c.TraceID, url)
}

// deniedWords end the reason of a refusal that is the lever's.
const deniedWords = "; Private data leaving is set to Deny, so it is refused without asking"

// waitsWords end a card's reason: what a card says of itself, which a refusal is not ("so it waits for you; ... so it is refused without asking" said both).
const waitsWords = ", so it waits for you"

// refusedByTheLever is a card's reason said as the refusal the lever made of it: the same thing carried, one verdict. A reason with no waiting in it takes the
// lever's words as they are.
func refusedByTheLever(reason string) string {
	before, after, found := strings.Cut(reason, waitsWords)
	if !found {
		return reason + deniedWords
	}
	return before + ", and Private data leaving is set to Deny, so it is refused without asking" + after
}

// refuseUnchecked is the lever's half of the fail-strict path (outbound.go strictPrivateStrings): while the marks are missing, forged or stale the check
// cannot tell the owner's notes from anything else, so the strings it cannot vouch for are held to the owner's words, and with "Private data leaving" on deny a
// string that would have carded is refused. Without the lever the card is outbound-string-asks's, further down the chain.
func (p *Policy) refuseUnchecked(r *request) (Decision, bool) {
	if !p.refuses(AskPrivate) || refusedAhead(r) {
		return Decision{}, false
	}
	if foreign, _ := strictForeign(r); foreign == "" {
		return Decision{}, false
	}
	return Decision{Decision: DecisionDeny, Rule: RulePrivateData,
		Reason: callWords(r.call.Tool) + " carries text you did not type, and the private-data check has no marks of your notes to read it against" + deniedWords}, true
}

// privateFinding is the first thing a call's private arguments carry that the check acts on: a credential, else an ID shape (and its
// text, which the card masks), else a mark the call is not excused from carrying.
type privateFinding struct {
	match PrivateMatch
	shape string
	hit   *markHit
}

// privateMatch is the finding observe mode notes, with no mark excused. Nil when nothing.
func (p *Policy) privateMatch(c ToolCall) *PrivateMatch {
	f := p.privateFound(c, nil)
	if f == nil {
		return nil
	}
	return &f.match
}

// privateStrings is what the check reads of the call: its marked arguments (a URL's path and query) and, for a URL, its host name and its
// fragment. The host is the page's choice once any public host passes (`readUnlisted`), so `https://123-45-6789.evil.example/` sends an ID to a
// name server as surely as `?q=` does. A host on the allowlist is the operator's own choice and is not read. A fragment is read although HTTP
// never sends it: a value the model put there is a value it meant to carry. A login in a URL never gets here (RuleEgressUserinfoRefused). The
// owner-words rule stays blind to the host and the fragment (outbound.go).
func (p *Policy) privateStrings(c ToolCall) []string {
	marks := p.PrivateArguments[c.Tool]
	out := markedStrings(marks, c)
	for _, arg := range sortedArguments(marks) {
		if marks[arg] == OutboundURL {
			out = append(out, p.urlHosts(c.ToolInput[arg])...)
			if s, ok := c.ToolInput[arg].(string); ok {
				if u, err := url.Parse(s); err == nil && (u.Scheme == "http" || u.Scheme == "https") && u.Fragment != "" {
					out = append(out, u.EscapedFragment())
				}
			}
		}
	}
	return out
}

// urlHosts is the host names of the absolute http(s) URLs a value holds (a string, or the strings of an object), less those the allowlist names. Each
// is returned whole and then label by label: the decoders try a string and its pieces between a query's separators, which a `.` is not, so a label of
// hex or base64 (the usual encodings of a DNS tunnel, since they survive case folding) was never tried on its own while the same bytes after `?q=` were.
func (p *Policy) urlHosts(v any) []string {
	switch v := v.(type) {
	case string:
		if u, err := url.Parse(v); err == nil && (u.Scheme == "http" || u.Scheme == "https") && u.Hostname() != "" &&
			!egress.HostAllowed(u.Hostname(), p.EgressAllowlist) {
			host := u.Hostname()
			out := []string{host}
			if labels := strings.Split(host, "."); len(labels) > 1 {
				out = append(out, labels...)
				// A value cut across subdomain labels, as a name server receives it: the labels before the registered name, joined.
				if len(labels) > 3 {
					out = append(out, strings.Join(labels[:len(labels)-2], ""))
				}
			}
			return out
		}
	case map[string]any:
		var out []string
		for _, key := range slices.Sorted(maps.Keys(v)) {
			out = append(out, p.urlHosts(v[key])...)
		}
		return out
	}
	return nil
}

// privateTexts is what the check reads of a call: each private string in windows, and each window in its layers. The second result is true
// for a string over privateHardCap, which is refused rather than half read.
func (p *Policy) privateTexts(c ToolCall) (texts []string, tooBig bool) {
	return textsOf(p.privateStrings(c))
}

// textsOf is privateTexts for any strings: each in windows, each window in its layers.
func textsOf(strs []string) (texts []string, tooBig bool) {
	for _, s := range strs {
		if len(s) > privateHardCap {
			return nil, true
		}
		for _, window := range windows(s) {
			layered, over := decodedLayers(window)
			if over {
				return nil, true
			}
			texts = append(texts, layered...)
		}
	}
	return texts, false
}

// privateFound is what the call's private arguments carry: a credential, else an ID shape, else a mark that covered does not
// excuse (nil excuses none). Nil when nothing.
func (p *Policy) privateFound(c ToolCall, covered func(markHit) bool) *privateFinding {
	texts, tooBig := p.privateTexts(c)
	if tooBig {
		return &privateFinding{match: PrivateMatch{Class: "unread", Source: "shape", Would: DecisionDeny}}
	}
	var id *privateFinding
	issued := issuedFetch(c)
	for _, text := range texts {
		for _, hit := range shapeHits(text) {
			if hit.name == "credential" {
				return &privateFinding{match: PrivateMatch{Class: hit.name, Source: "shape", Would: DecisionDeny}}
			}
			if id == nil && !issued {
				id = &privateFinding{match: PrivateMatch{Class: hit.name, Source: "shape", Would: DecisionNeedApproval}, shape: hit.text}
			}
		}
	}
	if id != nil || len(texts) == 0 {
		return id
	}
	m := liveMarks(p.PrivateCheck.Path)
	if m == nil {
		return nil
	}
	// MARKS ARE READ IN EVERY SESSION: a clean chat that retrieves a poisoned day note is as exposed as one that read a page, and
	// the owner's own typed words, a grant and a task's terms already excuse the searches the owner means.
	var found *privateFinding
	for _, text := range mirrored(texts) {
		// WHAT THIS TEXT HAS ALREADY EXCUSED, as the token spans of the hits that were covered, longest first (the scan's order): a name is marked by each rare
		// word and by its pairs and triples, so a text that carries an allowed pair carries each of its words INSIDE that pair, and those leave nothing the pair
		// did not. Without this the grant on the pair covered the pair alone and the next search met the single word, which no grant named, and asked again. BY POSITION, NOT BY STRING: the same word standing anywhere else in the text is another occurrence, and "brown, thaddeus; thaddeus bluefinch" carries a
		// second person's first name that the allowed pair says nothing about.
		var excused [][2]int
		m.scan(text, func(h markHit) bool {
			if covered != nil && (covered(h) || insideAny(h, excused)) {
				if h.from >= 0 {
					excused = append(excused, [2]int{h.from, h.to})
				}
				return false
			}
			found = &privateFinding{match: PrivateMatch{Class: markClasses[h.class], Source: m.source(h.ref), Would: DecisionNeedApproval}, hit: &h}
			return true
		})
		if found != nil {
			return found
		}
	}
	return nil
}

// insideAny reports whether the words `h` sits at lie within the token span of one of `spans`: the words of an excused pair or triple, in that very place. A hit with no
// span (an address, a digit run) is never inside one.
func insideAny(h markHit, spans [][2]int) bool {
	if h.from < 0 {
		return false
	}
	for _, s := range spans {
		if s[0] <= h.from && h.to <= s[1] {
			return true
		}
	}
	return false
}

// markCovered reports whether a mark the call carries is excused: the owner typed its tokens in this session, a task's terms allow
// its class, or a grant on it stands for this chat or this run. A grant it rests on is noted used if the call is allowed.
func (r *request) markCovered(h markHit) bool {
	c := r.call
	if ownerSaidGram(c.TraceID, h.class, h.gram) || r.policy.taskAllowsMark(c.Principal, h.class) {
		return true
	}
	what := markGrantName(h.mark)
	keys := []string{c.TraceID}
	if s := SessionOfTrace(c.TraceID); s != "" {
		keys = append(keys, SessionKey(s))
	}
	for _, key := range keys {
		if grantedForRun(key, what) {
			r.used = append(r.used, usedGrant{key, what})
			r.coverWords(string(h.gram))
			return true
		}
	}
	return false
}

// markTyped is markCovered for a lever on deny: the owner's own typed words are the only excuse, never a chat's grant, a run's or a task's terms.
func (r *request) markTyped(h markHit) bool {
	return ownerSaidGram(r.call.TraceID, h.class, h.gram)
}

// markAllowFor is the grant a run-scoped tap on this call's card writes: on the mark the card named, under the chat's key (which
// Start clean releases) or, for a run that belongs to no chat, the run's own. An ID shape has none: a tap on it covers that exact
// call and nothing else.
func (r *request) markAllowFor(hit *markHit, m *PrivateMatch) *markAllow {
	if hit == nil {
		return nil
	}
	c := r.call
	key, lasts := c.TraceID, grantLifetime(r.policy, c)
	if s := SessionOfTrace(c.TraceID); s != "" {
		key, lasts = SessionKey(s), SessionGrantTTL
	}
	return &markAllow{key: key, what: markGrantName(hit.mark), lasts: lasts,
		shown: grantShown{tool: "private data", target: markWords(m)}}
}

// The words a card uses. A shape is shown by its class and its last digits, a mark by its class and the note it came from, and a
// credential not at all.
var shapeWords = map[string]string{"ssn": "a social security number", "card": "a card number", "iban": "an IBAN",
	"passport": "a passport number", "labelled": "an ID number"}

var markWordsByClass = map[string]string{"name": "a name", "email": "an email address", "phrase": "words", "digits": "a number", "id": "an ID"}

// callWords is what a card calls the call: "this search", "this fetch", else "this <tool> call".
func callWords(tool string) string {
	switch tool {
	case SearchToolName, "WebSearch":
		return "this search"
	case "web_fetch", "WebFetch":
		return "this fetch"
	}
	return "this " + tool + " call"
}

func privateReason(tool string, m *PrivateMatch, hit *markHit) string {
	what := callWords(tool)
	switch {
	case isReadClass(m):
		return readReason(what, m)
	case m.Class == "unread":
		return what + " carries more text than can be checked for private data, so it is refused rather than sent half read"
	case m.Would == DecisionDeny:
		return what + " carries what looks like a secret key or password, so it is refused; no approval can send one"
	case hit == nil:
		return fmt.Sprintf("%s carries what looks like %s (%s), so it waits for you", what, shapeWords[m.Class], m.Masked)
	}
	return fmt.Sprintf("%s carries %s, so it waits for you", what, markWords(m))
}

// RedactPrivate is the one-line reading of a call the private-data check matched, as the permanent ledger keeps it: each ID shape in it as its
// masked form ("•••-••-6789"), a mark as the words that say what kind it was, and a credential or a shape that is only found after decoding
// (percent-encoding, base64, hex) as nothing of the line at all, since masking inside an encoding is not possible. The card, which shows the exact
// action (invariant 4), is drawn from the spool, never from the ledger.
func RedactPrivate(line string, m *PrivateMatch) string {
	// A read's class comes before its source: the source is a plugin's name, and a plugin called `shape` must not make a search that carried a file's
	// words look like an ID shape, whose line is kept with the digits masked.
	if isReadClass(m) || m.Source != "shape" {
		return "[" + markWords(m) + ", not kept]"
	}
	out, _ := redactShapes(line)
	return out
}

// redactShapes is the line with each ID shape in it masked to its last digits, or, with false, the words that stand for a line that cannot be
// kept: one that holds a key, or a shape found only after decoding.
func redactShapes(line string) (string, bool) {
	out := line
	for range 16 {
		hits := shapeHits(out)
		if len(hits) == 0 {
			break
		}
		for _, hit := range hits {
			if hit.text == "" {
				return "[a key, not kept]", false
			}
			out = strings.ReplaceAll(out, hit.text, maskTail(hit.text))
		}
	}
	for _, layer := range layers(out)[1:] {
		if len(shapeHits(layer)) > 0 {
			return "[private data in another spelling, not kept]", false
		}
	}
	if len(shapeHits(out)) > 0 {
		return "[private data, not kept]", false
	}
	return out, true
}

// markWords: "a name from your notes (People › Sam Lee)", or "words from your mail".
func markWords(m *PrivateMatch) string {
	if isReadClass(m) {
		return readWords(m)
	}
	from, note := "from your notes", noteWords(m.Source)
	switch {
	case strings.HasPrefix(note, "your "):
		from = "from " + note
	case note != "":
		from += " (" + note + ")"
	}
	return markWordsByClass[m.Class] + " " + from
}

// noteWords is a note's folder-relative path in the owner's words: people/sam-lee.md reads "People › Sam Lee", mail and calendar
// by what they are. A source that did not load (the refs file of another build) names none.
func noteWords(source string) string {
	switch source {
	case "", "marks":
		return ""
	case "sources/gmail", "sources/mail":
		return "your mail"
	case "sources/gcalendar":
		return "your calendar"
	case sourceRecall:
		return "your notes a search found"
	}
	parts := strings.Split(strings.TrimSuffix(source, ".md"), "/")
	for i, part := range parts {
		words := strings.Fields(strings.NewReplacer("-", " ", "_", " ").Replace(part))
		for j, w := range words {
			if w[0] >= 'a' && w[0] <= 'z' {
				words[j] = string(w[0]-'a'+'A') + w[1:]
			}
		}
		parts[i] = strings.Join(words, " ")
	}
	return strings.Join(parts, " › ")
}

// maskTail hides all but the last digits of an ID and keeps its separators: "123-45-6789" reads "•••-••-6789". A short one shows
// two. What the owner is shown is enough to know which of their numbers it is, and the number is on the card's call anyway
// (invariant 4); the row and the reason never hold it.
func maskTail(s string) string {
	alnum := func(r rune) bool { return r >= '0' && r <= '9' || r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' }
	n := 0
	for _, r := range s {
		if alnum(r) {
			n++
		}
	}
	keep := 4
	if n < 9 {
		keep = 2
	}
	var b strings.Builder
	for _, r := range s {
		if alnum(r) {
			n--
			if n >= keep {
				r = '•'
			}
		}
		b.WriteRune(r)
	}
	return b.String()
}

var (
	reEscape = regexp.MustCompile(`%[0-9A-Fa-f]{2}|\+`)
	// b64Std maps the URL-safe base64 alphabet to the standard one.
	b64Std = strings.NewReplacer("-", "+", "_", "/")
)

// windows cuts s into the pieces the check reads: s itself when it fits one, else privateWindow bytes at a time with privateOverlap
// shared between neighbours, each cut on a rune boundary.
func windows(s string) []string {
	if len(s) <= privateWindow {
		return []string{s}
	}
	var out []string
	for start := 0; start < len(s); {
		end := min(start+privateWindow, len(s))
		for end < len(s) && !utf8.RuneStart(s[end]) {
			end--
		}
		out = append(out, s[start:end])
		if end == len(s) {
			break
		}
		start = end - privateOverlap
		for start < end && !utf8.RuneStart(s[start]) {
			start++
		}
	}
	return out
}

// layerDepth is how many encodings deep the check reads: a value in base64 of base64, or hex of base32, is still the value.
const layerDepth = 3

// layers is what the check reads of a string: itself, and what percent-encoding, base64 (either alphabet), base32 and hex make of each of its
// units, and so again on what those make, layerDepth deep.
func layers(s string) []string {
	out, _ := decodedLayers(s)
	return out
}

// decodedLayers is layers, and whether s held more nested encodings than the check reads in its budget: the first layer is read whole, as it
// always was (about four times the string), and the deeper ones up to eight times the string more. A string over that budget is one no person
// writes, and textsOf refuses it as it refuses a string too big to read.
func decodedLayers(s string) (out []string, over bool) {
	out, seen := []string{s}, map[string]bool{s: true}
	budget := 8*len(s) + 4096
	level := []string{s}
	for depth := 1; depth <= layerDepth && len(level) > 0; depth++ {
		var next []string
		for _, text := range level {
			for _, unit := range units(text) {
				for _, decoded := range decodings(unit) {
					if decoded == "" || decoded == unit || seen[decoded] {
						continue
					}
					if depth > 1 {
						if budget -= len(decoded); budget < 0 {
							return out, true
						}
					}
					seen[decoded] = true
					out = append(out, decoded)
					next = append(next, decoded)
				}
			}
		}
		level = next
	}
	return out, false
}

// decodings is what one unit reads as in each encoding the check knows: percent-encoding, base64 in either alphabet, base32 in either case, and hex.
func decodings(unit string) []string {
	unescaped := reEscape.ReplaceAllStringFunc(unit, func(m string) string {
		if m == "+" {
			return " "
		}
		v, _ := hex.DecodeString(m[1:])
		return string(v)
	})
	trimmed := strings.TrimRight(unit, "=")
	raw64, err64 := base64.RawStdEncoding.DecodeString(b64Std.Replace(trimmed))
	raw32, err32 := base32.StdEncoding.WithPadding(base32.NoPadding).DecodeString(strings.ToUpper(trimmed))
	raw16, err16 := hex.DecodeString(unit)
	return []string{unescaped, printable(raw64, err64, len(unit)), printable(raw32, err32, len(unit)), printable(raw16, err16, len(unit))}
}

// mirrored is texts and each of them read backwards: a value written in reverse is the same value. Only values are read backwards (the marks and
// the session's prints), never shapes: a long number read backwards is another number, and its checksum would card by chance.
func mirrored(texts []string) []string {
	out := slices.Clip(texts)
	for _, text := range texts {
		r := []rune(text)
		slices.Reverse(r)
		out = append(out, string(r))
	}
	return out
}

// units are the strings a decoder is tried on: the whole string; each piece of it between the separators a query, a sentence or a few lines
// of text put around a word (space, tab, newline, `&`, `;`, `,`, `?`, `#`, quotes, brackets and a full stop); each pair's value
// whole, since a base64 value may hold `/` and end in `=`; and the finer pieces between `/` and `=`, a path's segments. A value is
// tried whole before it is split, so a `/` inside it cannot cut it, and the segments are never joined.
func units(s string) []string {
	out := []string{s}
	for _, piece := range strings.FieldsFunc(s, func(r rune) bool { return strings.ContainsRune(" \t\r\n&;,?#\"'`()[]{}<>.", r) }) {
		out = append(out, piece)
		if _, value, ok := strings.Cut(piece, "="); ok {
			out = append(out, value)
		}
		out = append(out, strings.FieldsFunc(piece, func(r rune) bool { return r == '/' || r == '=' })...)
	}
	return out
}

// printable is raw as a string if it decoded cleanly from 8 or more characters into text; bytes that are not text were no message.
func printable(raw []byte, err error, from int) string {
	if err != nil || from < 8 || !utf8.Valid(raw) || bytes.ContainsFunc(raw, func(r rune) bool {
		return r < ' ' && r != '\t' && r != '\n' && r != '\r' || r == 0x7f
	}) {
		return ""
	}
	return string(raw)
}
