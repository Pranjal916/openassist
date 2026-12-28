"""The anchor index: the exact values the next step may need (paths, ids, commits, errors, and the urls, amounts and dates the owner named or a call acted on), found by
pattern in what was folded, with no model. A paraphrase cannot lose them. Every text passes the redactor, `contacts.scrub` and then `without_bare_secrets` before a pattern reads it,
so neither a secret that announces itself, a phone number, an email address nor a bare token or run of hex can enter it, in a URL or an error line as anywhere else: a URL's
token-shaped path segment is taken out, a share link's id with it.

WHAT A TOOL RETURNED IS NOT WHAT THE TASK NEEDS. A search result's eight links and a folder listing's file names are a list, not a choice: a tool result or an answer that names more
than `_LISTING` values of one kind gives the index only those of them named somewhere else too (the owner's words, a call's input, another result). Amounts, dates, handles and bare
numbers are indexed only from what was said or acted on (`SAID`): in a page or a note they are the page's, and the checkpoint's words keep the ones the open task needs."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable

from core.compaction.domain import contacts

__all__ = ["HEADING", "CATEGORIES", "SECRET_FLOOR", "SAID", "AGENT", "TOOL", "build", "without_bare_secrets"]

HEADING = "Exact values from the earlier conversation (most often named first):"

_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
#: The usual categories for a coder's session (pull requests, commits, files, errors, handles, urls) and four for an assistant's facts rather than a coder's: amounts, dates, ids and long numbers. No email
#: addresses: `contacts.scrub` masks them before a pattern reads the text.
CATEGORIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("URLs", re.compile(r"https?://[^\s)>\]\"'`]+")),
    ("Files", re.compile(r"(?<![\w:/])(?:~|\.{1,2})?(?:/[\w.\-]+){2,}|\b[\w\-]+\.(?:py|ts|tsx|js|go|md|json|ya?ml|sql|txt|csv|pdf|sh|toml|docx|xlsx)\b")),
    ("Pull requests and issues", re.compile(r"(?<![\w&])#\d{2,6}\b")),
    ("Commits", re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,12}\b")),      # the abbreviated form; a longer hex run is as likely a key as a full hash
    ("Handles", re.compile(r"(?<![\w.*])@[A-Za-z][\w\-]{2,}")),      # `*` too: a masked address (`a***@example.com`) is no handle
    ("Amounts", re.compile(r"[$€£]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*\.\d{2}\s?(?:USD|EUR|GBP)\b")),
    ("Dates", re.compile(rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b(?:{_MONTHS})[a-z]*\.? \d{{1,2}}(?:, \d{{4}})?\b")),
    ("Ids", re.compile(r"\b[A-Z]{2,6}-\d{2,}\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")),
    ("Numbers", re.compile(r"\b\d{6,}\b")),
    ("Errors", re.compile(r"^.{0,60}(?:Error|Exception|Traceback|FAILED|denied|refused|not found).{0,80}$", re.MULTILINE)),
)
#: The floor for a secret with no name beside it: `core.util.redact`'s `_MIN_UNNAMED_LEN`, the same 20 for the same reason (real keys run thirty and up, and nothing a person
#: names is lost at 20). One floor for both runs below, so a bare token cannot slip under one while a hex key of its length is caught.
SECRET_FLOOR = 20
#: A run of hex this long is never indexed: 32 and 40 hex characters are the shapes of API keys and signing secrets, and a redactor that does not know a key's maker cannot tell it from a hash.
_HEX_SECRET = re.compile(rf"[0-9a-fA-F]{{{SECRET_FLOOR},}}")
#: A bare token is a long run of letters, digits and `_-+=` that changes between lower case, upper case and digits about every other character, as `secrets.token_urlsafe` does (a
#: 20-character one passes this 95 times in 100, a 24-character one 99); a name run together (`getUserAccountSettings`) changes far less often and stays. No `.` or `/`: a file
#: name or a path breaks the run.
_TOKEN_RUN = re.compile(rf"[A-Za-z0-9_\-+=]{{{SECRET_FLOOR},}}")
_TOKEN_CHANGES = 0.4


def _kind(char: str) -> int:
    return 0 if char.islower() else 1 if char.isupper() else 2 if char.isdigit() else 3


#: The kinds a run must hold: both cases and a digit, or (`_CASES`, a bare token) both cases alone.
_ALL_KINDS, _CASES = frozenset({0, 1, 2}), frozenset({0, 1})


def _token_shaped(text: str, share: float = _TOKEN_CHANGES, need: frozenset[int] = _ALL_KINDS) -> bool:
    kinds = [_kind(c) for c in text]
    changes = sum(a != b for a, b in zip(kinds, kinds[1:], strict=False))
    return need <= set(kinds) and changes >= share * len(kinds)


def _unless_token(run: re.Match[str]) -> str:
    """A run of both cases and a digit that changes kind often enough is a token. One with no digit (a 22-character `token_urlsafe(16)` has
    none about one time in twenty-four) is one only when its parts are also a key's (`_is_key_run`) or it has few vowels
    (`_few_vowels`): a name run together of short words (`TestABindingStaysForAsLongAsItsTraceIsAskedAbout`) changes case as often, and its
    parts read as words. THE RESIDUAL: about one digit-free token in seven still reads as words; four Go test names of this repository's
    2,262 camel-case runs (`TestAUrlInAReadMakesNoPrint`) are taken out."""
    text = run.group(0)
    return "[removed]" if _token_shaped(text) or (_token_shaped(text, need=_CASES) and (_is_key_run(text) or _few_vowels(text))) else text


#: Under a quarter of a run's letters vowels: random letters have about one in five (y counted), words and names run together twice that.
_VOWEL_SHARE = 0.25


def _few_vowels(text: str) -> bool:
    letters = [c for c in text.lower() if c.isalpha()]
    return bool(letters) and sum(c in "aeiouy" for c in letters) < _VOWEL_SHARE * len(letters)


#: A STANDARD BASE64 KEY HAS `/` AND `+` IN IT, which break `_TOKEN_RUN`, so its pieces fell under the floor one by one. A run of the base64 alphabet with a `/` or a `+` in it is
#: judged whole, and a file path is a run like that too: what tells them apart is what the pieces are made of. A path's pieces are words (`frontend/src/surfaces`, `XMLHttpRequestHandler`,
#: `IAMPolicyGuide`): split at case changes and digits, its parts average three letters and more and read as syllables. A key's parts are short (a random character changes case or kind two
#: times in three) and its letters run in consonant clusters no word has. A piece of lower-case hex is a hash or a version (`v0.0.0-20260319201613-d00831a3d3e7`) and is not scored.
#: THE RESIDUAL, measured over 10,000 random keys of each length with a `/` or `+`: about 10 in 1,000 of 20 characters, 2 in 1,000 of 24, 1 in 1,000 of 32 and 0.6 in 1,000 of 44 still show
#: twelve characters or more (a key whose pieces happen to read as words); before this rule a 44-character one showed a 12-character piece about one time in four. What it takes out of real
#: paths depends on the tree: almost none of a source repository's paths or of a language package cache's, but a few percent of the paths under system library and share directories
#: (locale codes such as `Resources/zh_TW.lproj`, firmware names such as
#: `C-4388__s-C0`, man pages such as `EVP_PKEY_CTX_set_dh_kdf_md.3ssl`): short codes and acronyms with digits, read as a key's short random parts.
#: A key labelled where it sits (`api_key=`, `token:`, `Authorization: Bearer`) is the redactor's to take out whatever it reads as (core/util/redact.py).
_B64_RUN = re.compile(rf"[A-Za-z0-9+/=_\-]{{{SECRET_FLOOR},}}")
_PART = re.compile(r"[A-Z]{2,}(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_HEX_PIECE = re.compile(r"[0-9a-f]+")
_CLUSTER = re.compile(r"[bcdfghjklmnpqrstvwxz]{5}")
_WORD_PART_MEAN = 3.0
_SHORT_PART_SHARE = 0.5
_LONE_LETTERS = 2


def _is_key_run(run: str) -> bool:
    if not any(c.islower() for c in run) or not any(c.isupper() for c in run):
        return False
    parts = [p for piece in re.split(r"[/+=_\-]", run) if piece and not _HEX_PIECE.fullmatch(piece) for p in _PART.findall(piece)]
    if not parts:
        return False
    return (sum(map(len, parts)) / len(parts) < _WORD_PART_MEAN
            or sum(1 for p in parts if len(p) <= 2 and not p.isdigit()) / len(parts) > _SHORT_PART_SHARE
            or sum(1 for p in parts if len(p) == 1 and p.isalpha()) > _LONE_LETTERS
            or any(_CLUSTER.search(p.lower()) for p in parts if p[-1].islower()))


#: A path piece of lower case and digits at either end of a run is peeled off before the run is judged (`com/v1/` and `/export` around a key in a URL): it is a word or a version, and as the
#: start or end of a key it is at most eleven characters, under the twelve a fragment needs to count as one (tests/compaction/test_anchors.py).
_PLAIN_PIECE = re.compile(r"[a-z0-9]{1,11}")
#: What is left once they are peeled is judged from twelve characters: the run it came from cleared `SECRET_FLOOR`, and twelve is what a fragment needs to count as a leak.
_FRAGMENT = 12
_ALTERNATION = re.compile(r"[a-z]+|\d+")
#: A middle the word pieces left that changes kind (lower, upper, digit) at every other character, separators aside, as random text does and a name does not (`QR8bitByte`).
_RANDOM_CHANGES = 0.5
#: A WORD PIECE IN EITHER CASE is peeled from the ends too: `de_DE/LC_MESSAGES/git.mo` and `service/s3/api_op_PutObject.go` end in pieces made of words, and judging the run
#: whole cut the words with the code beside them. A piece is a word piece when each of its parts (split at `_ - + =`, then at case changes and digits) reads as a word: a part with a
#: lower-case letter has three letters or more (or is a whole lower-case word between separators, `op`), a part of three letters or more has a vowel in every four letters and no four
#: consonants running, an all-capital part stands alone between separators (`LC`, `MESSAGES`), there is at most one run of digits and one lone letter, the parts average three letters, and a
#: quarter of all its letters are vowels. A random piece fails one of these nearly always; the rare key whose end piece passes is still taken out when what is left reads as a key by itself
#: (`_unless_base64_key`), and the leak rates above are measured with this rule in place.
_VOWEL = re.compile(r"[aeiouy]")
_CONSONANTS = re.compile(r"[bcdfghjklmnpqrstvwxz]{4}")


def _word_piece(piece: str) -> bool:
    subs = [sub for sub in re.split(r"[_\-+=]", piece) if sub]
    parts: list[str] = []
    for sub in subs:
        found = _PART.findall(sub)
        for part in found:
            if part.isalpha() and part.isupper() and len(part) > 1 and len(found) > 1:
                return False  # a capital run inside a mixed word (`UXRT` in `Omqs44J82UXRT`)
            if part.isalpha() and not part.isupper() and len(part) < 3 and part != sub:
                return False
        parts += found
    letters = [p for p in parts if p.isalpha()]
    if not letters or sum(1 for p in parts if p.isdigit()) > 1 or sum(1 for p in letters if len(p) == 1) > 1:
        return False
    text = "".join(letters).lower()
    if sum(map(len, letters)) / len(letters) < _WORD_PART_MEAN or len(_VOWEL.findall(text)) * 4 < len(text):
        return False
    return all(len(p) < 3 or len(_VOWEL.findall(p.lower())) * 4 >= len(p) and not _CONSONANTS.search(p.lower()) for p in letters)


def _peelable(piece: str) -> bool:
    return piece == "" or bool(_PLAIN_PIECE.fullmatch(piece)) or _word_piece(piece)


def _unless_base64_key(run: re.Match[str]) -> str:
    text = run.group(0)
    if "/" not in text and "+" not in text:
        return text
    pieces = text.split("/")

    def core(peel: Callable[[str], bool]) -> tuple[int, int]:
        start, end = 0, len(pieces)
        while start < end and peel(pieces[start]):
            start += 1
        while end > start and peel(pieces[end - 1]):
            end -= 1
        return start, end

    def key(span: tuple[int, int]) -> bool:
        middle = "/".join(pieces[span[0]:span[1]])
        return len(middle) >= _FRAGMENT and _is_key_run(middle)

    plain = core(lambda piece: piece == "" or bool(_PLAIN_PIECE.fullmatch(piece)))
    # Peeling that leaves less than a fragment may have peeled the key's own tail (`YgEms8/r/n5q6agve8y2`): when a peeled piece switches between letters and digits three times or more, as
    # random text does and a word or a version (`man3`, `sha256`, `v1`) does not, the whole run is judged, and taken out whole if it is a key.
    peeled = pieces[: plain[0]] + pieces[plain[1] :]
    widened = len("/".join(pieces[plain[0]:plain[1]])) < _FRAGMENT and any(len(_ALTERNATION.findall(piece)) > 3 for piece in peeled)
    if widened:
        plain = (0, len(pieces))
    # With the word pieces at its ends peeled too, what is left is taken out when it is a key by itself (the words stay readable around it), and the run is left whole when it is not: a
    # word or two around a short code (`de_DE/LC_MESSAGES`), which no key on its own is. A WORD PIECE LEFT ON A SHORT KEY (`/srv/data/<key>/PutObject`) MAKES THE PLAIN MIDDLE READ AS A
    # PATH, so what the words leave is taken out when it reads as a key and is as long as the floor or random (`_RANDOM_CHANGES`); a shorter code between names
    # (`IOBluetoothUI`, `OpenSSL/X509`) stays. And when the words leave under a fragment of a plain middle that is a key, the plain middle goes if what is left is random
    # (`git/1tFWwzfS/SYYTKUK+`: the key's own end read as a word).
    words = core(_peelable)
    left = "/".join(pieces[words[0]:words[1]])
    scrambled = _token_shaped(re.sub(r"[/+=_\-]", "", left), _RANDOM_CHANGES)
    if not widened and key(words) and (key(plain) or scrambled or len(left) >= SECRET_FLOOR):
        plain = words
    elif not key(plain) or (not widened and words != plain and not scrambled):
        return text
    start, end = plain
    return "/".join([*pieces[:start], "[removed]", *pieces[end:]])


def without_bare_secrets(text: str) -> str:
    """`text` with every run of `SECRET_FLOOR` or more hex characters, every bare token (`_TOKEN_RUN`) and every base64 key with a `/` or `+` in it (`_B64_RUN`) taken out, for what the
    checkpoint quotes (the anchor index, a call's input): the redactor knows the shapes of keys that announce themselves, and a bare key is none of them. Never for a ref: a call id
    (`toolu_01A09q90qw90lq917835lq9`) is shaped like a token."""
    return _TOKEN_RUN.sub(_unless_token, _B64_RUN.sub(_unless_base64_key, _HEX_SECRET.sub("[removed]", text)))


#: Where a text came from, which says what it may add (`build`): what the owner said, a call's input or an earlier checkpoint (`SAID`); the agent's own prose (`AGENT`); a tool's
#: result or any text nothing vouches for (`TOOL`).
SAID, AGENT, TOOL = "said", "agent", "tool"
#: The categories only a `SAID` text adds: in a result or an answer they are what a page or a note held, and the checkpoint's words carry the ones the task needs.
_SAID_ONLY = frozenset({"Handles", "Amounts", "Dates", "Numbers"})
#: More distinct values of one category than this in one result or answer is a list (search results, a folder listing): its values count only where another text names them too.
#: Error lines are never a list: each failed line is one the next step may need.
_LISTING = 3
_PER_CATEGORY = 5
#: Each text is read at both ends only past this many characters: a 200,000-character tool result is scanned as 2 x 20,000 and never as a regex's worst case.
_SCAN_CHARS = 20_000
_VALUE_CHARS = 120


def _same(text: str) -> str:
    return text


def _values(name: str, pattern: re.Pattern[str], clean: str, source: str) -> tuple[list[str], bool]:
    """`(values, listing)`: what `pattern` finds in one text, and whether that text is a list of them (`_LISTING`) rather than a choice. A category a `SAID` text alone adds finds nothing elsewhere."""
    if source != SAID and name in _SAID_ONLY:
        return [], False
    values = [v for v in (m.group(0).strip().rstrip(".,;:")[:_VALUE_CHARS] for m in pattern.finditer(clean)) if len(v) >= 3]
    return values, source != SAID and name != "Errors" and len(set(values)) > _LISTING


def _ranked(texts: Iterable[str | tuple[str, str]], redact: Callable[[str], str]) -> list[str]:
    """One line a category, each category's kept values by how often they were named, then by how recently, at most `_PER_CATEGORY`."""
    found: dict[str, Counter[str]] = {name: Counter() for name, _ in CATEGORIES}
    last: dict[tuple[str, str], int] = {}
    texts_naming: Counter[tuple[str, str]] = Counter()
    chosen: set[tuple[str, str]] = set()
    seen = 0
    for item in texts:
        source, text = (SAID, item) if isinstance(item, str) else item
        clean = without_bare_secrets(contacts.scrub(redact(text if len(text) <= 2 * _SCAN_CHARS else text[:_SCAN_CHARS] + "\n" + text[-_SCAN_CHARS:])))
        for name, pattern in CATEGORIES:
            values, listing = _values(name, pattern, clean, source)
            for value in values:
                found[name][value] += 1
                last[(name, value)] = seen
                seen += 1
            texts_naming.update((name, value) for value in set(values))
            chosen.update(() if listing else ((name, value) for value in values))
    lines: list[str] = []
    for name, counts in found.items():
        kept = [v for v in counts if (name, v) in chosen or texts_naming[(name, v)] > 1]
        ranked = sorted(kept, key=lambda v: (-counts[v], -last[(name, v)]))[:_PER_CATEGORY]
        if ranked:
            lines.append(f"{name}: " + "; ".join(ranked))
    return lines


def build(texts: Iterable[str | tuple[str, str]], *, max_chars: int, redact: Callable[[str], str] = _same) -> str:
    """The index for `texts`, oldest first, within `max_chars`: each category's values by how often they were named, then by how recently, at most five a category. A text is
    `(source, text)` with a source of `SAID`, `AGENT` or `TOOL`; a bare string is `SAID`. A value only a list named (`_LISTING`) is left out. '' when nothing matched."""
    lines = _ranked(texts, redact)
    if not lines:
        return ""
    out = HEADING
    for line in lines:
        if len(out) + 1 + len(line) > max_chars:
            break
        out += "\n" + line
    return out if out != HEADING else ""
