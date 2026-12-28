"""What a topic may be called: one printable line, cut at `MAX_NAME`. The model proposes names and the owner types them; both are cleaned
the same way, so a name is never two spellings of itself and never a paragraph."""

from __future__ import annotations

__all__ = ["MAX_NAME", "clean"]

MAX_NAME = 60


def clean(raw: object) -> str:
    """`raw` as a topic name: words only, whitespace as one space, no control character, quote or markdown mark at the ends, cut at
    `MAX_NAME` on a word where it can be. Empty when nothing printable is left (or `raw` is not text): the caller refuses it."""
    if not isinstance(raw, str):
        return ""
    words = " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split()).strip(" \"'`*#_.:;-")
    if len(words) <= MAX_NAME:
        return words
    cut = words[:MAX_NAME]
    return (cut.rsplit(" ", 1)[0] if " " in cut[MAX_NAME // 2:] else cut).rstrip(" ,;:-")
