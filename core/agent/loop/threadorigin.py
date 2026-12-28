"""The conversation as a turn replays it: who the sentinel says wrote each row, and what the model gets of the rest.

A user row proves nothing about itself, and the agent can write its tables. The console stored a receipt
for every owner word and task report; `admit` presents the rows to the sentinel under the turn's capability.
The sentinel relearns the owner's words from verified rows and taints the turn for task reports and
unvouched user rows.

Every user message is judged; no origin means nothing vouches. A steered message carries its parts'
receipts. A summary is judged by its receipt alone, never by what it calls itself. A sentinel that does
not answer has not said yes (`provenance.presented`).

What the model gets: an unvouched user row is replayed fenced as data (`outside_message`), detected
from its words and this session's mark, never a flag. `origin` stays on the message.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.agent import messages as messages_mod
from core.agent.messages import UNVERIFIED_NOTE, is_fenced, outside_message, steer_message, summary_message
from core.security import posture as posture_mod
from core.security import provenance

__all__ = ["admit", "outside_in", "folded_spans", "vouch_folded_summary", "UNVERIFIED_NOTE"]

#: The origin a compaction summary and the digest of a dropped head carry: made by the loop, not signed by anyone, and read as data.
SUMMARY = messages_mod.SUMMARY_SOURCE


def _spans_of(message: dict, *, as_user: bool = False, shown: str | None = None) -> tuple[list[dict], bool]:
    """The spans one message stands on, and whether it is what they say. A steered message must hold exactly its
    parts' words. `as_user` judges a summary as user words; `shown` is a report call's handed words."""
    origin = message.get("origin") if isinstance(message.get("origin"), dict) else None
    content = str(message.get("content") or "")
    role = "user" if as_user else str((origin or {}).get("role") or message.get("role") or "user")
    if origin is not None and isinstance(origin.get("spans"), list):
        parts = [p for p in origin["spans"] if isinstance(p, dict)]
        texts = [str(p.get("text") or "") for p in parts]
        if parts and content in (steer_message(texts)["content"], steer_message(texts, answered=True)["content"]):
            return [provenance.span_of("user", t, p, words=True) for p, t in zip(parts, texts)], True
        return [provenance.span_of("user", content, provenance.NO_ORIGIN)], False
    return [provenance.span_of(role, content, origin if origin is not None else provenance.NO_ORIGIN, shown=shown)], origin is not None


def _result_of(history: tuple[dict, ...], i: int) -> str | None:
    """The fenced report words a report call's result carries, or None."""
    calls = {str(c.get("id")) for c in history[i].get("tool_calls") or [] if isinstance(c, dict)}
    return next((str(m.get("content") or "") for m in history[i + 1:] if m.get("role") == "tool" and str(m.get("tool_call_id")) in calls), None) if calls else None


def _claims_summary(message: dict) -> bool:
    """Does the message CALL ITSELF a summary? What it says decides how its fence reads and never whether it is trusted."""
    origin = message.get("origin")
    return isinstance(origin, dict) and origin.get("source") == SUMMARY


def _fenced(message: dict, session: str, *, summary: bool) -> str:
    """The message's words as data, under the line that says what it is, once: a fence it wrote already is not wrapped again."""
    content = str(message.get("content") or "")
    note, tool, wrap = (messages_mod.SUMMARY_NOTE, "summary", summary_message) if summary else (UNVERIFIED_NOTE, "message", outside_message)
    return content if is_fenced(content, note, tool, session) else wrap(content, session)


def _demoted(message: dict, session: str) -> dict:
    """The message as outside data. `demoted` is the turn's own mark in memory: it withholds a receipt from a summary this run writes (`provenance.vouch_summaries`) and is never stored."""
    summary = _claims_summary(message)
    return {**message, "content": _fenced(message, session, summary=summary),
            "origin": {**provenance.NO_ORIGIN, "role": "user", provenance.DEMOTED: True, **({"source": SUMMARY} if summary else {})}}


def _judged(history: Sequence[dict]) -> list[tuple[int, str, list[dict], bool]]:
    """The messages of `history` that the sentinel is asked about (a user message, a summary, anything that carries an origin), as `(index, role, spans, made of what its spans say)`."""
    judged: list[tuple[int, str, list[dict], bool]] = []
    for i, message in enumerate(history):
        role = str(message.get("role") or "")
        origin = message.get("origin") if isinstance(message.get("origin"), dict) else None
        summary = _claims_summary(message)
        if role == "user" or summary or (origin is not None and origin.get("role") == "user"):
            spans, whole = _spans_of(message, as_user=summary)
            judged.append((i, "user", spans, whole))
        elif origin is not None:
            spans, whole = _spans_of(message, shown=_result_of(tuple(history), i) if origin.get("kind") == provenance.CHILD and not message.get("content") else None)
            judged.append((i, role or "assistant", spans, whole))
    return judged


def folded_spans(folded: Sequence[dict]) -> list[dict] | None:
    """The spans a manual compaction summary stands on (`vouch_folded`); None when any part lacks its receipt, so it replays
    as outside text."""
    judged = _judged(folded)
    if not all(whole for *_, whole in judged):
        return None
    return [span for _, _, spans, _ in judged for span in spans]


def vouch_folded_summary(folded: Sequence[dict], session_id: str, trace_id: str, text: str) -> dict | None:
    """The origin to store on the summary of a manual `/compact` (`core.compaction.adapters.route.compact` is handed this), or None: the sentinel's `system` receipt where what the summary folded is known clean."""
    spans = folded_spans(folded)
    return None if spans is None else provenance.vouch_folded(session_id, trace_id, text, spans)


def outside_in(spans: Sequence[dict], verdicts: Sequence[bool], said: bool | None = None) -> bool:
    """Whether the sentinel taints the turn for the shown thread (`thread_origin.go`), by what it `said`; else
    judged by the spans (an unvouched user span, or any task report)."""
    if said is not None:
        return said
    return any((not ok and span.get("role") == "user") or span.get("kind") == provenance.CHILD for span, ok in zip(spans, verdicts))


def admit(history: tuple[dict, ...], session: str = "", *, conn=None, trace_id: str = "") -> tuple[dict, ...]:
    """`history` with every unvouched user message and every summary handed over as data; unchanged with no sentinel.

    The run row's flag is raised here too when the thread taints, since the turn-start posture predates it
    and `gate.outside_seen` reads the row."""
    out = list(history)
    judged = _judged(history)
    flat = [span for _, _, spans, _ in judged for span in spans]
    answer = provenance.presented_reads(flat) if flat else None
    verdicts = None if answer is None else answer[0]
    # THE SENTINEL SAYS WHETHER IT RAISED THE LABEL: a report of a task that read nothing raises no folder notice here either.
    if answer is not None and trace_id and outside_in(flat, *answer):
        posture_mod.raise_flags(conn, trace_id, internet=True)
    at = 0
    for i, role, spans, whole in judged:
        if verdicts is None:
            break
        got = verdicts[at:at + len(spans)]
        at += len(spans)
        if role == "user" and not (whole and all(got)):
            out[i] = _demoted(out[i], session)
    return tuple(messages_mod.fence_summaries(out, session))
