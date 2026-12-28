"""Invisible characters taken out of a server's words: its tools' text where the agent lists them, and every string of an answer before the broker
strikes its secrets, so a secret split by a zero-width space is still struck.

The one set, said once. Taken out: tag characters U+E0000 to U+E007F outside a flag sequence (they map one to one onto ASCII and draw nothing, so
they spell words no reader sees), the bidi embeddings and overrides U+202A to U+202E, the isolates U+2066 to U+2069, and U+200B, U+2060 and U+FEFF.
KEPT ON PURPOSE: the joiners U+200D and U+200C (emoji, Persian, Indic), the direction marks LRM, RLM and ALM, and U+FE0F. Run per string after
parsing, never on raw bytes or base64. Shared by the rooms' broker and the plugins, so a leaf (`core.workload`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = ["HIDDEN", "clean", "cleaned", "hid"]

#: What the page reader says of a page, and an answer says of itself, when tag characters were taken out (`core.security.pagewords`).
HIDDEN = "hid words in invisible characters"

#: A subdivision flag (England, Scotland, Wales): U+1F3F4, a region and subdivision spelt in tag letters and digits, the cancel tag. Kept whole.
_FLAG = "\U0001F3F4[\U000E0030-\U000E0039\U000E0061-\U000E007A]{3,7}\U000E007F"
_TAG = "[\U000E0000-\U000E007F]"
_OTHER = "[\u200b\u2060\ufeff\u202a-\u202e\u2066-\u2069]"   # escapes, never the characters themselves: a reviewer must see them
_FOUND = re.compile(f"(?P<flag>{_FLAG})|(?P<tag>{_TAG})|{_OTHER}")


def clean(text: str) -> tuple[str, dict[str, int]]:
    """`text` without the set, and how many it took: `hidden` the tag characters, `invisible` the rest. `{}` means the same string came back."""
    counts = {"hidden": 0, "invisible": 0}

    def drop(found: re.Match[str]) -> str:
        if found.group("flag"):
            return found.group(0)
        counts["hidden" if found.group("tag") else "invisible"] += 1
        return ""

    out = _FOUND.sub(drop, text)
    return out, {name: n for name, n in counts.items() if n}


def cleaned(value: Any) -> Any:
    """`value` with `clean` over every string of it, keys included: a schema as the model is handed it."""
    if isinstance(value, str):
        return clean(value)[0]
    if isinstance(value, list):
        return [cleaned(item) for item in value]
    if isinstance(value, Mapping):
        return {cleaned(key): cleaned(item) for key, item in value.items()}
    return value


def hid(value: Any) -> bool:
    """Whether any string of `value` (a tool as its server listed it) holds a character of the set."""
    if isinstance(value, str):
        return bool(clean(value)[1])
    if isinstance(value, list):
        return any(hid(item) for item in value)
    if isinstance(value, Mapping):
        return any(hid(key) or hid(item) for key, item in value.items())
    return False
