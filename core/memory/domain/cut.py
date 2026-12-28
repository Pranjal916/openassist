"""Cutting a note's text to a byte budget: no disk, database or network to state it."""

from __future__ import annotations

__all__ = ["cut_on_line"]


def cut_on_line(text: str, cap: int, what: str) -> tuple[str, bool]:
    """`(text, cut)`: `text` whole when it fits `cap` bytes, else cut on a line boundary with a
    one-line note naming `what` and saying so, never a partial, byte-sliced line."""
    raw = text.encode("utf-8")
    if len(raw) <= cap:
        return text.strip(), False
    head = raw[:cap].decode("utf-8", "ignore")
    kept = head.rsplit("\n", 1)[0].strip() if "\n" in head else ""
    note = f"(first {cap} bytes of {what}; cut at a line boundary)"
    return (f"{kept}\n{note}" if kept else note), True
