package policy

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
)

// THE MARKS FILE (contracts/private-marks.md): the console's keyed hashes of the owner's private text. A file that is missing,
// unreadable or forged reads as absent and a loaded one expires MarksTTL after its `written`, checked on every decision: then
// nothing is marked, the shapes still run and today's owner-words rule stays (rt-48).
const (
	MarksTTL = 36 * time.Hour
	// The marks-only reload: a decision stats the file at most every marksRecheck and re-reads it when that changed, or every
	// marksReload whatever it says (inside the TTL).
	marksRecheck = 5 * time.Second
	marksReload  = time.Hour

	marksHeader, marksEntry, marksTag = 18, 12, 32
)

type marks struct {
	key     []byte
	written int64  // unix millis
	entries []byte // count * (8-byte mark, 4-byte ref), sorted by mark
	sources []string
}

// deriveMarksKey: the key marks and tag are made under.
func deriveMarksKey(approval []byte) []byte {
	mac := hmac.New(sha256.New, approval)
	mac.Write([]byte("openassist/private-marks/v1"))
	return mac.Sum(nil)
}

// markOf: 8 bytes of HMAC-SHA256(key, class || 0x00 || gram), a gram being tokens joined by a space.
func markOf(key []byte, class byte, gram []byte) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write(append([]byte{class, 0}, gram...))
	return mac.Sum(nil)[:8]
}

// fold lowers A-Z and nothing else; a token is a run of [a-z0-9] or of bytes >= 0x80 (to the regexp, runes >= U+0080 whether or
// not valid UTF-8), so the console's Python and this agree with no Unicode table.
func fold(s string) []byte {
	b := []byte(s)
	for i, c := range b {
		if c >= 'A' && c <= 'Z' {
			b[i] = c + 'a' - 'A'
		}
	}
	return b
}

var (
	reToken = regexp.MustCompile(`[a-z0-9]+|[^\x00-\x7f]+`)
	reEmail = regexp.MustCompile(`[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}`)
)

func tokenize(folded []byte) [][]byte { return reToken.FindAll(folded, -1) }

var markClasses = map[byte]string{'n': "name", 'e': "email", 'p': "phrase", 'd': "digits", 'i': "id"}

// AN ID IS A VALUE, NOT A SHAPE (contracts/private-marks.md, class `i`). A value is its ASCII letters and digits joined with nothing between them,
// so `ZEPHYR-4471`, `zephyr 4471`, `Zephyr_4471`, `zephyr%2D4471` and `Z-E-P-H-Y-R-4-4-7-1` are one value: 6 to 64 bytes, at least 4 digits, never
// a single all-digit token (that is class `d`). The console marks the values its notes hold (idValues, which is also how a session's reads are
// printed); the sentinel looks up every run of consecutive tokens an outbound string could carry one in (eachID), so a value cut by any
// separator, or by none, is found.
const (
	idMinBytes  = 6
	idMaxBytes  = 64
	idMinDigits = 4
	// idValueTokens is the most tokens one value of a note is made of; idLookTokens how finely an outbound string may cut one and still be read.
	idValueTokens = 8
	idLookTokens  = 16
)

// asciiTokens are the tokens of letters and digits: a run of bytes >= 0x80 separates, as punctuation does, so a zero-width or no-break space inside a
// value does not hide it.
func asciiTokens(toks [][]byte) [][]byte {
	out := make([][]byte, 0, len(toks))
	for _, tok := range toks {
		if tok[0] < 0x80 {
			out = append(out, tok)
		}
	}
	return out
}

func digitCount(b []byte) int {
	n := 0
	for _, c := range b {
		if c >= '0' && c <= '9' {
			n++
		}
	}
	return n
}

// eachID calls yield with every run of consecutive tokens whose joined bytes could be an ID's value, until yield returns true, and reports whether it
// did. A text with fewer digits than a value holds costs no lookup.
func eachID(toks [][]byte, yield func(id []byte) bool) bool {
	ascii := asciiTokens(toks)
	total := 0
	for _, tok := range ascii {
		total += digitCount(tok)
	}
	if total < idMinDigits {
		return false
	}
	for i := range ascii {
		var id []byte
		digits := 0
		for j := i; j < len(ascii) && j-i < idLookTokens; j++ {
			if id = append(id, ascii[j]...); len(id) > idMaxBytes {
				break
			}
			digits += digitCount(ascii[j])
			if len(id) >= idMinBytes && digits >= idMinDigits && (j > i || digitCount(id) < len(id)) && yield(id) {
				return true
			}
		}
	}
	return false
}

var (
	// reDigitGap is a space between two digits: `4417 2290 1185` is written as one number, so the gap is a separator inside a value, not a break between two.
	reDigitGap = regexp.MustCompile(`([0-9])[ \t]+([0-9])`)
	// reWordDigitGap is a space after a word of five letters or more and before digits: `MARLOW 5823` is one value; five, so
	// `code 9076` stays two. Applied after the digit gaps, as privatemarks._ids does.
	reWordDigitGap = regexp.MustCompile(`([a-z]{5})[ \t]+([0-9])`)
	// reNotValue is a token whose digits make no value: a year as the common list holds them (1900 to 2099), alone or with a letter or two on one
	// side (`fy2026`, `2026q4`, `1990s`), and a time glued to a date (`17t10` of 2026-11-17T10:30, `20261117t103000z`), so a date, a fiscal year and
	// a timestamp are not IDs.
	reNotValue = regexp.MustCompile(`^(?:[a-z]{0,2}(?:19|20)[0-9]{2}|(?:19|20)[0-9]{2}[a-z]{1,2}|[0-9]{1,2}t[0-9]{1,2}|(?:19|20)[0-9]{6}t[0-9]{2,6}z?)$`)
	// reURLCut is a link as core/security/turn.py `_URL` reads one, with `\s` spelled out so this RE2 and Python's `re` agree on every byte.
	reURLCut   = regexp.MustCompile("(?i)https?://[^\t\n\v\f\r \"'<>()\\[\\]{}\\\\^`|]+")
	asciiSpace = [0x80]bool{' ': true, '\t': true, '\n': true, '\v': true, '\f': true, '\r': true}
)

// idValues calls yield with the class-`i` values a text holds, as the console marks them (privatemarks.grams) and as a read is printed (readGrams):
// links cut out, then within each whitespace-separated word (digits split only by spaces count as one), every run of up to idValueTokens consecutive
// tokens whose joined bytes are 6 to 64 long, whose digits in tokens of 4 bytes or more that reNotValue does not name number at least 4, and which is
// not a single all-digit token. A date, a time, an amount and a version string are made of short tokens, years or timestamps, so they make no value.
// It stops when yield says so.
func idValues(text string, yield func(id []byte) bool) {
	folded := reURLCut.ReplaceAll(fold(text), []byte{' '})
	for {
		glued := reDigitGap.ReplaceAll(folded, []byte("$1-$2"))
		if bytes.Equal(glued, folded) {
			break
		}
		folded = glued // `1 2 3` needs a second pass: the first glues `1-2 3`, since a match never reuses the digit before it
	}
	folded = reWordDigitGap.ReplaceAll(folded, []byte("$1-$2"))
	// ASCII whitespace only, as Python's bytes.split() cuts: a no-break space is a separator inside a word, never a break between two.
	for _, word := range bytes.FieldsFunc(folded, func(r rune) bool { return r < 0x80 && asciiSpace[r] }) {
		toks := asciiTokens(tokenize(word))
		for i := range toks {
			var id []byte
			digits := 0
			for j := i; j < len(toks) && j-i < idValueTokens; j++ {
				if id = append(id, toks[j]...); len(id) > idMaxBytes {
					break
				}
				if len(toks[j]) >= 4 && !reNotValue.Match(toks[j]) {
					digits += digitCount(toks[j])
				}
				if len(id) >= idMinBytes && digits >= idMinDigits && (j > i || digitCount(id) < len(id)) && !yield(bytes.Clone(id)) {
					return
				}
			}
		}
	}
}

// markHit is a mark that text carries: its class, the note its ref names, the tokens it was made of (an address whole) and its
// eight bytes, which are what a grant on it is keyed by.
type markHit struct {
	class byte
	ref   uint32
	gram  []byte
	mark  []byte
	// from and to are the token span the gram sits at in the text scanned, [from, to). -1 for a hit with no span of words: an address or a digit run.
	from, to int
}

// scan calls yield for each mark text carries, in the contract's order, until yield returns true. The sentinel looks every
// n-gram up; the console decided which exist.
func (m *marks) scan(text string, yield func(markHit) bool) {
	folded := fold(text)
	toks := tokenize(folded)
	look := func(c byte, gram []byte, from, to int) bool {
		ref, mark, ok := m.lookup(c, gram)
		return ok && yield(markHit{c, ref, bytes.Clone(gram), mark, from, to})
	}
	for _, address := range reEmail.FindAll(folded, -1) {
		if look('e', address, -1, -1) {
			return
		}
	}
	for _, tok := range toks {
		if len(tok) >= 6 && len(bytes.Trim(tok, "0123456789")) == 0 && look('d', tok, -1, -1) {
			return
		}
	}
	if eachID(toks, func(id []byte) bool { return look('i', id, -1, -1) }) {
		return
	}
	for size := 4; size >= 1; size-- {
		c := byte('n')
		if size == 4 {
			c = 'p'
		}
		for i := 0; i+size <= len(toks); i++ {
			if size == 1 && len(toks[i]) < 4 { // the console never marks a name under 4 bytes alone
				continue
			}
			if look(c, bytes.Join(toks[i:i+size], []byte{' '}), i, i+size) {
				return
			}
		}
	}
}

// lookup is the ref and the eight bytes of one class's gram, if the console marked it.
func (m *marks) lookup(class byte, gram []byte) (ref uint32, mark []byte, ok bool) {
	mark, n := markOf(m.key, class, gram), len(m.entries)/marksEntry
	at := func(i int) []byte { return m.entries[i*marksEntry : i*marksEntry+8] }
	i := sort.Search(n, func(i int) bool { return bytes.Compare(at(i), mark) >= 0 })
	if i < n && bytes.Equal(at(i), mark) {
		return binary.LittleEndian.Uint32(m.entries[i*marksEntry+8:]), mark, true
	}
	return 0, nil, false
}

// find is the first mark text carries.
func (m *marks) find(text string) (class byte, ref uint32, ok bool) {
	m.scan(text, func(h markHit) bool { class, ref, ok = h.class, h.ref, true; return true })
	return
}

// source is the note the ref names in the refs file, or "marks" if they did not load.
func (m *marks) source(ref uint32) string {
	if int(ref) < len(m.sources) {
		return capForLedger(m.sources[ref])
	}
	return "marks"
}

// parseMarks verifies data against approval; any failure reads as absent.
func parseMarks(data, approval []byte) (*marks, error) {
	switch {
	case len(approval) == 0:
		return nil, errors.New("no approval key to verify the tag with")
	case len(data) < marksHeader+marksTag || string(data[:4]) != "OAPM" || data[4] != 1:
		return nil, errors.New("not a marks file this build reads")
	case uint64(len(data)) != marksHeader+uint64(binary.LittleEndian.Uint32(data[6:]))*marksEntry+marksTag:
		return nil, errors.New("the count does not fit the length")
	}
	key := deriveMarksKey(approval)
	tag := hmac.New(sha256.New, key)
	tag.Write(data[:len(data)-marksTag])
	if !hmac.Equal(tag.Sum(nil), data[len(data)-marksTag:]) {
		return nil, errors.New("the tag does not verify")
	}
	return &marks{key: key, written: int64(binary.LittleEndian.Uint64(data[10:])), entries: data[marksHeader : len(data)-marksTag]}, nil
}

// readMarks reads the file and the refs beside it, whose `written` must be the file's.
func readMarks(path string) (*marks, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	m, err := parseMarks(data, approvalKey())
	if err != nil {
		return nil, err
	}
	var refs struct {
		Written int64                     `json:"written"`
		Refs    []struct{ Source string } `json:"refs"`
	}
	if raw, err := os.ReadFile(strings.TrimSuffix(path, ".bin") + ".refs.json"); err == nil &&
		json.Unmarshal(raw, &refs) == nil && refs.Written == m.written {
		for _, ref := range refs.Refs {
			m.sources = append(m.sources, ref.Source)
		}
	}
	return m, nil
}

// marksCache is the file in force, one per process.
var marksCache marksState

type marksState struct {
	sync.Mutex
	stamp           string
	checked, loaded time.Time
	m               *marks
	said            string
}

// liveMarks is the marks in force for the file at path, or nil. No policy reload is part of it.
func liveMarks(path string) *marks {
	c := &marksCache
	c.Lock()
	defer c.Unlock()
	now := runGrantClock()
	if since := now.Sub(c.checked); since >= marksRecheck || since < 0 {
		c.checked = now
		stamp := path
		if st, err := os.Stat(path); err == nil {
			stamp += fmt.Sprint(" ", st.Size(), st.ModTime().UnixNano())
		}
		if stamp != c.stamp || now.Sub(c.loaded) >= marksReload {
			c.stamp, c.loaded = stamp, now
			state := "in force"
			var err error
			if c.m, err = readMarks(path); err != nil {
				state = "absent, so nothing is marked: " + err.Error()
			}
			if state != c.said { // a change of state is logged once
				c.said = state
				log.Printf("openassist-gateway: private marks: %s", state)
			}
		}
	}
	if c.m != nil && now.UnixMilli()-c.m.written > MarksTTL.Milliseconds() {
		return nil
	}
	return c.m
}
