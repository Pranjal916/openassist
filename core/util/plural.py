"""`1 claim`, `2 claims`: a count and its noun, for the one-line sentences the product writes."""

from __future__ import annotations

__all__ = ["plural"]


def plural(n: int, one: str, many: str | None = None) -> str:
    """`n` and `one` when it is 1, else `many` (default `one` with an s)."""
    return f"{n} {one if n == 1 else many or one + 's'}"
