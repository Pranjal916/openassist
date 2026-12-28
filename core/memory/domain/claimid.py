"""Who a claim is, and what kind of note it stands in. Pure.

A claim's id hashes where it stands and what it says, so a move or edit gives a new id. A head's pins
are numbered apart from its other lines, so a pin never takes the id of the line it copies.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from core.memory.domain.shapes import DAILY_DIR, MEMORY_FILE, PERSONA_FILE
from core.util.fingerprint import sha256_hex

__all__ = ["AREAS_DIR", "PEOPLE_DIR", "PINNED_HEADING", "OTHER_KIND", "CLAIM_NOTES", "normalise", "claim_id",
           "claim_ids", "text_key", "kind_of", "area_of", "person_of", "pins_of", "pinned_lines"]

#: `folder.AREAS_DIR` and `PEOPLE_DIR`, restated (the domain reads no adapter); `test_claim_identity.py` keeps them equal.
AREAS_DIR = "memory/areas"
PEOPLE_DIR = "memory/people"
#: The heading a head's pinned claims stand under, down to the next heading.
PINNED_HEADING = "## Pinned"
#: The kind of a folder note that is none of the five the page names.
OTHER_KIND = "note"
#: The kinds of note whose lines are claims; the persona is prose and an `OTHER_KIND` note is nobody's claims.
CLAIM_NOTES = frozenset({"head", "day", "person", "area"})

_DAY_NOTE = re.compile(rf"^{DAILY_DIR}/\d{{4}}-\d{{2}}-\d{{2}}\.md$")


def normalise(text: str) -> str:
    """`text` with whitespace folded and Unicode composed; case stays."""
    return unicodedata.normalize("NFC", " ".join(text.split()))


def claim_id(path: str, text: str, nth: int, pinned: bool = False) -> str:
    """`sha256(path NUL text NUL nth)[:16]` (`NUL pinned` for a pin); `nth` counts earlier copies, so a repeat is a new claim."""
    key = f"{path}\0{normalise(text)}\0{nth}" + ("\0pinned" if pinned else "")
    return sha256_hex(key)[:16]


def text_key(text: str) -> str:
    """`sha256(text)[:16]`: what a claim says, wherever it stands; vectors are kept under it."""
    return sha256_hex(normalise(text))[:16]


def claim_ids(path: str, texts: Sequence[str], pinned: Sequence[bool] = ()) -> list[str]:
    """The id of each claim line of one note, in file order; `pinned[i]` marks pins.

    Struck lines count as copies, and pins are counted apart, so neither renumbers other lines."""
    seen: dict[tuple[str, bool], int] = {}
    out = []
    for i, text in enumerate(texts):
        key = (normalise(text), i < len(pinned) and pinned[i])
        out.append(claim_id(path, text, seen.get(key, 0), key[1]))
        seen[key] = seen.get(key, 0) + 1
    return out


def _stem(path: str, folder: str) -> str:
    """`<stem>` of `<folder>/<stem>.md`, and "" for any other path."""
    head, _, name = path.rpartition("/")
    return name.removesuffix(".md") if head == folder and name.endswith(".md") else ""


def area_of(path: str) -> str:
    """The slug of an area note's path, "" for any other note."""
    return _stem(path, AREAS_DIR)


def person_of(path: str) -> str:
    """The file stem of a person note's path, "" for any other note."""
    return _stem(path, PEOPLE_DIR)


def kind_of(path: str) -> str:
    """`head`, `day`, `person`, `area` or `persona`; `OTHER_KIND` for any other folder note."""
    if path == MEMORY_FILE:
        return "head"
    if path == PERSONA_FILE:
        return "persona"
    if person_of(path):
        return "person"
    if area_of(path):
        return "area"
    return "day" if _DAY_NOTE.match(path) else OTHER_KIND


def pins_of(path: str, text: str) -> frozenset[int]:
    """`pinned_lines(text)` for the head, else none: the one reading of which lines are pins."""
    return pinned_lines(text) if path == MEMORY_FILE else frozenset()


def pinned_lines(text: str) -> frozenset[int]:
    """The 1-based lines under the head's `PINNED_HEADING`, numbered as `folder.claims` numbers."""
    pinned: set[int] = set()
    under = False
    for number, line in enumerate(text.split("\n"), start=1):
        if line.startswith("#"):
            under = line.strip().casefold() == PINNED_HEADING.casefold()
        elif under:
            pinned.add(number)
    return frozenset(pinned)
