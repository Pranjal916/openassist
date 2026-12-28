"""Replay of a head path's rows for a conversation with no transcript: the last turns whole, the dropped head
named.

A `kind="compaction"` row is the owner's divider and is never replayed; a replay starts from the snapshot
(`blocks.expand`). Takes the head path's rows, not `conn`/`session_id`: `sessions.py` owns `head_path`, and
reaching back for it would be an import cycle.
"""

from __future__ import annotations

from core.runs import inflight as inflight_mod
from core.sessions.blocks import closing_marker
from core.config import fence
from core.types import REPORT_CALL

__all__ = ["history_for_compaction"]


def history_for_compaction(rows: list, *,
                           turns: int) -> tuple[tuple[dict, int | None], ...]:
    """`sessions.history`'s own entries, each paired with the id of the stored row it came from, `None` for a synthetic entry (the dropped-head digest) that names no one row. The
    ids are for the one caller that needs them (`POST .../compact` names where a divider sits); a model reading `history()`'s plain dicts has no reason to see one."""
    return _history_without_compaction(rows, turns=turns)


def _is_compaction_row(row) -> bool:
    return ("kind" in row.keys()) and row["kind"] == "compaction"


def _failed(row) -> bool:
    """A turn that ended with no answer and is not waiting on the owner: its question is closed. Not a paused
    turn (`inflight.PAUSED_STATUSES`) nor a background task's report (`_sayable` keeps those)."""
    if row["role"] != "assistant" or (("kind" in row.keys()) and row["kind"] == "subagent"):
        return False
    status = row["status"] or "ok"
    return not status.startswith("ok") and status not in inflight_mod.PAUSED_STATUSES


def _failed_marker(row) -> str:
    return closing_marker(row["status"], str(row["content"] or ""))


def _sayable(row) -> bool:
    """Whether this row's content reaches the model: the per-row half of `history`, apart from the role/kind
    filter that runs before the turn cap counts.

    A background task's ended report is kept whatever it says, so the next turn knows the task was tried; its
    card (a pause sentence) is not.
    """
    subagent = ("kind" in row.keys()) and row["kind"] == "subagent"
    if _failed(row):
        return True
    if row["role"] == "assistant":
        if subagent and (row["status"] or "") in inflight_mod.PAUSED_STATUSES:
            return False
        if not subagent and (row["status"] or "ok") not in ("ok", None):
            return False
    return bool((row["content"] or "").strip())


#: The tool a background task's report is replayed as the result of.
REPORT_TOOL = REPORT_CALL


def report_messages(content: str, key: object, session: str = "") -> list[dict]:
    """A background task's report as the model gets it: an empty call and its result, the report fenced as
    data (`fence.report`), never in the assistant's voice; the stored row is unchanged. `key` makes the call
    id the row's own; `session` is the conversation whose mark the fence carries."""
    call = f"report-{key}"
    with fence.use(session):
        told = fence.report(content)
    return [{"role": "assistant", "content": "",
             "tool_calls": [{"id": call, "type": "function", "function": {"name": REPORT_TOOL, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": call, "name": REPORT_TOOL, "content": told}]


def _is_report(row) -> bool:
    return ("kind" in row.keys()) and row["kind"] == "subagent"


def _as_history(row) -> list[dict]:
    """The messages one row replays as: its own, or for a background task's report a fenced tool result."""
    if _failed(row):
        return [{"role": "assistant", "content": _failed_marker(row)}]
    if _is_report(row):
        return report_messages(str(row["content"] or ""), row["id"], row["session_id"])
    return [{"role": row["role"], "content": row["content"]}]


def _history_without_compaction(rows: list, *, turns: int) -> tuple[tuple[dict, int | None], ...]:
    """The last `turns` turns, with anything before them named in one digest message rather than vanished — see the long comment on the digest below."""
    every = [r for r in rows if r["role"] in ("user", "assistant")
             and not _is_compaction_row(r)]
    kept = every[-(turns * 2):]
    out: list[tuple[dict, int | None]] = []

    # The dropped head is named: one bracketed context message of the questions' first lines, deterministic
    # since a model call per turn is the cost compaction avoids. The loop's checkpoint runs later, when the
    # budget binds.
    digest = _dropped_head_digest(every[:-(turns * 2)] if len(every) > turns * 2 else [])
    if digest:
        out.append(({"role": "user", "content": digest}, None))
    out.extend((m, r["id"]) for r in kept if _sayable(r) for m in _as_history(r))
    return tuple(out)


def _dropped_head_digest(dropped: list) -> str:
    """The clipped turns' first lines as one bracketed message, or "" when nothing was."""
    asked = [str(r["content"] or "").strip().splitlines()[0][:100]
             for r in dropped
             if r["role"] == "user" and (r["content"] or "").strip()]
    if not asked:
        return ""
    shown = asked[-12:]
    head = (f"[{len(asked)} earlier turn(s) are no longer replayed. "
            f"What was asked in them:]\n" + "\n".join(f"- {q}" for q in shown))
    if len(asked) > len(shown):
        head += f"\n- …and {len(asked) - len(shown)} earlier still"
    return head
