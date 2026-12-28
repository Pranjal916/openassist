"""The file the console exports so the sentinel can tell a private string from any other, holding none.

`contracts/private-marks.md` is the rule and `contracts/private-marks.vectors.json` pins it for both
sides. A mark is `HMAC-SHA256(key, class ‖ 0x00 ‖ tokens)` cut to 8 bytes; the file is the sorted marks,
the time, and a tag over all of it. The key is derived from `OPENASSIST_APPROVAL_KEY`, which the console
and the sentinel hold and the agent does not (`core.security.decision_mac`), so the agent that can read
`/policy` can neither forge a file nor test a guess against it. Nothing here opens a note: `build` is
handed the spans `MemoryService.private_spans` returns, and no text leaves it: a ref says a mark's class
and which note it came from, never what it said.

The sentinel's shapes (an SSN, a card, a key) are not in this file and not in this module: they are
regexes with a validation step, checked in every session by the Go side.
"""

from __future__ import annotations

import hmac
import json
import re
import struct
from collections.abc import Iterable, Iterator
from pathlib import Path

from core import datadir
from core.tools import overlay

__all__ = ["MARKS_FILE", "REFS_FILE", "NAME", "TEXT", "REFRESH_MS", "derive_key", "tokens",
           "common_list", "grams", "mark", "digest", "current", "build", "write"]

LABEL = b"openassist/private-marks/v1"
MARKS_FILE, REFS_FILE = "private-marks.bin", "private-marks.refs.json"
COMMON_FILE = "private-marks-common.txt"
#: A span is a person's name or alias (`NAME`: its own tokens, and the pairs and triples of them are
#: marks), or a line of text (`TEXT`: its addresses, four-word runs and long digit runs are).
NAME, TEXT = "name", "text"
_MAGIC, _VERSION = b"OAPM", 1
#: A token under this many bytes is common whatever the list says, `é` and `Sam` included.
_SHORT = 4
_TOKEN = re.compile(rb"[a-z0-9]+|[\x80-\xff]+")
_EMAIL = re.compile(rb"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}")
#: Class `i`, an ID: a value is its letters and digits joined, so `ZEPHYR-4471` and `zephyr 4471` are one. The Go side's `idValues` is this rule.
#: A link is cut out first (core/security/turn.py `_URL`, `\s` spelt out so the two regex engines agree); a space between two digits glues them.
_URL_CUT = re.compile(rb"""(?i)https?://[^\t\n\x0b\x0c\r "'<>()\[\]{}\\^`|]+""")
_DIGIT_GAP = re.compile(rb"(?<=[0-9])[ \t]+(?=[0-9])")
#: A word of five letters or more, a space, then digits (`MARLOW 5823`) is one value too: five, so `code 9076` stays two.
_WORD_DIGIT_GAP = re.compile(rb"(?<=[a-z]{5})[ \t]+(?=[0-9])")
_ASCII_TOKEN = re.compile(rb"[a-z0-9]+")
#: A token whose digits make no value: a year (the common list's 1900 to 2099) alone or with a letter or two on one side (`fy2026`,
#: `1990s`), and a time glued to a date (`17t10`, `20261117t103000z`).
_NOT_VALUE = re.compile(rb"[a-z]{0,2}(?:19|20)[0-9]{2}|(?:19|20)[0-9]{2}[a-z]{1,2}|[0-9]{1,2}t[0-9]{1,2}|(?:19|20)[0-9]{6}t[0-9]{2,6}z?")
_ID_MIN, _ID_MAX, _ID_DIGITS, _ID_TOKENS = 6, 64, 4, 8
_LIST_HEAD = re.compile(r"# private-marks-common v(\d+)\n")
_HEADER = 18          # magic 4, version 1, flags 1, count 4, written 8
#: An unchanged build is not written again until it is this old: a third of the 36 hours after which
#: the sentinel reads the marks as expired, so a daily job's request always renews them in time.
REFRESH_MS = 12 * 3_600_000


def derive_key(approval_key: bytes) -> bytes:
    """The key marks and tag are made under, from the bytes `decision_mac.key()` returns."""
    return hmac.digest(approval_key, LABEL, "sha256")


def _fold(text: str) -> bytes:
    """The text's UTF-8 bytes with `A-Z` lowered and nothing else: `bytes.lower` is ASCII-only, which
    is what the contract says and what lets the Go side agree with no Unicode table."""
    return text.encode("utf-8", "replace").lower()


def tokens(text: str) -> list[bytes]:
    """A run of `[a-z0-9]` or of bytes `>= 0x80` is a token; every other byte separates."""
    return _TOKEN.findall(_fold(text))


def common_list(path: Path | None = None) -> tuple[int, frozenset[bytes]]:
    """`(version, words)` of `config/private-marks-common.txt`: the most frequent English words and
    the years 1900 to 2099, which are never the only private thing in a phrase. The version is the
    number in its first line and is pinned by the vectors."""
    text = (path or datadir.shipped_root() / "config" / COMMON_FILE).read_text(encoding="utf-8")
    head = _LIST_HEAD.match(text)
    if head is None:
        raise ValueError(f"{COMMON_FILE} does not open with '# private-marks-common v<N>'")
    return int(head.group(1)), frozenset(
        line.encode() for line in text.splitlines() if line and not line.startswith("#"))


def grams(kind: str, text: str, common: frozenset[bytes]) -> Iterator[tuple[str, bytes]]:
    """`(class, tokens joined by a space)` for every mark `text` yields, in the contract's order."""
    folded = _fold(text)
    found = _TOKEN.findall(folded)

    def rare(token: bytes) -> bool:
        return len(token) >= _SHORT and token not in common

    if kind == NAME:
        yield from (("n", token) for token in found if rare(token))
        for size in (2, 3):
            yield from (("n", b" ".join(found[i:i + size])) for i in range(len(found) - size + 1))
        return
    yield from (("e", address) for address in _EMAIL.findall(folded))
    for i in range(len(found) - 3):
        four = found[i:i + 4]
        if any(rare(token) for token in four):
            yield "p", b" ".join(four)
    yield from (("d", token) for token in found if len(token) >= 6 and token.isdigit())
    yield from (("i", value) for value in _ids(folded))


def _ids(folded: bytes) -> Iterator[bytes]:
    """Within each whitespace-separated word, every run of up to 8 tokens whose joined bytes are 6 to 64 long, whose digits in
    tokens of 4 bytes or more that are not years or timestamps number at least 4, and which is not one all-digit token (`d`)."""
    for word in _WORD_DIGIT_GAP.sub(b"-", _DIGIT_GAP.sub(b"-", _URL_CUT.sub(b" ", folded))).split():
        toks = _ASCII_TOKEN.findall(word)
        for i in range(len(toks)):
            joined, digits = b"", 0
            for j in range(i, min(len(toks), i + _ID_TOKENS)):
                joined += toks[j]
                if len(joined) > _ID_MAX:
                    break
                if len(toks[j]) >= _SHORT and not _NOT_VALUE.fullmatch(toks[j]):
                    digits += sum(byte in b"0123456789" for byte in toks[j])
                if len(joined) >= _ID_MIN and digits >= _ID_DIGITS and (j > i or not joined.isdigit()):
                    yield joined


def mark(key: bytes, cls: str, gram: bytes) -> bytes:
    return hmac.digest(key, cls.encode() + b"\x00" + gram, "sha256")[:8]


def digest(spans: Iterable, secret: bytes, common_version: int) -> str:
    """A keyed hash of everything a build is made of: the spans, the word list's version and the
    format's. A build with the digest the files on disk carry would write the same marks."""
    keyed = hmac.new(derive_key(secret), b"spans\x00", "sha256")
    keyed.update(f"{_VERSION}/{common_version}".encode())
    for span in spans:
        parts = [span.kind.encode(), span.text.encode("utf-8", "replace"), span.source.encode()]
        keyed.update(struct.pack("<QQQ", *map(len, parts)) + b"".join(parts))
    return keyed.hexdigest()


def current(directory: Path, spans_digest: str, now_ms: int, secret: bytes) -> bool:
    """Whether `directory` holds the build of exactly this input, under 12 hours old (`REFRESH_MS`):
    the refs and the marks name one `written`, the refs carry the digest, and the marks' own tag holds
    under `secret` (a file the sentinel would refuse is not current)."""
    try:
        refs = json.loads((directory / REFS_FILE).read_text(encoding="utf-8"))
        raw = (directory / MARKS_FILE).read_bytes()
        written = struct.unpack_from("<Q", raw, 10)[0]
        body, tag = raw[:-32], raw[-32:]
        return (raw[:4] == _MAGIC and refs.get("spans") == spans_digest
                and refs.get("written") == written and 0 <= now_ms - written < REFRESH_MS
                and len(raw) >= _HEADER + 32 and hmac.compare_digest(tag, hmac.digest(derive_key(secret), body, "sha256")))
    except (OSError, ValueError, struct.error, AttributeError):
        return False


def build(spans: Iterable, secret: bytes, *, common: frozenset[bytes], now_ms: int,
          spans_digest: str = "") -> tuple[bytes, dict]:
    """`(the marks file, the refs document)` for `spans` (anything with `kind`, `text` and `source`).

    A ref is one note in one class, made when the note first yields a mark nobody has yielded, and a
    mark that two spans yield keeps the first; `written` is in both documents so a reader can tell
    that the refs it holds belong to the marks it holds.
    """
    key = derive_key(secret)
    refs: list[dict] = []
    made: dict[tuple[str, str], int] = {}
    table: dict[bytes, int] = {}
    for span in spans:
        for cls, gram in grams(span.kind, span.text, common):
            found = mark(key, cls, gram)
            if found in table:
                continue
            if (span.source, cls) not in made:
                made[span.source, cls] = len(refs)
                refs.append({"class": cls, "source": span.source})
            table[found] = made[span.source, cls]
    body = _MAGIC + struct.pack("<BBIQ", _VERSION, 0, len(table), now_ms) + b"".join(
        found + struct.pack("<I", ref) for found, ref in sorted(table.items()))
    document = {"version": _VERSION, "written": now_ms, "spans": spans_digest, "refs": refs}
    return body + hmac.digest(key, body, "sha256"), document


def write(directory: Path, data: bytes, refs: dict) -> None:
    """Each file whole to a temp name and renamed (`overlay.atomic_write_bytes`), the refs first: a
    reader that loads the new marks then finds the refs of the same build, and one that loads them
    between the two renames finds refs with another `written` and uses none."""
    overlay.atomic_write_bytes(
        directory / REFS_FILE, json.dumps(refs, separators=(",", ":"), ensure_ascii=False).encode())
    overlay.atomic_write_bytes(directory / MARKS_FILE, data)
