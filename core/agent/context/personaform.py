"""The Persona tab's fields and the `PERSONA.md` note they compile to.

The note has two sections, tone and standing instructions; name and owner are settings. A note with no
`## Tone` heading reads as instructions whole, so saving a hand-written note loses nothing.
"""

from __future__ import annotations

import re

__all__ = ["TONE", "RULES", "compile_note", "parse_note", "tokens"]

TONE = "Tone"
RULES = "Standing instructions"

_HEADING = re.compile(r"^##[ \t]+(?P<name>.+?)[ \t]*$", re.MULTILINE)


def compile_note(tone: str, rules: str) -> str:
    """The note for the two fields, "" when both are blank (the owner has written nothing)."""
    parts = [f"## {name}\n{text.strip()}" for name, text in ((TONE, tone), (RULES, rules)) if text.strip()]
    return "\n\n".join(parts) + "\n" if parts else ""


def parse_note(text: str) -> tuple[str, str]:
    """`(tone, rules)` of a note; text outside `## Tone` stays with the instructions, in order."""
    marks = list(_HEADING.finditer(text or ""))
    if not marks:
        return "", (text or "").strip()
    tone: list[str] = []
    rules: list[str] = []
    lead = (text[:marks[0].start()]).strip()
    if lead:
        rules.append(lead)
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[mark.end():end].strip()
        name = mark.group("name").strip().casefold()
        if name == TONE.casefold():
            tone.append(body)
        elif name == RULES.casefold():
            rules.append(body)
        else:
            rules.append(text[mark.start():end].strip())
    return "\n\n".join(t for t in tone if t), "\n\n".join(r for r in rules if r)


def tokens(note: str) -> int:
    """The note's size in tokens at the loop's four bytes to a token (`core.config.compaction`)."""
    return -(-len(note.encode("utf-8")) // 4)
