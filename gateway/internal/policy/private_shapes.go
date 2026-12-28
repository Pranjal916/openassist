package policy

import (
	"bytes"
	"encoding/base64"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// The shapes of contracts/private-marks.md: forms the owner would never put in a query or a URL, each validated, checked in every
// session with no owner-words exemption. The list is closed and the vectors hold each form and its near misses (a page token, a Docs
// URL, `basic` in prose); a bare nine-digit run and a `KEY=value` are redaction patterns (digest.go), not shapes.
var (
	reSSN      = regexp.MustCompile(`\b\d{3}[- ]\d{2}[- ]\d{4}\b`)
	reChain    = regexp.MustCompile(`\d+(?:[ -]\d+)*`)
	reIBAN     = regexp.MustCompile(`(?i)\b[a-z]{2}\d{2}`)
	rePassport = regexp.MustCompile(`\b[A-Z][- ]?\d{8,9}\b`)
	reIDToken  = regexp.MustCompile(`[A-Za-z0-9-]{6,}`)
	reLabelled = regexp.MustCompile(`(?i)\b(?:ssn|social security|passport|driver'?s?[ -]licen[cs]e|driving licen[cs]e|national id|` +
		`id (?:number|no)|tax id|itin|permit (?:number|no))\b(.{0,24})`)
	// The token after an ID label that is a date, dashed or run together.
	reDate = regexp.MustCompile(`^(?:(?:19|20)\d\d-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?|` +
		`(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])?)$`)
	reKey = regexp.MustCompile(`\bsk-ant-[a-z0-9]{2,8}-[A-Za-z0-9_-]{80,}|\bsk-[A-Za-z0-9]{48}\b|\bsk-proj-[A-Za-z0-9_-]{60,}|` +
		`\b[spr]k_(?:live|test)_[A-Za-z0-9]{24,}|\bgh[opusr]_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}\b|` +
		`\bxox[abps]-[0-9]{10,13}-[0-9]{10,13}-[A-Za-z0-9]{24,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_-]{35}|` +
		`\beyJ[A-Za-z0-9_-]{7,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}`)
	// The header words match in any case; a Bearer counts only after `Authorization:`.
	reBearer = regexp.MustCompile(`(?i)\bauthorization:\s*bearer\s+[A-Za-z0-9._~+/=-]{20,}`)
	reBasic  = regexp.MustCompile(`(?i)\bbasic\s+([A-Za-z0-9+/_=-]+)`)
)

// ibanLengths: an IBAN's length by country, `CCnn` each.
const ibanLengths = "AD24AE23AL28AT20AZ28BA20BE16BG22BH22BR29BY28CH21CR22CY28CZ24DE22DK18DO28EE20EG29ES24FI18FO18FR27GB22GE22GI23" +
	"GL18GR27GT28HR21HU28IE22IL23IQ23IS26IT27JO30KW30KZ20LB28LC32LI21LT20LU20LV21MC27MD24ME22MK19MR27MT31MU30NL18NO15PK24PL28" +
	"PS29PT25QA29RO24RS22SA24SC31SE24SI19SK24SM27ST25SV28TL23TN24TR26UA29VA22VG24XK20"

// shapeHit is a shape s carries and the text that made it, which the card shows masked and nothing else shows. A credential has no
// text here: its value is never kept.
type shapeHit struct{ name, text string }

// shapeHits names every shape s carries.
func shapeHits(s string) (out []shapeHit) {
	add := func(name, text string) {
		if text != "" {
			out = append(out, shapeHit{name, text})
		}
	}
	add("ssn", reSSN.FindString(s))
	add("card", findCard(s))
	add("iban", findIBAN(s))
	add("passport", rePassport.FindString(s))
	add("labelled", findLabelled(s))
	if hasCredential(s) {
		out = append(out, shapeHit{name: "credential"})
	}
	return out
}

// shapesOf names every shape s carries.
func shapesOf(s string) (out []string) {
	for _, hit := range shapeHits(s) {
		out = append(out, hit.name)
	}
	return out
}

// findCard: a maximal digit run of 13 to 19 with an issuer prefix, or a maximal chain of four-digit groups joined by single spaces
// or hyphens, that passes Luhn; the chain as written, or "". A run of 20 holds no window: a long page token is not a card.
func findCard(s string) string {
	for _, chain := range reChain.FindAllString(s, -1) {
		runs := strings.FieldsFunc(chain, func(r rune) bool { return r == ' ' || r == '-' })
		digits := strings.Join(runs, "")
		if len(digits) < 13 || len(digits) > 19 || !luhn(digits) {
			continue
		}
		if len(runs) == 1 && issuer(digits) || len(runs) > 1 && !slices.ContainsFunc(runs, func(r string) bool { return len(r) != 4 }) {
			return chain
		}
	}
	return ""
}

func issuer(d string) bool {
	bin, _ := strconv.Atoi(d[:4])
	return d[0] == '4' || d[:2] == "34" || d[:2] == "37" || d[:2] == "65" || d[:4] == "6011" ||
		d[0] == '5' && d[1] >= '1' && d[1] <= '5' || bin >= 2221 && bin <= 2720
}

func luhn(digits string) bool {
	sum := 0
	for i, double := len(digits)-1, false; i >= 0; i, double = i-1, !double {
		n := int(digits[i] - '0')
		if double {
			if n *= 2; n > 9 {
				n -= 9
			}
		}
		sum += n
	}
	return sum%10 == 0
}

// findIBAN: the country's length in alphanumerics (single spaces allowed) from two letters and two digits, ending at a word
// boundary, with a mod-97 remainder of 1; the IBAN as written, or "".
func findIBAN(s string) string {
	alnum := func(c byte) bool { return c >= '0' && c <= '9' || c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' }
	for _, at := range reIBAN.FindAllStringIndex(s, -1) {
		want := 0
		if i := strings.Index(ibanLengths, strings.ToUpper(s[at[0]:at[0]+2])); i >= 0 {
			want, _ = strconv.Atoi(ibanLengths[i+2 : i+4])
		}
		var iban []byte
		i := at[0]
		for ; i < len(s) && len(iban) < want; i++ {
			if alnum(s[i]) {
				iban = append(iban, strings.ToUpper(s[i : i+1])[0])
			} else if s[i] != ' ' || i+1 == len(s) || !alnum(s[i+1]) {
				break
			}
		}
		if want == 0 || len(iban) != want || i < len(s) && alnum(s[i]) {
			continue
		}
		rem := 0
		for _, c := range []byte(string(iban[4:]) + string(iban[:4])) {
			if c >= 'A' {
				rem = (rem*100 + int(c-'A') + 10) % 97
			} else {
				rem = (rem*10 + int(c-'0')) % 97
			}
		}
		if rem == 1 {
			return s[at[0]:i]
		}
	}
	return ""
}

// findLabelled: an ID label, then within 24 characters a token of 6 or more with a digit that is not a date; the token, or "".
func findLabelled(s string) string {
	for _, m := range reLabelled.FindAllStringSubmatch(s, -1) {
		for _, token := range reIDToken.FindAllString(m[1], -1) {
			if strings.ContainsAny(token, "0123456789") && !reDate.MatchString(token) {
				return token
			}
		}
	}
	return ""
}

// hasCredential: a provider format, a JWT, a Bearer after `Authorization:`, or a Basic that decodes to user:pass.
func hasCredential(s string) bool {
	if reKey.MatchString(s) || reBearer.MatchString(s) {
		return true
	}
	for _, m := range reBasic.FindAllStringSubmatch(s, -1) {
		raw, err := base64.RawStdEncoding.DecodeString(b64Std.Replace(strings.TrimRight(m[1], "=")))
		if err == nil && bytes.IndexByte(raw, ':') > 0 && !bytes.ContainsFunc(raw, func(r rune) bool { return r < ' ' || r > '~' }) {
			return true
		}
	}
	return false
}
