/* A LETTER THAT PASSES FOR ANOTHER IS SPELLED OUT IN A TARGET.
 *
 * The client's twin of the gateway's `digest.Visible` and `digest.HostField` (`gateway/internal/digest/visible.go`) for the one place the
 * card draws a value the server did not: a target field (File, Address, To, Search) read from the call's own arguments (`cardHead`).
 * gateway/testdata/card-characters.json holds all three twins to the same answers.
 *
 *   - a character that acts or draws nothing is written as its escape, except a newline and a tab;
 *   - a HOST (a `scheme://` authority, a mail domain, and the whole value of an Address field, with or without a scheme) spells out every
 *     non-ASCII character and shows its punycode form beside it;
 *   - in other text, a token (letters, marks, digits, `-`, `.`, `_`) that mixes ASCII letters with non-ASCII ones (an accented Latin letter
 *     counts as ASCII), holds a compatibility form (fullwidth, mathematical, a Kelvin sign) or mixes two non-Latin scripts is spelled out.
 *
 *   - a PATH field (`isPathKey`) keeps a file name's accented Latin letters readable though it holds a dot, in each whitespace-separated
 *     part anchored as a local path; a mail domain in it stays strict;
 *   - a character that draws as a slash, a backslash or a dot and is not one (`SEPARATOR_LOOKALIKES`) is spelled out wherever it stands.
 *
 * The card then says why on a plain warning line. The server's own card text arrives already spelled out, with `LOOKALIKE_NOTICE` as a row. */

/** The gateway's `digest.LookalikeNotice`. */
export const LOOKALIKE_NOTICE = "[LOOKALIKE LETTERS: a \\u escape below is a letter that looks like an ordinary one but is not]";

/** The warning line the card shows, in sight, when a target or the card's text holds a lookalike. */
export const LOOKALIKE_WORDS = "A letter here looks like an ordinary one but is not, so the name may not be what it seems. It is written out as a code.";

/* The two passes `lookalikes` makes, as patterns: a URL's scheme and authority, `([a-z][a-z0-9+.-]*://)([^ \t\n\f\r/?#]+)` with case ignored, and
 * an address, `([^ \t\n\f\r@<>()[\]",;:]+)@(same)`. NOT RUN AS REGULAR EXPRESSIONS: a backtracking engine tries every start in a long run with
 * no `://` or `@` and scans the run from each, which is quadratic. `urls` and `addresses` find the same leftmost-first matches from the `://` and
 * `@` they hang on, in one pass, as `approval_card._urls` and `_addresses` do. */
const SCHEME_FIRST = /^[a-z]$/iu;
const SCHEME_REST = /^[a-z0-9+.-]$/iu;
const AUTHORITY_ENDS = new Set(" \t\n\f\r/?#");
const ADDRESS_ENDS = new Set(" \t\n\f\r@<>()[]\",;:");

export function urls(text: string, spell: (scheme: string, authority: string) => string): string {
  let out = "";
  let done = 0;
  let at = text.indexOf("://");
  while (at >= 0) {
    let start = at;
    while (start > done && SCHEME_REST.test(text[start - 1]!)) start--;
    while (start < at && !SCHEME_FIRST.test(text[start]!)) start++;
    let end = at + 3;
    while (end < text.length && !AUTHORITY_ENDS.has(text[end]!)) end++;
    if (start < at && end > at + 3) {
      out += text.slice(done, start) + spell(text.slice(start, at + 3), text.slice(at + 3, end));
      done = end;
    }
    at = text.indexOf("://", Math.max(at + 1, done));
  }
  return out + text.slice(done);
}

export function addresses(text: string, spell: (local: string, domain: string) => string): string {
  let out = "";
  let done = 0;
  let at = text.indexOf("@");
  while (at >= 0) {
    let start = at;
    while (start > done && !ADDRESS_ENDS.has(text[start - 1]!)) start--;
    let end = at + 1;
    while (end < text.length && !ADDRESS_ENDS.has(text[end]!)) end++;
    if (start < at && end > at + 1) {
      out += text.slice(done, start) + spell(text.slice(start, at), text.slice(at + 1, end));
      done = end;
    }
    at = text.indexOf("@", Math.max(at + 1, done));
  }
  return out + text.slice(done);
}

/** `token.strip(".")`, without a regex that backtracks on a long run of dots. */
function stripDots(token: string): string {
  let i = 0;
  let j = token.length;
  while (i < j && token[i] === ".") i++;
  while (j > i && token[j - 1] === ".") j--;
  return token.slice(i, j);
}
const GRAPHIC = /[\p{L}\p{M}\p{N}\p{P}\p{S}]/u;
const IN_TOKEN = /[\p{L}\p{M}\p{Nd}._-]/u;
const LETTER = /\p{L}/u;
const NAMED: Record<string, string> = { "\x07": "\\a", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\v": "\\v" };
type Ranges = [number, number][];
const DRAWS_NOTHING: Ranges = [[0x034f, 0x034f], [0x115f, 0x1160], [0x17b4, 0x17b5], [0x180b, 0x180f], [0x2800, 0x2800], [0x3164, 0x3164], [0xfe00, 0xfe0f],
  [0xffa0, 0xffa0], [0xe0100, 0xe01ef]];
const COMPAT_FORMS: Ranges = [[0x00aa, 0x00aa], [0x00b2, 0x00b3], [0x00b5, 0x00b5], [0x00b9, 0x00ba], [0x017f, 0x017f], [0x02b0, 0x02b8],
  [0x02e0, 0x02e4], [0x1d2c, 0x1d6a], [0x1d78, 0x1d78], [0x1d9b, 0x1dbf], [0x2070, 0x209f], [0x2100, 0x214f], [0x2150, 0x2189],
  [0x2460, 0x24ff], [0xfb00, 0xfb06], [0xff00, 0xffef], [0x1d400, 0x1d7ff], [0x1f100, 0x1f1ff], [0x1fbf0, 0x1fbf9]];
/** `digest.separatorLookalikes`: a slash, a backslash or a dot that is not one, spelled out wherever it stands, with the notice. */
const SEPARATOR_LOOKALIKES: Ranges = [[0x1735, 0x1735], [0x2024, 0x2025], [0x2041, 0x2041], [0x2044, 0x2044], [0x2215, 0x2216], [0x2571, 0x2572],
  [0x27cb, 0x27cb], [0x27cd, 0x27cd], [0x29f5, 0x29f5], [0x29f8, 0x29f9], [0x31d3, 0x31d3], [0xfe52, 0xfe52], [0xfe68, 0xfe68], [0xff0e, 0xff0f],
  [0xff3c, 0xff3c], [0xff61, 0xff61]];
/** `digest.standaloneDots`: a script's own dot or zero, spelled out only in a run with no letter or digit beside it. */
const STANDALONE_DOTS: Ranges = [[0x0660, 0x0660], [0x06f0, 0x06f0], [0x0701, 0x0702], [0xa4f8, 0xa4f8], [0xa60e, 0xa60e]];
const WORDY = /[\p{L}\p{Nd}]/u;
/** A non-ASCII letter or digit: an ASCII neighbour does not make a script dot its text. */
const wordy = (ch: string) => ch.codePointAt(0)! >= 0x80 && WORDY.test(ch);

/** `digest.standaloneDotRun`: whether each character is in a run of standalone dots with no letter or digit next to the run. */
function standaloneDotRun(chars: string[]): boolean[] {
  const out = chars.map(() => false);
  for (let i = 0; i < chars.length;) {
    if (!within(STANDALONE_DOTS, chars[i]!)) { i++; continue; }
    let j = i;
    while (j < chars.length && within(STANDALONE_DOTS, chars[j]!)) j++;
    const alone = !(i > 0 && wordy(chars[i - 1]!)) && !(j < chars.length && wordy(chars[j]!));
    for (let k = i; k < j; k++) out[k] = alone;
    i = j;
  }
  return out;
}
const SCRIPTS: [string, RegExp][] = [
  ["Latin", /\p{Script=Latin}/u], ["Greek", /\p{Script=Greek}/u], ["Cyrillic", /\p{Script=Cyrillic}/u], ["Armenian", /\p{Script=Armenian}/u],
  ["CJK", /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{Script=Bopomofo}ー]/u],
];

const code = (ch: string) => ch.codePointAt(0)!;
const within = (ranges: Ranges, ch: string) => ranges.some(([lo, hi]) => code(ch) >= lo && code(ch) <= hi);
const isAscii = (s: string) => Array.from(s).every((ch) => code(ch) < 0x80);

function escaped(ch: string): string {
  const named = NAMED[ch];
  if (named) return named;
  const c = code(ch);
  if (c < 0x20 || c === 0x7f) return `\\x${c.toString(16).padStart(2, "0")}`;
  return c > 0xffff ? `\\U${c.toString(16).padStart(8, "0")}` : `\\u${c.toString(16).padStart(4, "0")}`;
}

const escapeNonAscii = (s: string) => Array.from(s).map((ch) => (code(ch) < 0x80 ? ch : escaped(ch))).join("");
const accentedAscii = (c: number) => (c >= 0xc0 && c <= 0x17e && ![0xd7, 0xf7, 0x131, 0x138].includes(c)) || (c >= 0x1e00 && c <= 0x1eff);

function scriptOf(ch: string): string {
  for (const [name, re] of SCRIPTS) if (re.test(ch)) return name;
  return "Other";
}

/** `digest.fileExtensions`: last labels of a file name that are no top-level domain (`.zip`, `.mov`, `.md`, `.py`, `.sh`, `.app` are, and are
 *  left out). A dotted token that ends in one is a file name wherever it stands, so "été-menu.pdf" keeps its accented letters readable. */
const FILE_EXTENSIONS = new Set(["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv", "tsv", "json",
  "xml", "yaml", "yml", "html", "htm", "epub", "png", "jpg", "jpeg", "gif", "heic", "webp", "svg", "tif", "tiff", "bmp", "mp3", "mp4",
  "m4a", "wav", "flac", "ogg", "mkv", "eml", "ics", "vcf"]);

/** `digest.fileNamed`: the token's last label, its dots at either end taken off, is one of FILE_EXTENSIONS in ASCII letters, in any case. */
function fileNamed(token: string): boolean {
  const bare = stripDots(token);
  const dot = bare.lastIndexOf(".");
  const ext = dot >= 0 ? bare.slice(dot + 1) : "";
  return dot >= 0 && isAscii(ext) && FILE_EXTENSIONS.has(ext.toLowerCase());
}

function lookalikeToken(token: string, path = false): boolean {
  /* A token with an inner dot can be a host, wherever it stands: no accented letter is let off. In a path field, or ending in an extension
     no host has (fileNamed), it is a file name. */
  const dotted = !path && stripDots(token).includes(".") && !fileNamed(token);
  let ascii = false;
  let other = false;
  const scripts = new Set<string>();
  for (const ch of token) {
    if (within(COMPAT_FORMS, ch)) return true;
    if (!LETTER.test(ch)) continue;
    if (code(ch) < 0x80 || (accentedAscii(code(ch)) && !dotted)) { ascii = true; continue; }
    other = true;
    scripts.add(scriptOf(ch));
  }
  return (ascii && other) || scripts.size > 1;
}

/** RFC 3492's encoding of one label, as Python's `punycode` codec and the gateway write it (no case folding). */
function punycode(label: string): string {
  const base = 36, tmin = 1, tmax = 26, skew = 38, damp = 700;
  const points = Array.from(label).map(code);
  let out = points.filter((c) => c < 0x80).map((c) => String.fromCharCode(c)).join("");
  const basic = out.length;
  if (basic > 0) out += "-";
  const digit = (d: number) => String.fromCharCode(d < 26 ? 97 + d : 22 + d);
  const adapt = (delta: number, count: number, first: boolean) => {
    delta = first ? Math.floor(delta / damp) : Math.floor(delta / 2);
    delta += Math.floor(delta / count);
    let k = 0;
    while (delta > ((base - tmin) * tmax) >> 1) { delta = Math.floor(delta / (base - tmin)); k += base; }
    return k + Math.floor(((base - tmin + 1) * delta) / (delta + skew));
  };
  let n = 128, delta = 0, bias = 72, handled = basic;
  while (handled < points.length) {
    const m = Math.min(...points.filter((c) => c >= n));
    delta += (m - n) * (handled + 1);
    n = m;
    for (const c of points) {
      if (c < n) delta++;
      if (c === n) {
        let q = delta;
        for (let k = base; ; k += base) {
          const t = Math.min(Math.max(k - bias, tmin), tmax);
          if (q < t) break;
          out += digit(t + ((q - t) % (base - t)));
          q = Math.floor((q - t) / (base - t));
        }
        out += digit(q);
        bias = adapt(delta, handled + 1, handled === basic);
        delta = 0;
        handled++;
      }
    }
    delta++;
    n++;
  }
  return out;
}

/** `digest.labelMax`: the longest label given its punycode form (the encoding's time is the label's length times its distinct characters; a DNS
 *  label is at most 63 octets), so a longer one is named instead, as the two other twins do. */
const LABEL_MAX = 63;
const LABEL_TOO_LONG = "(label too long for a host)";

function spellHost(host: string): [string, boolean] {
  if (isAscii(host)) return [host, false];
  const spelled = Array.from(host).map((ch) => (code(ch) >= 0x20 && code(ch) < 0x7f ? ch : escaped(ch))).join("");
  const labels = host.split(".").map((label) => (isAscii(label) ? label : Array.from(label).length > LABEL_MAX ? LABEL_TOO_LONG : `xn--${punycode(label)}`));
  return [`${spelled} (${labels.join(".")})`, true];
}

function spellAuthority(authority: string): [string, boolean] {
  const at = authority.lastIndexOf("@");
  const user = at >= 0 ? authority.slice(0, at + 1) : "";
  let host = at >= 0 ? authority.slice(at + 1) : authority;
  let port = "";
  const colon = host.lastIndexOf(":");
  if (colon >= 0 && !host.slice(colon).includes("]")) { port = host.slice(colon); host = host.slice(0, colon); }
  const [spelledUser, userAlike] = visibleText(user);
  const [spelledHost, hostAlike] = spellHost(host);
  return [spelledUser + spelledHost + visibleText(port)[0], userAlike || hostAlike];
}

function lookalikes(text: string, path = false): [string, boolean] {
  if (isAscii(text)) return [text, false];
  let flagged = false;
  text = urls(text, (scheme, authority) => {
    const [spelled, alike] = spellAuthority(authority);
    flagged ||= alike;
    return scheme + spelled;
  });
  text = addresses(text, (local, domain) => {
    const [spelledDomain, domainAlike] = spellHost(domain);
    flagged ||= domainAlike || !isAscii(local);
    return `${escapeNonAscii(local)}@${spelledDomain}`;
  });
  const chars = Array.from(text);
  let out = "";
  for (let i = 0; i < chars.length;) {
    if (!IN_TOKEN.test(chars[i]!)) { out += chars[i]; i++; continue; }
    let j = i;
    while (j < chars.length && IN_TOKEN.test(chars[j]!)) j++;
    const token = chars.slice(i, j).join("");
    if (lookalikeToken(token, path)) { out += escapeNonAscii(token); flagged = true; } else out += token;
    i = j;
  }
  return [out, flagged];
}

/** `digest.Visible`: the text with what acts and what passes for another letter written out, and whether a lookalike was. */
export function visibleText(text: string): [string, boolean] {
  return spell(text, false);
}

/** `digest.PathField`: a file path field's value, a segment's accented Latin letters left readable though it holds a dot (a file name is not
 *  a host); a value with a `scheme://` in it is a URL, read as any text is. */
export function pathField(value: string): [string, boolean] {
  /* Each whitespace-separated part on its own: a tool may split one path on whitespace, so the first part's anchor does not let a
   * dotted name after a space off. */
  let out = "";
  let flagged = false;
  for (const part of value.match(SPACED) ?? []) {
    const [spelled, alike] = spell(part, !SPACE_RUN.test(part) && localPath(part));
    out += spelled;
    flagged ||= alike;
  }
  return [out, flagged];
}

/** `digest.isSplitSpace`: Go's `unicode.IsSpace` and the four information separators, spelled out so the twins split alike. */
const SPACE = "\t\n\v\f\r\x1c-\x1f \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000";
const SPACED = new RegExp(`[${SPACE}]+|[^${SPACE}]+`, "gu");
const SPACE_RUN = new RegExp(`^[${SPACE}]+$`, "u");

/** `digest.localPath`: `/x` (not `//`), `./x`, `../x`, `~/x`, or a relative path whose first segment holds no dot, colon or backslash. */
function localPath(value: string): boolean {
  if (value.startsWith("//") || value.startsWith("\\\\") || value.includes("://")) return false;
  if (["/", "./", "../", "~/"].some((anchor) => value.startsWith(anchor))) return true;
  const first = value.split("/", 1)[0]!;
  return first !== "" && !/[.:\\]/.test(first);
}

/** `digest.IsPathKey`: a field that names a file path. */
const PATH_KEYS = ["path", "file_path", "source", "destination", "dir", "directory", "cwd"];
export const isPathKey = (key: string) => PATH_KEYS.includes(key.toLowerCase()) || /(_path|_dir)$/i.test(key);

function spell(text: string, path: boolean): [string, boolean] {
  if (Array.from(text).every((ch) => ch === "\n" || ch === "\t" || (code(ch) >= 0x20 && code(ch) < 0x7f))) return [text, false];
  const chars = Array.from(text);
  const alone = standaloneDotRun(chars);
  const marks = chars.map((ch, i) => within(SEPARATOR_LOOKALIKES, ch) || alone[i]!);
  const marked = marks.some(Boolean);
  const first = chars.map((ch, i) => (!marks[i] && (ch === "\n" || ch === "\t" || ch === " " || (GRAPHIC.test(ch) && !within(DRAWS_NOTHING, ch))) ? ch : escaped(ch))).join("");
  const [spelled, alike] = lookalikes(first, path);
  return [spelled, alike || marked];
}

/** `digest.HostField`: a URL or host field's value, its host spelled out as a host with or without a scheme. */
export function hostField(value: string): [string, boolean] {
  const [text, alike] = visibleText(value);
  if (isAscii(value)) return [text, alike];
  let lead = "";
  let rest = value;
  const scheme = rest.indexOf("://");
  if (scheme >= 0) { lead = rest.slice(0, scheme + 3); rest = rest.slice(scheme + 3); } else if (rest.startsWith("//")) { lead = "//"; rest = rest.slice(2); }
  const ends = ["/", "?", "#", " ", "\t", "\n"].map((c) => rest.indexOf(c)).filter((k) => k >= 0);
  const end = ends.length ? Math.min(...ends) : rest.length;
  const [host, hostAlike] = spellAuthority(rest.slice(0, end));
  const [tail, tailAlike] = visibleText(rest.slice(end));
  return [visibleText(lead)[0] + host + tail, hostAlike || tailAlike || alike];
}

/** A target value with its lookalikes spelled out, and whether there were any: as a host for a field that names one, as a path for a field
 *  that names a file path, else as text. */
export function lookalike(value: string, host = false, path = false): { text: string; flagged: boolean } {
  const [text, flagged] = host ? hostField(value) : path ? pathField(value) : visibleText(value);
  return { text, flagged };
}
