"""The three commands a chat understands. A platform's native slash command is rewritten to the same text, so this is the one reader."""

from __future__ import annotations

__all__ = ["COMMANDS", "command_of"]

COMMANDS = frozenset({"new", "stop", "status"})


def command_of(text: str) -> str | None:
    """`"/stop"` is `"stop"`; anything else, `"/stop now"` included, is a message."""
    word = text.strip().lower()
    if word.startswith("/") and word[1:] in COMMANDS:
        return word[1:]
    return None
