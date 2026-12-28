"""Take one-time codes, password-reset links and magic sign-in links out of text before anything reads it.

At the door (`RoomSession.call`): a code or sign-in link is a credential for someone's account, and once in a
tool result it reaches the context, trace and memory. A sibling of `core.util.redact`, which strikes this
process's own credentials; a stranger's codes have no prefix, so they are found by the words around them.

Errs toward stripping: a promo code beside "code" is lost, a kept reset link is an account. Handles plain,
HTML and JSON-escaped text. Not covered: other languages, a code with no keyword near it, an all-letter code,
a scheme-less URL, a sign-in link with no token. Idempotent (a marker is inert); never logs a value: callers
log the count.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right

__all__ = ["CODE_MARKER", "LINK_MARKER", "SECRET_MARKER", "CODE_WORDS", "LINK_WORDS", "strip_secrets"]

CODE_MARKER = "[code removed]"
LINK_MARKER = "[link removed]"
SECRET_MARKER = "[secret removed]"

#: The words that make a number or code beside them a one-time code.
CODE_WORDS = ("code", "otp", "passcode", "password", "pin", "2fa", "mfa", "one-time", "one time", "onetime",
              "verification", "verify", "confirm", "authentication", "authenticate")

#: How far from its word a code may sit, in characters; a code alone on its line may sit further from a sentence's word.
CODE_REACH = 60
LONE_REACH = 240

#: Path or fragment prefixes of a sign-in or recovery step ("verif"); struck only beside a token-shaped value,
#: since a slug can say "verify your identity".
LINK_WORDS = ("reset", "verif", "magic", "login", "log-in", "signin", "sign-in", "confirm", "recover", "activat")
#: Words that mark one only as a whole word or segment: "/auth/x" and "/oauth2/x" are sign-in, "/authors/x" is not.
LINK_WHOLE = ("auth", "oauth", "sso", "saml")

_ASCII = re.ASCII
_DIGIT = re.compile(r"\d", _ASCII)
_DIGITS = re.compile(r"\d+", _ASCII)
_LETTER = re.compile(r"[A-Za-z]")

#: An absolute http(s) URL, also as JSON escapes it (a slash as \/, an ampersand as \u0026); any other backslash ends it.
_URL = re.compile(r"https?:(?:\\?/){2}(?:[^\s<>\"'`\\]|\\/|\\u0026)+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?)]}>\"'\\"
_HOST = re.compile(r"\Ahttps?:(?:\\?/){2}[^/\\?#]*", re.IGNORECASE)
_TRACKING = re.compile(r"(?i)([?&;#]|\\u0026)utm_[a-z_]*=[^&;#\s]*")
_LINK_WORD = re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, LINK_WORDS))
                        + "|(?:" + "|".join(LINK_WHOLE) + ")(?![a-z]))", re.IGNORECASE)
#: A query name that carries a credential: `token=`, `access_token=`, `code=`, `otp=`, `auth=`.
_LINK_PARAM = re.compile(r"(?:\A|[?&;#]|\\u0026)(?:[a-z_]*token|code|otp|auth)=", re.IGNORECASE)
_QUERY_SPLIT = re.compile(r"[?&;#]|\\u0026")


def _random_looking(value: str, segment: bool = False, short: bool = False) -> bool:
    """A query value of 16+ base64 or hex characters (a path segment: 15+, mixed case or 20+) with digits AND letters in it,
    and not words joined by `-` or `_`. `short` is the token beside a link word: 8+ characters, either case."""
    floor = 8 if short else 15 if segment else 16
    if not (re.fullmatch(rf"[A-Za-z0-9_\-+/=%~]{{{floor},}}", value, _ASCII) and _DIGIT.search(value) and _LETTER.search(value)):
        return False
    if segment and not short and len(value) < 20 and not (re.search(r"[a-z]", value) and re.search(r"[A-Z]", value)):
        return False
    words = [word for word in re.split(r"[-_]", value) if word]
    return not (len(words) >= 3 and all(re.fullmatch(r"[a-z]+\d{0,2}|\d+", w) for w in words))


def _is_sign_in_link(url: str) -> bool:
    """True when the URL's path, query or fragment carries a credential: a credential parameter, a
    random-looking value, or a link word beside a token-shaped value ("/verify/a1b2c3d4" yes,
    "/verify-your-identity" no). A link word alone is a page. The host is not read, and `utm_*` is dropped
    first."""
    rest = _TRACKING.sub(r"\1", _HOST.sub("", url))
    if _LINK_PARAM.search(rest):
        return True
    path, *query = _QUERY_SPLIT.split(rest)
    values = [value for _, _, value in (p.partition("=") for p in query)]
    segments = [segment for segment in re.split(r"\\?/", path) if segment]
    if any(_random_looking(value) for value in values) or any(_random_looking(segment, True) for segment in segments):
        return True
    return bool(_LINK_WORD.search(rest)) and any(
        _random_looking(_LINK_WORD.sub("", value).strip("-_"), short=True) for value in (*values, *segments))


def _strip_links(text: str) -> str:
    def swap(match: re.Match) -> str:
        url = match.group(0)
        bare = url.rstrip(_URL_TRAILING)
        return LINK_MARKER + url[len(bare):] if _is_sign_in_link(bare) else url

    return _URL.sub(swap, text)


#: A long base64url or hex run after a word that says it is a secret. The word stays, the value goes.
_SECRET = re.compile(
    r"(?:token|secret|key|password|passwd|bearer)(?![A-Za-z0-9])"
    r"(?:\s+(?:is|was)(?![A-Za-z0-9]))?[\s:=\"'(]{1,6}"
    r"(?P<value>[A-Za-z0-9_\-+/=]{24,})(?![A-Za-z0-9_\-+/=])", re.IGNORECASE)


def _strip_secrets(text: str) -> str:
    def swap(match: re.Match) -> str:
        value = match.group("value")
        if not (_DIGIT.search(value) or (re.search(r"[a-z]", value) and re.search(r"[A-Z]", value))):
            return match.group(0)                        # a long ordinary word is not a key
        return match.group(0)[: match.start("value") - match.start()] + SECRET_MARKER

    return _SECRET.sub(swap, text)


#: A word of `CODE_WORDS`, plural too ("backup codes"); never the `code` inside a marker, never a longer word ("confirmation").
_KEYWORD = re.compile(
    r"(?<![A-Za-z0-9\[])(?:" + "|".join(re.escape(w).replace(r"\ ", r"[\s-]+") for w in CODE_WORDS)
    + r")s?(?![A-Za-z])", re.IGNORECASE)
#: "zip code", "promo code", "order code": the word is there and the number is not a login.
_OTHER_CODE = re.compile(
    r"(?i)\b(?:zip|postal|post|area|country|product|item|promo|promotional|coupon|discount|gift|voucher|source|error"
    r"|status|dial|dialing|tracking|order|booking|colou?r|tax|sort|bar|qr|reference)[\s-]*\Z")
#: What a number right after one of these is, not a code: "Order number is 1048576", "24 Oct 2030", "USD 1500", "(212) 555".
_LABELLED = re.compile(
    r"(?i)(?:\b(?:(?:order|invoice|receipt|tracking|reference|ref|case|ticket|account|acct|booking|reservation|zip|postal"
    r"|postcode|sku|serial|phone|tel|fax|policy|flight|amount|total|price|usd|eur|gbp|inr|build|version|release|commit"
    r"|issue|pr|job|run|line)\b[\s#:.=-]*(?:(?:number|no|num|id)\b[\s#:.=-]*)?(?:(?:is|was)\b\s*)?"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?)"
    r"|\(\d{3}\)\s*)\Z")
#: Between a word and a number, says the number is not the word's: another 4+ digit number (not a year) or a
#: marker.
_BARRIER = re.compile(r"(?<!\d)(?!(?:19|20)\d\d(?!\d))\d{4,}|\[(?:code|link|secret) removed\]")
#: The end of a sentence ("... ending in 4821. Never share this code"): a barrier too, unless the code stands on its own line.
_SENTENCE = re.compile(r"[.!?][ \t]")
#: Before the number a break severs only when more than a short prompt follows it ("Here is your code. 482913").
_PROMPT = re.compile(r"[.!?][ \t](?=.{21})")
#: What may sit between two codes of a list: "482913 582914", "482913, 582914", "482913 or 582914".
_LIST = re.compile(r"[ \t]*(?:[,;/&][ \t]*)?(?:(?:or|and)[ \t]+)?")
#: A year ("the 2026 conference") is a code only on its own line or directly beside its word ("PIN is: 2026").
_YEAR = re.compile(r"(?:19|20)\d\d")
_SNUG = re.compile(r"(?:[\s:=]|(?:is|was)\b)*")
#: A local phone number, `555-0142` or `555 0142`: seven digits, but not a code.
_PHONE = re.compile(r"\d{3}[ -]\d{4}")
#: A token alone on its line, tags and quotes aside (`<b>482913</b>`, `\n482913\n` in JSON): the layout of a mailed code.
_LEAD = re.compile(r"(?:\A|\n|\\n)(?:[ \t>*\"']|<[^<>]*>)*\Z")
_TRAIL = re.compile(r"(?:[ \t<*\"']|</?[^<>]*>)*(?:\Z|\n|\\n)")

#: Not preceded by a character that makes a number a price, date, phone, mention, hex colour or order (`$ . ,
#: / # -`...). The `n` of a JSON-escaped `\n` is a boundary: a token starts after it.
_BEHIND = r"(?<!\\)(?:(?<![\w$€£¥.,/#@+-])|(?<=\\n)|(?<=\\r)|(?<=\\t))"
#: `123 456`, `G-483920`, `4DL-L9T`, `483920`, `A7K9X2`; not followed by a word character, `.5`, `-10`, `/24`.
#: A four-digit group in a longer run (a card, an IBAN) is not a code; six-digit groups are a list of codes.
_TOKEN = re.compile(
    _BEHIND + r"(?:(?<!\d{3}[ -])(?:\d{3,4} \d{3,4}|\d{4})(?![ -]\d{3})|[A-Za-z0-9]{1,3}-[A-Za-z0-9]{3,8}|[A-Za-z0-9]{5,10})"
    r"(?![\w]|[.,/-]\d|(?i:\s?(?:usd|eur|gbp|inr|points?|miles)(?![A-Za-z])))", _ASCII)


def _code_shaped(token: str) -> bool:
    """4-8 digits, or 6-10 letters and digits with at least one of each (an all-letter run is a word)."""
    bare = re.sub(r"[ -]", "", token)
    if _PHONE.fullmatch(token):
        return False
    if _DIGITS.fullmatch(bare):
        return 4 <= len(bare) <= 8
    return 6 <= len(bare) <= 10 and bool(_DIGIT.search(bare) and _LETTER.search(bare))


def _on_its_own_line(text: str, begin: int, end: int) -> bool:
    return bool(_LEAD.search(text[max(0, begin - 120):begin]) and _TRAIL.match(text[end:end + 120]))


def _joined(text: str, a: int, b: int, lone: bool, year: bool, severing: re.Pattern) -> bool:
    """Whether the number and the word `text[a:b]` apart belong together: near (checked before any slicing), no rival number,
    no sentence end (`severing`) unless the number is alone on its line, and a year only directly beside its word."""
    return (b - a <= (LONE_REACH if lone else CODE_REACH) and not _BARRIER.search(text, a, b)
            and (lone or not (severing.search(text, a, b) or (year and not _SNUG.fullmatch(text, a, b)))))


def _strip_codes(text: str) -> str:
    words = [m for m in _KEYWORD.finditer(text)
             if not m.group().lower().startswith("code") or not _OTHER_CODE.search(text[max(0, m.start() - 16): m.start()])]
    starts, ends = [m.start() for m in words], [m.end() for m in words]
    pieces: list[str] = []
    last = struck = 0
    for token in _TOKEN.finditer(text):
        begin, end = token.span()
        before = bisect_right(ends, begin) - 1                  # the nearest word ending before the token
        after = bisect_left(starts, end)                        # the nearest word starting after it
        listed = struck and begin - struck <= 12 and _LIST.fullmatch(text, struck, begin)   # next to a code just struck
        if not (listed or (before >= 0 and begin - ends[before] <= LONE_REACH)
                or (after < len(starts) and starts[after] - end <= LONE_REACH)):
            continue                                            # no word within reach: the cheap test first
        if not _code_shaped(token.group()) or _LABELLED.search(text[max(0, begin - 40): begin]):
            continue
        lone, year = _on_its_own_line(text, begin, end), bool(_YEAR.fullmatch(token.group()))
        if (listed or (before >= 0 and _joined(text, ends[before], begin, lone, year, _PROMPT))
                or (after < len(starts) and _joined(text, end, starts[after], lone, year, _SENTENCE))):
            pieces += [text[last:begin], CODE_MARKER]
            last = struck = end
    return "".join(pieces) + text[last:]


def strip_secrets(text: str) -> tuple[str, dict[str, int]]:
    """`text` with every sign-in link, long secret and one-time code replaced by its marker, and counts by
    class.

    `{}` means the same string came back. Links first, so a code in a query string goes with its link; codes
    last."""
    if not text:
        return text, {}
    out = _strip_codes(_strip_secrets(_strip_links(text)))
    hits = {name: out.count(marker) - text.count(marker)
            for name, marker in (("link", LINK_MARKER), ("secret", SECRET_MARKER), ("code", CODE_MARKER))}
    return out, {name: n for name, n in hits.items() if n}
