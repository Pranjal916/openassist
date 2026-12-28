"""What a goal or an idea may be called: one printable line, cut at a length a card can hold. The owner types goal titles and the model writes
idea titles; both are cleaned the same way."""

from __future__ import annotations

__all__ = ["GOAL_CHARS", "IDEA_CHARS", "WHY_CHARS", "clean"]

GOAL_CHARS, IDEA_CHARS, WHY_CHARS = 80, 60, 90


def clean(raw: object, limit: int) -> str:
    """`raw` as one line of at most `limit` characters: whitespace as one space, no control character, cut on a word where it can be, an
    ellipsis when it was cut. Empty when nothing printable is left (or `raw` is not text): the caller refuses it."""
    if not isinstance(raw, str):
        return ""
    line = " ".join("".join(ch if ch.isprintable() else " " for ch in raw).split())
    if len(line) <= limit:
        return line
    cut = line[:limit - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut[limit // 2:] else cut).rstrip(" ,;:-") + "…"
