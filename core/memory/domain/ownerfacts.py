"""Which claims are about the machine rather than the owner.

`is_runtime_trivia` is what the nightly extractor refuses: a process list, or "the owner's
system has X running", is about the box this runs on and is not worth a pinned line in every
turn. It is a word test and BROAD: it also drops a real owner fact such as "the owner's home
server runs Docker". That is the accepted price for the extractor; an explicit write is never
filtered by it.

`is_permission_claim` is a line that says what the assistant may or may not do ("writing to the
path is not permitted"). What is permitted is decided by the safety check on each call, never by a
note: a stale line of it read back into a task made the model refuse a write nothing refused.
The extractor and `memory_write` keep none, and `core.memory.app.retrieval` hands a turn none that
is already on disk.
"""

from __future__ import annotations

import re

__all__ = ["is_runtime_trivia", "is_permission_claim"]

_SYSTEM_SUBJECT = re.compile(
    r"\b(system|machine|computer|server|host|container|environment|process(?:es)?|daemon|"
    r"service|cell|pid|cpu|disk|port|kernel)\b", re.I)
_RUNTIME_TERM = re.compile(
    r"\b(running|runs? on|process(?:es)?|pid|uptime|listening|installed|daemon|cell|cli|"
    r"python|docker|ollama|container|cpu|kernel|port \d+)\b", re.I)


def is_runtime_trivia(claim: str) -> bool:
    text = claim or ""
    return bool(_SYSTEM_SUBJECT.search(text) and _RUNTIME_TERM.search(text))


_PERMISSION_TERM = re.compile(
    r"\b(permitted|permission|allowed|disallowed|forbidden|prohibited|denied|blocked|refused|read[- ]only)\b", re.I)
_TOOL_ACT = re.compile(
    r"\b(writ(?:e|es|ing|ten)|edit(?:s|ing)?|delet(?:e|es|ed|ing)|modify(?:ing)?|overwrit(?:e|es|ing)|"
    r"execut(?:e|es|ed|ing)|files?|folders?|director(?:y|ies)|workspace|tools?|commands?|shell|bash)\b", re.I)


def is_permission_claim(claim: str) -> bool:
    """A line about what the assistant's tools may do: a permission word beside a tool's act or object. A word test, narrow on purpose:
    "the owner is not allowed peanuts" names no tool's act and stays."""
    text = claim or ""
    return bool(_PERMISSION_TERM.search(text) and _TOOL_ACT.search(text))
