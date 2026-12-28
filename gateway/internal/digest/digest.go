// Package digest renders the part of a tool call a HUMAN needs in order to decide.
//
// Not a hash and not a summary: it is the sentence that appears on an approval card, and
// the same bytes the gateway re-computes to check that a resumed run is about to do the
// thing somebody actually saw. Secrets are redacted and the result is length-bounded,
// because an approval nobody can read is an approval nobody gave.
package digest

import (
	"regexp"
	"strings"
)

// maxDigestLen bounds what reaches the audit log. Long enough to show a real command,
// short enough that the log cannot become a copy of the user's content.
const maxDigestLen = 240

// Of renders the part of a tool call a *human* needs in order to decide
// whether to approve it: the command, the URL, the path.
//
// This project set the rule that tool_input is never logged, because it can carry the user's
// private content, and that rule was right for the general case. It also produced a
// specific hole: on the Claude path the arguments were then recorded nowhere at all, so
// `openassist approve` could only tell you the tool NAME. You were asked to approve "Bash",
// not "rm -rf ~/notes". A one-tap approval that hides what it is approving is a rubber
// stamp, and the gateway is the only component that sees those arguments.
//
// So the rule is narrowed rather than dropped, on three axes:
//
//  1. it is produced ONLY for need_approval decisions — the ones where a human is
//     about to be shown something. Allowed and denied calls log no input at all;
//  2. it is truncated to maxDigestLen;
//  3. secret-shaped substrings are redacted before it is written.
//
// What it is NOT: a security control. Redaction is best-effort on a hostile input, and
// a caller determined to smuggle a secret through it can. It exists so the person
// tapping approve can see what they are approving.
func Of(tool string, input map[string]any) string {
	if len(input) == 0 {
		return ""
	}
	// WHICH argument is salient, and how a send is composed from its three, both live in
	// `pick` — shared with `Action` in action.go, so the line in the log and the block on
	// the approval card can never end up being about different arguments of the same call.
	// What is local to this function is the BOUND and the flattening: a log line has to be
	// one line and has to stay short, and the card has neither constraint.
	// The names pick used are the card's business, not this line's: the log renders one
	// bounded line and never grows a second field.
	return Bound(Render(tool, input))
}

// Render is the audit line before its bound: flattened to one line and with the secrets it can recognise redacted. A caller that must
// redact something else, the audit row masking an ID, does it on this and cuts last with Bound; one that redacts after the cut misses what the
// cut split.
func Render(tool string, input map[string]any) string {
	if len(input) == 0 {
		return ""
	}
	rendered, _ := pick(tool, input)
	return redactSecrets(collapse(rendered))
}

// Bound is a rendered line cut to the audit line's bound.
func Bound(line string) string { return Truncate(line, maxDigestLen) }

// collapse flattens whitespace so a multi-line heredoc becomes one readable line.
func collapse(s string) string {
	return strings.Join(strings.Fields(s), " ")
}

const ellipsis = "…"

// Truncate bounds the FINAL byte length, ellipsis included — a bound that the marker
// itself can push you over is not a bound.
func Truncate(s string, n int) string {
	if len(s) <= n {
		return s
	}
	// Cut on a rune boundary: a digest is written into JSON and half a multi-byte
	// character would produce a replacement char in the UI for no reason.
	cut := n - len(ellipsis)
	for cut > 0 && !isRuneStart(s[cut]) {
		cut--
	}
	return s[:cut] + ellipsis
}

func isRuneStart(b byte) bool { return b&0xC0 != 0x80 }

var (
	// Provider-style keys, which announce themselves.
	reAPIKey = regexp.MustCompile(`\b(sk|pk|ghp|gho|xox[abps])[-_][A-Za-z0-9_-]{16,}`)
	// KEY=value / TOKEN: value assignments, however they are spelled.
	reAssignment = regexp.MustCompile(`(?i)\b([A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Z0-9_]*)\s*[:=]\s*("[^"]*"|'[^']*'|\S+)`)
	// Authorization headers.
	reBearer = regexp.MustCompile(`(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{12,}`)
	// A long opaque blob with no path separators and mixed case+digits: the shape of
	// a token that arrived without a label.
	reOpaque = regexp.MustCompile(`\b[A-Za-z0-9+/_=-]{32,}\b`)
	// A run that holds a slash: a path, a URL's route, or base64 that happens to hold one. Judged per segment (redactSegments).
	reSlashRun = regexp.MustCompile(`[A-Za-z0-9+_=-]*(?:/[A-Za-z0-9+_=-]*)+`)
	// An AWS access key id: upper case and digits only, so looksOpaque never sees it.
	reAWSKeyID = regexp.MustCompile(`\b(?:AKIA|ASIA)[0-9A-Z]{16}\b`)
)

// redactSecrets replaces credential-shaped substrings with a marker.
func redactSecrets(s string) string {
	s = reAPIKey.ReplaceAllString(s, "«redacted»")
	s = reAWSKeyID.ReplaceAllString(s, "«redacted»")
	s = reAssignment.ReplaceAllString(s, "$1=«redacted»")
	s = reBearer.ReplaceAllString(s, "$1 «redacted»")
	// A RUN WITH A SLASH IS JUDGED SEGMENT BY SEGMENT, before the whole-token rule below. That rule's class holds `/` because
	// base64 does, so a path of ordinary names (`/mnt/Documents/Notes2024/Q3Report/summary.md`) matched whole as one opaque
	// blob and a file write's card read "/«redacted».md". Each segment that is a token by itself is replaced
	// alone; the rest of the path stays. So a reset link keeps its host and route and loses the token, and
	// `/var/run/secrets/<token>` keeps the directory and loses the file.
	s = redactSlashRuns(s)
	s = reOpaque.ReplaceAllStringFunc(s, func(tok string) string {
		if strings.Contains(tok, "/") {
			return tok // judged per segment above
		}
		if looksOpaque(tok) {
			return "«redacted»"
		}
		return tok
	})
	return s
}

// redactSlashRuns judges each run that holds a slash. A run ANCHORED AS A PATH (it starts with `/`, or follows `~`, `.` or
// `:` as in `~/`, `./`, `C:/` and a URL's host) is judged per segment. Any other run (`key/<token>`, base64 that holds a
// slash, AWS's documented example secret) is first held to the whole-token rule, exactly as before, and only a run that rule
// leaves is judged per segment: a slash never shows what the rule without it would hide.
func redactSlashRuns(s string) string {
	var out strings.Builder
	last := 0
	for _, at := range reSlashRun.FindAllStringIndex(s, -1) {
		run := s[at[0]:at[1]]
		out.WriteString(s[last:at[0]])
		last = at[1]
		anchored := strings.HasPrefix(run, "/") || (at[0] > 0 && strings.ContainsRune("~.:", rune(s[at[0]-1]))) || continuesPath(s[:at[0]])
		if !anchored && len(run) >= 32 && looksOpaque(run) {
			out.WriteString("«redacted»")
			continue
		}
		out.WriteString(redactSegments(run))
	}
	out.WriteString(s[last:])
	return out.String()
}

// continuesPath reports whether the run that starts after `before` goes on a path that holds a space (`/Users/owner/Camera Roll/…`):
// the word before the space holds a slash.
func continuesPath(before string) bool {
	if !strings.HasSuffix(before, " ") {
		return false
	}
	word := strings.TrimRight(before, " ")
	if i := strings.LastIndexAny(word, " \t\n"); i >= 0 {
		word = word[i+1:]
	}
	return strings.Contains(word, "/")
}

// redactSegments replaces, in a run that holds a slash, the segments that are a credential. A segment that is a token on its
// own goes (tokenSegment). So does a stretch of neighbouring segments that, read together, is not words (notWords): base64 cut
// by its own slashes leaves pieces that are each short, or each happen to read like a word, and only read together do they show
// what they are. A stretch holds a token or base64's `+` or `=` (seeded), and starts and ends on a segment of two kinds of
// character or more, so the plain words around a token (`confirm`, `today`, `2026`) stay, and so does a run of names.
func redactSegments(run string) string {
	segs := strings.Split(run, "/")
	hide := make([]bool, len(segs))
	seed := false
	for i, seg := range segs {
		hide[i] = tokenSegment(seg)
		seed = seed || hide[i]
	}
	for i, seg := range segs {
		// No name holds base64's `+` or `=`, so beside a token such a segment is more of it.
		if seed && strings.ContainsAny(seg, "+=") {
			hide[i] = true
		}
	}
	// A stretch of segments none of which is a plain name, read together: a secret cut by its own slashes into pieces too
	// short, or too word-like by chance, to judge alone. It goes when it reads as no words and is long enough to judge (12 letters
	// beside a token or base64's `+` or `=`, else 24). The plain names around it (`confirm`, `Documents`) are never in it.
	for start := 0; start < len(segs); {
		end := start
		// An empty segment (`//`, which base64 holds) does not end a stretch.
		for end < len(segs) && (segs[end] == "" && end > start || segs[end] != "" && !plainName(segs[end])) {
			end++
		}
		if end > start {
			joined := strings.Join(segs[start:end], "")
			floor := 24
			if seeded(segs[start:end], hide[start:end]) {
				floor = 12
			}
			if letters, kinds := shape(joined); letters >= floor && kinds >= 2 && notWords(joined, letters) {
				for i := start; i < end; i++ {
					hide[i] = true
				}
			}
		}
		start = end + 1
	}
	for i := range segs {
		if hide[i] {
			segs[i] = "«redacted»"
		}
	}
	return strings.Join(segs, "/")
}

// plainName is a segment of one kind of character (`confirm`, `2026`) or one that reads as words through and through
// (`Documents`, `TimeMachine2024`, `Proposal_v5_FINAL1`).
func plainName(seg string) bool {
	letters, kinds := shape(seg)
	return kinds < 2 || (wordCover(seg)*10 >= letters*8 && switches(seg)*5 < letters*2)
}

// seeded is whether a stretch holds something no name does: a segment that is a token on its own, or base64's `+` or `=`.
// Without one, a stretch of names that happens to read badly together (`MyBook4TB/Fig2b_ResultsV4`) is left alone.
func seeded(segs []string, token []bool) bool {
	for i, seg := range segs {
		if token[i] || strings.ContainsAny(seg, "+=") {
			return true
		}
	}
	return false
}

// shape is how many letters and digits a segment has, and of how many kinds (capitals, small letters, digits).
func shape(seg string) (letters, kinds int) {
	var seen [3]bool
	for i := 0; i < len(seg); i++ {
		switch charKind(seg[i]) {
		case 'U':
			seen[0] = true
		case 'L':
			seen[1] = true
		case 'D':
			seen[2] = true
		default:
			continue
		}
		letters++
	}
	for _, on := range seen {
		if on {
			kinds++
		}
	}
	return letters, kinds
}

// tokenSegment is a path segment that is a credential and not a name. Three shapes, each tested in path_target_test.go:
//   - the whole-token rule (reOpaque, looksOpaque) applied to the segment alone, so nothing the old rule hid is shown;
//   - a run of hex of 16 or more (a hex key, a signature), which carries no upper/lower mix for looksOpaque to see;
//   - 12 or more letters and digits of two kinds or more that are not words (notWords). A name is made of words, numbers and
//     acronyms (`Notes2024`, `EmployerW2Copy2020`, `IMG_4821`); random base64 or an API token is not. This is what hides a
//     24-character token after a URL or a path, which is shorter than the whole-token rule asks.
func tokenSegment(seg string) bool {
	if len(seg) >= 32 && looksOpaque(seg) {
		return true
	}
	var hex, letters, kinds int
	var upper, lower, digit bool
	for i := 0; i < len(seg); i++ {
		c := seg[i]
		switch kind := charKind(c); kind {
		case 'U':
			upper = true
		case 'L':
			lower = true
		case 'D':
			digit = true
		default:
			continue
		}
		letters++
		if (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F') {
			hex++
		}
	}
	for _, on := range []bool{upper, lower, digit} {
		if on {
			kinds++
		}
	}
	if hex == letters && letters >= 16 && digit && (upper || lower) {
		return true
	}
	return letters >= 12 && kinds >= 2 && notWords(seg, letters)
}

// notWords is the test both segment rules share: less than 60% of the letters and digits read as words (wordCover), or less
// than 80% do and the kind of character changes at two in five of them or more (switches), which a name of words and numbers
// (`MyThesisDraft2024`, `EmployerW2Copy2020`) never does and random base64 nearly always does.
func notWords(seg string, letters int) bool {
	cover := wordCover(seg)
	return cover*10 < letters*6 || (cover*10 < letters*8 && switches(seg)*5 >= letters*2)
}

// switches counts the places where a capital, a small letter or a digit follows a character of another of the three kinds.
func switches(seg string) int {
	n := 0
	var prev byte
	for i := 0; i < len(seg); i++ {
		kind := charKind(seg[i])
		if kind != 0 && prev != 0 && kind != prev {
			n++
		}
		prev = kind
	}
	return n
}

// wordCover is how many of a segment's letters and digits belong to something a person writes: a word (`report`, `Report`),
// an acronym of three to five capitals (`IMG`, `FINAL`), a number of two digits or more (`2024`) or a lone digit after a word or a
// lone capital (`Fig3`, `V2`). A word is three letters or more, a capital included (`Sam`, `report`), and has a vowel; a longer run
// of capitals is not an acronym. THE COST of the lone digit, over 20,000 random segments of 14 to 24 letters and digits: 0.3 to 0.5 in
// 100 more are shown (95.5% to 98.9% are hidden); the 32-character whole-token rule is untouched.
func wordCover(seg string) int {
	type run struct {
		kind  byte
		at, n int
	}
	var runs []run
	for i := 0; i < len(seg); i++ {
		kind := charKind(seg[i])
		if len(runs) > 0 && runs[len(runs)-1].kind == kind {
			runs[len(runs)-1].n++
		} else {
			runs = append(runs, run{kind, i, 1})
		}
	}
	covered := 0
	words := make([]bool, len(runs))
	for i, r := range runs {
		switch r.kind {
		case 'L':
			capital := i > 0 && runs[i-1].kind == 'U'
			if (r.n >= 3 || (capital && r.n >= 2)) && vowel(seg[r.at:r.at+r.n]) {
				words[i] = true
				covered += r.n
				if capital {
					covered++ // the capital that starts the word
				}
			}
		case 'U':
			n := r.n
			if i+1 < len(runs) && runs[i+1].kind == 'L' {
				n-- // the last capital starts the word after it
			}
			if n >= 3 && n <= 5 {
				covered += n
			}
		case 'D':
			// A lone digit numbers the word or the capital before it (`Fig3`, `V2`, `W2`) as a name's parts do; a random one rarely follows
			// either (`Fig3b_ResultsV2` was hidden).
			if r.n >= 2 || i > 0 && (words[i-1] || runs[i-1].kind == 'U' && runs[i-1].n == 1) {
				covered += r.n
			}
		}
	}
	return covered
}

// vowel reports whether a run of small letters has a vowel, as a word does and most random runs do not.
func vowel(s string) bool { return strings.ContainsAny(s, "aeiou") }

func charKind(c byte) byte {
	switch {
	case c >= 'A' && c <= 'Z':
		return 'U'
	case c >= 'a' && c <= 'z':
		return 'L'
	case c >= '0' && c <= '9':
		return 'D'
	}
	return 0
}

// HasSecretShape reports whether s contains a credential-shaped substring — the same test
// `redactSecrets` applies before a digest is rendered, exposed as a yes/no for a caller that
// needs the verdict rather than the redacted text (a fetch URL path segment, judged
// against the same shape a body argument already is).
func HasSecretShape(s string) bool {
	return redactSecrets(s) != s
}

// looksOpaque distinguishes a credential from an ordinary long word. A 40-character
// English identifier (`some_extremely_long_function_name_here`) is not a secret; a
// 40-character mixed-case-and-digits blob probably is. Being wrong here is cheap in one
// direction (an over-redacted digest is still readable) and expensive in the other.
func looksOpaque(tok string) bool {
	var upper, lower, digit int
	for _, r := range tok {
		switch {
		case r >= 'A' && r <= 'Z':
			upper++
		case r >= 'a' && r <= 'z':
			lower++
		case r >= '0' && r <= '9':
			digit++
		}
	}
	return digit > 0 && upper > 0 && lower > 0
}
