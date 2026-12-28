package digest

import (
	"fmt"
	"regexp"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

// A CARD'S CHARACTERS SAY WHAT THEY ARE (rt-13).
//
// A value on a card is the call's own text, and the call is the model's, which a page or a mail can steer. Two kinds of character make a
// card read as one thing while the call does another: one that acts instead of printing (a right-to-left override reverses what the eye
// reads as the end of a name; a zero-width character hides a difference), and a letter that draws as another (a Cyrillic "a" in a host).
// Neither is removed: a character the card dropped would be one the call still carries. Each is written out as its escape (a backslash,
// `u` and four hex digits), so the owner sees that something is there and what it is.
//
//   - a character that is not graphic (a control, a format character, a separator), a space other than the ordinary one, and a character
//     that draws nothing (a variation selector, a Hangul filler, the grapheme joiner) is always escaped, except a newline and a tab;
//   - a HOST is an identifier, not prose: every non-ASCII character in it is escaped and its punycode form is shown beside it, whole-script
//     hosts included. A host is the authority of a `scheme://` URL, the domain of a mail address, and the value of a field that names a
//     URL or a host (HostField: `url`, `uri`, `href`, `link`, `host`, `domain`, `endpoint`), with or without a scheme;
//   - in other text, a token (letters, marks, digits, `-`, `.`, `_`) has its non-ASCII characters escaped when it mixes ASCII letters with
//     non-ASCII ones (a Cyrillic letter in "example", a Latin alpha, a dotless i), holds a compatibility form (fullwidth, mathematical, superscript,
//     letterlike, a Kelvin sign: compatForms), or mixes two non-Latin scripts. An accented Latin letter counts as ASCII (accentedASCII), so
//     "café" stays readable, as does prose all in one other script (Cyrillic, Japanese);
//   - a PATH is not a host: in a field that is a path by name (PathField: IsPathKey), a token keeps its accented Latin letters readable even
//     with a dot in it ("café-menu.pdf"), while one that mixes scripts or holds a compatibility form is spelled out as anywhere else. A mail
//     domain in it stays as strict as everywhere. Only a value anchored as a local path is let off (localPath: `/x`, `./x`, `../x`, `~/x`, or
//     a relative path whose first segment holds no dot, colon or backslash); a network path (`//host`, `\\host`), a URL, an scp target
//     (`host:path`) and a value that starts with a dotted name are read as any text is, so a host in them is spelled out. Each
//     whitespace-separated part of the value is judged on its own (PathField);
//   - a character that draws as a slash, a backslash or a dot and is not one (separatorLookalikes, and standaloneDots with no letter or
//     digit beside them) is spelled out wherever it stands.
//
// What it cannot show: a lookalike inside one script and inside ASCII (`l` and `I`, `rn` and `m`, `0` and `O`).
//
// Standard library only. core/security/approval_card.py's `visible_text` is the Python twin, with the same tables, and
// gateway/testdata/card-characters.json holds the two to the same answers.

// A RUN OF BLANK ROWS IS ONE ROW. More than blankRun rows in a row that hold only spaces draw as one, `[412 blank rows]`, so padding cannot
// push the rest of a call below the box. A row with a tab or any other space is not blank: the console spells those out.
const blankRun = 3

// foldBlankRows folds each line's runs of blank rows; the card is laid out and measured after.
func foldBlankRows(lines []cardLine) {
	for i, l := range lines {
		rows := strings.Split(l.text, "\n")
		if len(rows) <= blankRun {
			continue
		}
		out, start := rows[:0:0], 0
		for j := 0; j <= len(rows); j++ {
			if j < len(rows) && strings.Trim(rows[j], " ") == "" {
				continue
			}
			if run := j - start; run > blankRun {
				out = append(out, fmt.Sprintf("[%d blank rows]", run))
			} else {
				out = append(out, rows[start:j]...)
			}
			if j < len(rows) {
				out = append(out, rows[j])
			}
			start = j + 1
		}
		lines[i].text = strings.Join(out, "\n")
	}
}

// LookalikeNotice opens a card on which a letter was spelled out because it can pass for another. The console draws its own warning line.
const LookalikeNotice = `[LOOKALIKE LETTERS: a \u escape below is a letter that looks like an ordinary one but is not]`

// HostKeys are the fields whose value is a URL or a host by name: read as one even with no scheme (HostField). A field whose name ends in
// one of hostSuffixes (`base_url`, `webhook_url`, `smtp_host`) is one too (IsHostKey).
var (
	HostKeys     = []string{"url", "uri", "href", "link", "host", "hostname", "domain", "endpoint"}
	hostSuffixes = []string{"_url", "_uri", "_host", "_domain", "_endpoint"}
)

// PathKeys are the fields whose value is a file path by name; a name ending in one of pathSuffixes (`notebook_path`, `out_dir`) is one too.
var (
	PathKeys     = []string{"path", "file_path", "source", "destination", "dir", "directory", "cwd"}
	pathSuffixes = []string{"_path", "_dir"}
)

// IsPathKey reports whether a field names a file path: one of PathKeys, or a name ending in one of pathSuffixes, in any case.
func IsPathKey(key string) bool {
	lower := strings.ToLower(key)
	if slices.Contains(PathKeys, lower) {
		return true
	}
	for _, suffix := range pathSuffixes {
		if strings.HasSuffix(lower, suffix) {
			return true
		}
	}
	return false
}

// IsHostKey reports whether a field names a URL or a host: one of HostKeys, or a name ending in one of hostSuffixes, in any case.
func IsHostKey(key string) bool {
	lower := strings.ToLower(key)
	if slices.Contains(HostKeys, lower) {
		return true
	}
	for _, suffix := range hostSuffixes {
		if strings.HasSuffix(lower, suffix) {
			return true
		}
	}
	return false
}

var (
	// reURLHost is a scheme and the authority after it, up to the first slash, query, fragment or ASCII space.
	reURLHost = regexp.MustCompile(`(?i)([a-z][a-z0-9+.-]*://)([^ \t\n\f\r/?#]+)`)
	// reAddress is a mail address in text: something, an at sign and something, none of them a space or a bracket.
	reAddress = regexp.MustCompile(`([^ \t\n\f\r@<>()\[\]",;:]+)@([^ \t\n\f\r@<>()\[\]",;:]+)`)
)

// drawsNothing are characters that are graphic to Go's tables and draw nothing, or draw as a space: written out like a control.
var drawsNothing = []*unicode.RangeTable{
	unicode.Zs,
	{R16: []unicode.Range16{{0x034f, 0x034f, 1}, {0x115f, 0x1160, 1}, {0x17b4, 0x17b5, 1}, {0x180b, 0x180f, 1}, {0x2800, 0x2800, 1}, {0x3164, 0x3164, 1},
		{0xfe00, 0xfe0f, 1}, {0xffa0, 0xffa0, 1}}, R32: []unicode.Range32{{0xe0100, 0xe01ef, 1}}},
}

// compatForms are the blocks of letters and digits that a compatibility normalisation (NFKC) folds to an ordinary one: they exist to look
// like another character. A named table rather than a normaliser, so the Go and Python twins answer alike whatever Unicode each ships.
var compatForms = &unicode.RangeTable{
	R16: []unicode.Range16{{0x00aa, 0x00aa, 1}, {0x00b2, 0x00b3, 1}, {0x00b5, 0x00b5, 1}, {0x00b9, 0x00ba, 1}, {0x017f, 0x017f, 1},
		{0x02b0, 0x02b8, 1}, {0x02e0, 0x02e4, 1}, {0x1d2c, 0x1d6a, 1}, {0x1d78, 0x1d78, 1}, {0x1d9b, 0x1dbf, 1}, {0x2070, 0x209f, 1},
		{0x2100, 0x214f, 1}, {0x2150, 0x2189, 1}, {0x2460, 0x24ff, 1}, {0xfb00, 0xfb06, 1}, {0xff00, 0xffef, 1}},
	R32: []unicode.Range32{{0x1d400, 0x1d7ff, 1}, {0x1f100, 0x1f1ff, 1}, {0x1fbf0, 0x1fbf9, 1}},
}

// separatorLookalikes are the characters that draw as a path's or a host's own separator and are not it: a slash (the fraction, division,
// big, fullwidth, box-drawing and mathematical rising diagonal slashes, the Philippine single punctuation, the caret insertion point, the
// CJK stroke), a backslash (the set minus, the reverse solidus operator, the big, small and fullwidth reverse solidus, the box-drawing one,
// the mathematical falling diagonal) and a dot (the one-dot and two-dot leaders, the small, fullwidth and halfwidth ideographic full stops).
// "docs" U+2215 ".." reads as a walk up a folder and is one file name; "example.com" U+2215 "login" reads as a host and a path. Each is
// spelled out wherever it stands, with the notice. The ideographic full stop (U+3002) is not: it ends every Japanese sentence, and
// a host holding it is spelled out as a host anyway.
var separatorLookalikes = &unicode.RangeTable{
	R16: []unicode.Range16{{0x1735, 0x1735, 1}, {0x2024, 0x2025, 1}, {0x2041, 0x2041, 1}, {0x2044, 0x2044, 1}, {0x2215, 0x2216, 1},
		{0x2571, 0x2572, 1}, {0x27cb, 0x27cb, 1}, {0x27cd, 0x27cd, 1}, {0x29f5, 0x29f5, 1}, {0x29f8, 0x29f9, 1}, {0x31d3, 0x31d3, 1},
		{0xfe52, 0xfe52, 1}, {0xfe68, 0xfe68, 1}, {0xff0e, 0xff0f, 1}, {0xff3c, 0xff3c, 1}, {0xff61, 0xff61, 1}},
}

// standaloneDots draw as a dot and belong to a script's own writing: the Lisu tone mark MYA TI, the Syriac supralinear and sublinear full
// stops, the Vai full stop and the Arabic-Indic and extended Arabic-Indic zeros. Beside a letter or a digit of their own text they are
// that text ("١٠٠" is one hundred); a run of them with no such letter or digit on either side ("cat " U+A4F8 U+A4F8 "/secrets") passes
// for dots, and is spelled out with the notice (standaloneDotRun). An ASCII letter or digit is not their text: "example" U+0701 "com"
// reads as a host.
var standaloneDots = &unicode.RangeTable{
	R16: []unicode.Range16{{0x0660, 0x0660, 1}, {0x06f0, 0x06f0, 1}, {0x0701, 0x0702, 1}, {0xa4f8, 0xa4f8, 1}, {0xa60e, 0xa60e, 1}},
}

// standaloneDotRun reports, for each rune of rs, whether it is in a run of standaloneDots with no non-ASCII letter or digit next to it.
func standaloneDotRun(rs []rune) []bool {
	out := make([]bool, len(rs))
	wordy := func(i int) bool {
		return i >= 0 && i < len(rs) && rs[i] >= utf8.RuneSelf && (unicode.IsLetter(rs[i]) || unicode.IsDigit(rs[i]))
	}
	for i := 0; i < len(rs); {
		if !unicode.Is(standaloneDots, rs[i]) {
			i++
			continue
		}
		j := i
		for j < len(rs) && unicode.Is(standaloneDots, rs[j]) {
			j++
		}
		alone := !wordy(i-1) && !wordy(j)
		for k := i; k < j; k++ {
			out[k] = alone
		}
		i = j
	}
	return out
}

// isSplitSpace is a character a tool may split a path on: a Unicode space, or one of the four information separators (U+001C to U+001F)
// that Python's str.split takes as whitespace.
func isSplitSpace(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }

// Visible is a card value with every character that acts, and every lookalike, written out. A value that needs neither is returned as is.
func Visible(s string) string {
	out, _ := visible(s)
	return out
}

// Lookalike reports whether Visible would spell a letter out because it can pass for another.
func Lookalike(s string) bool {
	_, flagged := visible(s)
	return flagged
}

// visible is Visible and whether a lookalike was spelled out.
func visible(s string) (string, bool) {
	return spell(s, false)
}

// PathField is the value of a field that names a file path (IsPathKey): Visible, except that a path segment's accented Latin letters stay
// readable though the segment holds a dot (a file name is not a host), when the value is anchored as a local path (localPath); any other
// value is read as any text is. The flag says a lookalike was spelled out.
//
// EACH WHITESPACE-SEPARATED PART ON ITS OWN. A tool may split one path argument on whitespace, so the anchor of the first part
// does not let the rest off: "/tmp/x pàypal.com" is a local path and then a dotted name, and the dotted name is read as any text is.
// A part after a space is let off only when it is anchored itself ("~/My Documents/café-menu.pdf": `Documents/café-menu.pdf` starts with a
// plain folder). Any Unicode space and the four information separators split (isSplitSpace), as a tool's split might.
func PathField(value string) (string, bool) {
	var b strings.Builder
	flagged := false
	for _, part := range splitSpaced(value) {
		path := false
		if r, _ := utf8.DecodeRuneInString(part); !isSplitSpace(r) {
			path = localPath(part)
		}
		spelled, alike := spell(part, path)
		b.WriteString(spelled)
		flagged = flagged || alike
	}
	return b.String(), flagged
}

// splitSpaced is s cut into its runs of whitespace and the runs between them, in order; joined they are s.
func splitSpaced(s string) []string {
	var parts []string
	start, inSpace := 0, false
	for i, r := range s {
		if space := isSplitSpace(r); i == 0 {
			inSpace = space
		} else if space != inSpace {
			parts = append(parts, s[start:i])
			start, inSpace = i, space
		}
	}
	if start < len(s) {
		parts = append(parts, s[start:])
	}
	return parts
}

// localPath reports whether a path field's value is anchored on this computer: `/x` (not `//`), `./x`, `../x`, `~/x`, or a relative path
// whose first segment holds no dot, colon or backslash. A network path, a URL, an scp target and a leading dotted name can each be a host.
func localPath(value string) bool {
	if strings.HasPrefix(value, "//") || strings.HasPrefix(value, `\\`) || strings.Contains(value, "://") {
		return false
	}
	for _, anchor := range []string{"/", "./", "../", "~/"} {
		if strings.HasPrefix(value, anchor) {
			return true
		}
	}
	first, _, _ := strings.Cut(value, "/")
	return first != "" && !strings.ContainsAny(first, ".:\\")
}

// spell is visible, with path segments read as file names when path is set.
func spell(s string, path bool) (string, bool) {
	if isPlainText(s) {
		return s, false
	}
	var b strings.Builder
	marked := false
	rs := []rune(s)
	alone := standaloneDotRun(rs)
	for i, r := range rs {
		if unicode.Is(separatorLookalikes, r) || alone[i] {
			b.WriteString(escapeRune(r))
			marked = true
			continue
		}
		if r == '\n' || r == '\t' || r == ' ' || (unicode.IsGraphic(r) && !unicode.In(r, drawsNothing...)) {
			b.WriteRune(r)
			continue
		}
		b.WriteString(escapeRune(r))
	}
	out, alike := lookalikes(b.String(), path)
	return out, alike || marked
}

// HostField is the value of a field that names a URL or a host (HostKeys), with its host spelled out as a host whether or not it has a
// scheme, and the rest of it as any text is. The flag says a lookalike was spelled out.
func HostField(value string) (string, bool) {
	text, alike := visible(value)
	if isPlainASCII(value) {
		return text, alike
	}
	lead, rest := "", value
	if i := strings.Index(rest, "://"); i >= 0 {
		lead, rest = rest[:i+3], rest[i+3:]
	} else if strings.HasPrefix(rest, "//") {
		lead, rest = "//", rest[2:]
	}
	end := strings.IndexAny(rest, "/?# \t\n")
	if end < 0 {
		end = len(rest)
	}
	host, hostAlike := spellAuthority(rest[:end])
	tail, tailAlike := visible(rest[end:])
	head, _ := visible(lead)
	return head + host + tail, hostAlike || tailAlike || alike
}

// spellAuthority spells out a URL's authority: its userinfo as text, its host as a host, its port as it is.
func spellAuthority(authority string) (string, bool) {
	user, host := "", authority
	if i := strings.LastIndex(authority, "@"); i >= 0 {
		user, host = authority[:i+1], authority[i+1:]
	}
	port := ""
	if i := strings.LastIndex(host, ":"); i >= 0 && !strings.Contains(host[i:], "]") {
		host, port = host[:i], host[i:]
	}
	spelledUser, userAlike := visible(user)
	spelledHost, hostAlike := spellHost(host)
	return spelledUser + spelledHost + Visible(port), userAlike || hostAlike
}

// labelMax is the longest label given its punycode form: the encoding's time grows with the label's length times its distinct runes, and a
// DNS label is at most 63 octets, so a longer one is no host and is named (labelTooLong), as approval_card.LABEL_MAX and lookalike.ts do.
const labelMax = 63

const labelTooLong = "(label too long for a host)"

// spellHost is a host with every non-ASCII character escaped and, when it had one, its punycode form beside it in parentheses.
func spellHost(host string) (string, bool) {
	if isPlainASCII(host) {
		return host, false
	}
	var b strings.Builder
	for _, r := range host {
		if r < utf8.RuneSelf && r >= ' ' && r != 0x7f {
			b.WriteRune(r)
		} else {
			b.WriteString(escapeRune(r))
		}
	}
	labels := strings.Split(host, ".")
	for i, label := range labels {
		if !isPlainASCII(label) {
			if utf8.RuneCountInString(label) > labelMax {
				labels[i] = labelTooLong
			} else {
				labels[i] = "xn--" + punycode(label)
			}
		}
	}
	return b.String() + " (" + strings.Join(labels, ".") + ")", true
}

// lookalikes spells out the hosts and addresses in s, then the lookalike tokens of the rest; a token of a path is a file name, not a host.
func lookalikes(s string, path bool) (string, bool) {
	if isPlainASCII(s) {
		return s, false
	}
	flagged := false
	s = reURLHost.ReplaceAllStringFunc(s, func(m string) string {
		parts := reURLHost.FindStringSubmatch(m)
		spelled, alike := spellAuthority(parts[2])
		flagged = flagged || alike
		return parts[1] + spelled
	})
	s = reAddress.ReplaceAllStringFunc(s, func(m string) string {
		parts := reAddress.FindStringSubmatch(m)
		local, localAlike := escapeNonASCII(parts[1])
		domain, domainAlike := spellHost(parts[2])
		flagged = flagged || localAlike || domainAlike
		return local + "@" + domain
	})
	var b strings.Builder
	for start := 0; start < len(s); {
		r, size := utf8.DecodeRuneInString(s[start:])
		if !inToken(r) {
			b.WriteRune(r)
			start += size
			continue
		}
		end := start
		for end < len(s) {
			r, size := utf8.DecodeRuneInString(s[end:])
			if !inToken(r) {
				break
			}
			end += size
		}
		token := s[start:end]
		if lookalikeToken(token, path) {
			spelled, _ := escapeNonASCII(token)
			b.WriteString(spelled)
			flagged = true
		} else {
			b.WriteString(token)
		}
		start = end
	}
	return b.String(), flagged
}

// fileExtensions are last labels of a file name that are no top-level domain: the root zone holds none of them, as it holds `.zip`, `.mov`,
// `.md`, `.py`, `.sh` and `.app`, which are left out. A dotted token that ends in one cannot be a host, so it is read as a file name
// wherever it stands ("été-menu.pdf" in a mail's body, a `paths` list, a search pattern) and keeps its accented Latin letters readable.
// A mixed script or a compatibility form in it is still spelled out, and a host or a mail domain beside it is spelled out first.
// core/security/approval_card.py `_FILE_EXTENSIONS` and frontend/src/kernel/lib/lookalike.ts `FILE_EXTENSIONS` are the same list.
var fileExtensions = []string{"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv", "tsv", "json",
	"xml", "yaml", "yml", "html", "htm", "epub", "png", "jpg", "jpeg", "gif", "heic", "webp", "svg", "tif", "tiff", "bmp", "mp3", "mp4",
	"m4a", "wav", "flac", "ogg", "mkv", "eml", "ics", "vcf"}

// fileNamed reports whether a token's last label, its dots at either end taken off, is one of fileExtensions in ASCII letters, in any case.
func fileNamed(token string) bool {
	_, ext, ok := cutLast(strings.Trim(token, "."), ".")
	return ok && isPlainASCII(ext) && slices.Contains(fileExtensions, strings.ToLower(ext))
}

func cutLast(s, sep string) (before, after string, found bool) {
	if i := strings.LastIndex(s, sep); i >= 0 {
		return s[:i], s[i+len(sep):], true
	}
	return s, "", false
}

// lookalikeToken: ASCII letters beside non-ASCII ones, a compatibility form, or two non-Latin scripts.
func lookalikeToken(token string, path bool) bool {
	// A token with an inner dot can be a host, wherever it stands (a command's `curl`, a field of any name other than a path's): no accented
	// letter is let off. In a path field it is a file name ("café-menu.pdf"); the hosts in such a value were spelled out before this. So is
	// a token that ends in a file extension no host can end in (fileNamed).
	dotted := !path && strings.Contains(strings.Trim(token, "."), ".") && !fileNamed(token)
	ascii, other := false, false
	scripts := map[string]bool{}
	for _, r := range token {
		if unicode.Is(compatForms, r) {
			return true
		}
		if !unicode.IsLetter(r) {
			continue
		}
		if r < utf8.RuneSelf || (accentedASCII(r) && !dotted) {
			ascii = true
			continue
		}
		other = true
		scripts[scriptKey(r)] = true
	}
	return (ascii && other) || len(scripts) > 1
}

// accentedASCII is a Latin letter, outside a dotted token, that is an ASCII letter with a mark on it (é, ü, ł, ő, ệ): it sits beside ASCII letters in the words of most
// European languages and is not a lookalike of a bare one, so "café" is left readable. The dotless i (U+0131) and the kra (U+0138) are not:
// they pass for "i" and "k". A host spells every non-ASCII character out whatever this says.
func accentedASCII(r rune) bool {
	return (r >= 0x00c0 && r <= 0x017e && r != 0x00d7 && r != 0x00f7 && r != 0x0131 && r != 0x0138) || (r >= 0x1e00 && r <= 0x1eff)
}

// escapeNonASCII escapes every non-ASCII character of s.
func escapeNonASCII(s string) (string, bool) {
	if isPlainASCII(s) {
		return s, false
	}
	var b strings.Builder
	for _, r := range s {
		if r < utf8.RuneSelf {
			b.WriteRune(r)
		} else {
			b.WriteString(escapeRune(r))
		}
	}
	return b.String(), true
}

// isPlainText: printable ASCII, a newline and a tab only, which nothing here changes.
func isPlainText(s string) bool {
	for i := 0; i < len(s); i++ {
		if c := s[i]; (c < ' ' && c != '\n' && c != '\t') || c >= 0x7f {
			return false
		}
	}
	return true
}

func isPlainASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= utf8.RuneSelf {
			return false
		}
	}
	return true
}

// inToken: a letter, a mark or a digit of any script, or `-`, `.`, `_`.
func inToken(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsMark(r) || unicode.IsDigit(r) || r == '-' || r == '.' || r == '_'
}

// cjk is one script for this purpose: a Japanese word mixes kanji and kana as a matter of course.
var cjk = []*unicode.RangeTable{unicode.Han, unicode.Hiragana, unicode.Katakana, unicode.Hangul, unicode.Bopomofo}

// scriptKey is the script a non-ASCII letter counts as. The lookalike scripts are named; the CJK scripts count as one, with the kana long
// sound mark (U+30FC); any other is "Other", so two unnamed scripts in one token are not told apart (the Python twin cannot name them).
func scriptKey(r rune) string {
	switch {
	case unicode.Is(unicode.Latin, r):
		return "Latin"
	case unicode.Is(unicode.Greek, r):
		return "Greek"
	case unicode.Is(unicode.Cyrillic, r):
		return "Cyrillic"
	case unicode.Is(unicode.Armenian, r):
		return "Armenian"
	case unicode.In(r, cjk...) || r == 0x30fc:
		return "CJK"
	}
	return "Other"
}

// escapeRune is a character as Go's QuoteToGraphic writes it, without the quotes: `\n`, `\x1b`, a `\u` escape, a `\U` escape.
func escapeRune(r rune) string {
	switch r {
	case '\a':
		return `\a`
	case '\b':
		return `\b`
	case '\f':
		return `\f`
	case '\n':
		return `\n`
	case '\r':
		return `\r`
	case '\t':
		return `\t`
	case '\v':
		return `\v`
	}
	switch {
	case r < ' ' || r == 0x7f:
		return fmt.Sprintf(`\x%02x`, r)
	case r > 0xffff:
		return fmt.Sprintf(`\U%08x`, r)
	}
	return fmt.Sprintf(`\u%04x`, r)
}

// punycode is RFC 3492's encoding of one label, as Python's `punycode` codec writes it (no case folding, no nameprep).
func punycode(label string) string {
	const base, tmin, tmax, skew, damp, initialBias, initialN = 36, 1, 26, 38, 700, 72, 128
	runes := []rune(label)
	var out []byte
	for _, r := range runes {
		if r < 0x80 {
			out = append(out, byte(r))
		}
	}
	basic := len(out)
	if basic > 0 {
		out = append(out, '-')
	}
	digit := func(d int) byte {
		if d < 26 {
			return byte('a' + d)
		}
		return byte('0' + d - 26)
	}
	adapt := func(delta, points int, first bool) int {
		if first {
			delta /= damp
		} else {
			delta /= 2
		}
		delta += delta / points
		k := 0
		for delta > ((base-tmin)*tmax)/2 {
			delta /= base - tmin
			k += base
		}
		return k + (base-tmin+1)*delta/(delta+skew)
	}
	n, delta, bias, handled := initialN, 0, initialBias, basic
	for handled < len(runes) {
		m := int(^uint(0) >> 1)
		for _, r := range runes {
			if int(r) >= n && int(r) < m {
				m = int(r)
			}
		}
		delta += (m - n) * (handled + 1)
		n = m
		for _, r := range runes {
			if int(r) < n {
				delta++
			}
			if int(r) == n {
				q := delta
				for k := base; ; k += base {
					t := k - bias
					if t < tmin {
						t = tmin
					} else if t > tmax {
						t = tmax
					}
					if q < t {
						break
					}
					out = append(out, digit(t+(q-t)%(base-t)))
					q = (q - t) / (base - t)
				}
				out = append(out, digit(q))
				bias = adapt(delta, handled+1, handled == basic)
				delta = 0
				handled++
			}
		}
		delta++
		n++
	}
	return string(out)
}
