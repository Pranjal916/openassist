"""A proposal as the owner's inbox shows it: plain words for what was noticed and what accepting it does.

Pure over a `Proposal`. The words come from the row (title and payload, written by code), never from the
staged files, so an edited draft cannot change what the card says. `body` is the staged `SKILL.md`
(`payload.text`), and `core.skills.learned.install` refuses a draft whose bytes differ.
"""

from __future__ import annotations

from core.proposals.proposals import Proposal

__all__ = ["item"]

_PREFIX = "A skill for the task you keep repeating: "
#: A preference's title leads with this (`core.memory.app.prefs.TITLE_PREFIX`); the card shows the rule alone.
_PREFERENCE_PREFIX = "How to work with me: "


def _plain(tool: str) -> str:
    """`mcp__filesystem__read_text_file` as "filesystem: read text file"; a built-in tool as its own name with spaces."""
    head, sep, rest = tool.removeprefix("mcp__").partition("__")
    if tool.startswith("mcp__") and sep and rest:
        return f"{head}: {rest.replace('_', ' ')}"
    return tool.replace("_", " ")


def _preference(p: Proposal) -> dict:
    """A working preference's words: the rule, the owner's own sentence it came from, and what accepting does."""
    rule = str(p.payload.get("rule") or p.title.removeprefix(_PREFERENCE_PREFIX)).strip()
    quote = " ".join(str(p.payload.get("quote") or "").split())
    return {"title": rule[:1].upper() + rule[1:],
            "why": f"You said: \u201c{quote}\u201d" if quote else "You said how you want this done.",
            "said": "Accepting adds it to PERSONA.md under \u201cHow to work with me\u201d, which is read at the start of every conversation."}


def item(p: Proposal) -> dict:
    """`{id, kind, title, why, said, tools, uses, body, written_by, state, created_ms, decided_ms, note}`.
    `written_by` is `model`, `code` or "". `state` is `new`, `accepted` or `dismissed` (which covers
    `rejected` and `superseded`)."""
    if p.kind == "preference":
        return {"id": p.id, "kind": p.kind, **_preference(p), "tools": [], "uses": "", "body": "", "written_by": "",
                "state": "new" if p.status == "pending" else "accepted" if p.status == "accepted" else "dismissed",
                "created_ms": p.created_ms, "decided_ms": p.decided_ms or p.resolved_ms, "note": p.note or ""}
    runs = len([t for t in p.payload.get("trace_ids") or [] if isinstance(t, str)])
    tools = [str(t) for t in p.payload.get("tools") or []][:20]
    words = p.title.removeprefix(_PREFIX).strip() if p.kind == "skill" else p.title
    uses = ", ".join(_plain(t) for t in tools)
    body = p.payload.get("text")
    by = p.payload.get("written_by")
    wrote = "The model you set for jobs wrote these steps from your own runs; read them before you add it. " if by == "model" else ""
    return {
        "id": p.id, "kind": p.kind, "title": words[:1].upper() + words[1:] if p.kind == "skill" else p.title,
        "why": f"You did this {runs} times recently, the same way each time." if runs else "It noticed a pattern in what you did.",
        "said": (f"{wrote}When a request looks like this, it would use {uses}. It is added as instructions only; it has no tools of its own."
                 if p.kind == "skill" and uses else ""),
        "tools": tools, "uses": uses, "body": body if isinstance(body, str) else "",
        "written_by": by if by in ("model", "code") else "",
        "state": "new" if p.status == "pending" else "accepted" if p.status == "accepted" else "dismissed",
        "created_ms": p.created_ms, "decided_ms": p.decided_ms or p.resolved_ms, "note": p.note or "",
    }
