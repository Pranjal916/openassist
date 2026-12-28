"""What an earlier question's replay leaves out because no later turn can use it.

A steered answer's first draft that the continuation wrote again in full is stubbed to one line; the owner's message and the final write
(`markup.clean`) stay. It depends only on that question's own blocks, so the replay is the same bytes on every later turn.

Nothing else is left out: a provider's cache is written where a call's prompt ends, so a turn reads it only when it begins with the whole
prompt of the call before. Every lookup (`CONTEXT_CALL`) stays, a note or none, until the stale clear (`core.compaction.domain.clear`) takes
old output in one pass.
"""

from __future__ import annotations

from core.runs import markup

__all__ = ["DRAFT", "trimmed"]

#: What a first draft the continuation wrote again is replayed as.
DRAFT = "[cleared: the first draft of the answer below, which writes it again in full.]"


def _said(message: dict) -> str:
    """An assistant message's answer text, or "" when it calls a tool or says nothing."""
    if message.get("role") != "assistant" or message.get("tool_calls"):
        return ""
    return str(message.get("content") or "")


def trimmed(messages: list[dict]) -> list[dict]:
    """One earlier question's replayed messages, with a first draft its continuation wrote again as a stub."""
    out = list(messages)
    for at, message in enumerate(out):
        draft = _said(message)
        if not draft.strip():
            continue
        after = at + 1
        while after < len(out) and out[after].get("role") == "user":
            after += 1
        final = _said(out[after]) if after > at + 1 and after < len(out) else ""
        if final.strip() and markup.clean(f"{draft}\n\n{final}").restated:
            out[at] = {**message, "content": DRAFT}
    return out
