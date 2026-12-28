"""`/compact`: the engine called by the owner. The conversation is replayed as a run would be handed it, rung 2 writes the checkpoint, and the result is written the way a pass in a
run is: a transcript snapshot anchored on the newest question (a replay starts from it) and a divider row for the thread. Busy is the route's 409; nothing here runs a turn."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import time
from collections.abc import Callable, Sequence
from typing import Any

from core.compaction.adapters import loop as loop_adapter
from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.app import engine
from core.compaction.domain import checkpoint, numbers, units
from core.compaction.ports import Summariser
from core.config.compaction import CHARS_PER_TOKEN
from core.db.events import SqliteEventSink
from core.inference import model as model_mod
from core.inference.window import window_for
from core.obs import log as obslog
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from core.settings.budget import budget_remaining
from core.types import MEMORY_NS, Caps, Event, new_id, now_ms

__all__ = ["compact"]

#: The slug the wire has always carried for it (`frontend/src/surfaces/chat/compact.ts`).
_NOT_SMALLER = ("not smaller", "not-smaller")


def _summariser(conn: sqlite3.Connection, trace_id: str, reserve: int, tools: list[dict[str, Any]], think: bool | None) -> tuple[Summariser | None, str | None, Any]:
    """`(summariser, model, client)` on the conversation's chat model, or the owner's `summariser` role; `(None, None, None)` when neither can be reached. The request carries `tools`
    and the `think` of the conversation's last call, so a cloud provider reads the cache that call wrote."""
    try:
        client, model = loop_adapter.chosen(model_mod.client_for("chat"), model_mod.chat_model()[1], budget=budget_remaining(conn))
    except Exception:                                                        # noqa: BLE001 -- "no summariser" is an expected, reported outcome
        return None, None, None
    return (ModelSummariser(client, model, ns=MEMORY_NS, trace_id=trace_id, tools=tools, think=think, timeout_s=loop_adapter.policy().seconds, thinking=reserve,
                            window=window_for(model, provider=getattr(client, "provider", None)), conn=conn), model, client)


def _boundary(rows: list[int | None], tail: int) -> int | None:
    """The thread row just before the kept tail: what the divider says it stands in for."""
    for at in range(min(tail, len(rows)) - 1, -1, -1):
        if rows[at] is not None:
            return rows[at]
    return None


def _summary_text(messages: list[dict[str, Any]]) -> str:
    return next((str(m.get("content") or "") for m in messages if checkpoint.is_summary(m)), "")


#: What asks the sentinel to sign a manual pass's summary: `(what it folded, session id, the pass's run id, the summary's words)` to the origin to store on it, or None. Handed in by the caller, because this
#: package imports neither the loop nor the sentinel's client (`core.agent.loop.threadorigin.vouch_folded_summary`).
Vouch = Callable[[Sequence[dict[str, Any]], str, str, str], "dict[str, Any] | None"]


def _signed(result: engine.Result, messages: list[dict[str, Any]], vouch: Vouch | None, session_id: str, trace_id: str) -> list[dict[str, Any]]:
    """`result.messages` with the checkpoint's origin replaced by the sentinel's receipt over its words, where `vouch` gets one. THE CHECKPOINT KEEPS THE ORIGIN THE ENGINE GAVE IT (no receipt: outside
    text on its replay) whenever there is no door, no sentinel, or the sentinel will not sign, so a failure here costs a warning on the next turn and never a wrong claim."""
    out = list(result.messages)
    if vouch is None:
        return out
    at = next((i for i, m in enumerate(out) if checkpoint.is_summary(m) and isinstance(m.get("origin"), dict) and not m["origin"].get("receipt")), None)
    if at is None:
        return out
    origin = vouch(messages[1:result.tail], session_id, trace_id, str(out[at].get("content") or ""))
    if origin is not None:
        out[at] = {**out[at], "origin": {**origin, "role": "user"}}
    return out


def compact(conn: sqlite3.Connection, session_id: str, *, system: dict[str, Any], reserve: int, instructions: str = "", tools: list[dict[str, Any]] | None = None,
            think: bool | None = None, summariser: Summariser | None = None, vouch: Vouch | None = None) -> dict[str, Any]:
    """`{compacted, before, after, trigger: "manual", trace_id?, message_id?, reason?, folded?}`; `folded` rides on `reason: "too short"`, the tokens a summary would replace. `system` is the system message, `tools` the list and `think` the setting of the conversation's last call
    and `reserve` the tokens kept back for the answer, all read by the caller (this package does not import the loop or the context). `instructions` are the owner's words after
    `/compact`: the focus of the one request, never stored as the owner's words. `summariser` stands in for the model, for a test. `vouch` asks the sentinel to sign the checkpoint when what it
    folded is known clean (`Vouch`): a pass has no run and so no run ledger to say so."""
    tools = tools or []
    entries = sessions_mod.history_entries(conn, session_id)
    messages = [system, *(d for d, _ in entries)]
    rows: list[int | None] = [None, *(i for _, i in entries)]
    estimate = units.estimate_tokens(messages)
    refused = {"compacted": False, "before": estimate, "after": estimate, "trigger": "manual"}
    anchor = next((i for (d, i) in reversed(entries) if d.get("role") == "user" and i is not None), None)
    if anchor is None:
        return {**refused, "reason": "nothing to compact"}
    sizes = numbers.sizes(None, reserve=reserve)
    tail = engine.kept_tail(messages, sizes.tail, "manual")
    if tail <= 1:
        return {**refused, "reason": "nothing to compact"}                     # known before anything is asked: the whole chat is the kept tail
    folds = engine.fold_tokens(messages, tail, sizes.owner_rows)
    if folds <= numbers.summary_target(folds, sizes.window):
        return {**refused, "reason": "too short", "folded": max(folds, 0)}     # a summary of so little would be no smaller, so none is asked
    trace_id = new_id()
    using, model, client = (summariser, getattr(summariser, "model", None), None) if summariser is not None else _summariser(conn, trace_id, reserve, tools, think)
    if using is None:
        return {**refused, "reason": "no summariser"}

    session = sessions_mod.get(conn, session_id)
    sink = SqliteEventSink(conn)
    began = time.monotonic()
    sink.start_run(trace_id, f"compact {session_id}", MEMORY_NS, (session.tier if session else "") or "", "compact", Caps(), now_ms(), model=model, source="compact")
    status, result = "error", None
    try:
        policy = loop_adapter.policy()
        # BOUND so the summary call's own row lands on THIS run rather than on a day's overhead trace.
        with obslog.bound_trace(trace_id):
            result = engine.run(engine.Request(messages=messages, window=window_for(model, provider=getattr(client, "provider", None)), reserve=reserve, caller="manual",
                                               instructions=instructions, held=len(json.dumps(tools)) // CHARS_PER_TOKEN, percent=policy.percent,
                                               max_prompt=policy.max_prompt, cap_percent=policy.cap_percent, redact=loop_adapter.redact), using)
        status = "ok"
    finally:
        record = result.record if result is not None else None
        _file(conn, sink, trace_id, record, model, getattr(client, "provider", None), session.tier if session else None, began, status)
    if record is None:
        return {**refused, "reason": _NOT_SMALLER[1] if result.reason in ("", _NOT_SMALLER[0]) else result.reason, "trace_id": trace_id}
    anchored = conn.execute("SELECT trace_id FROM messages WHERE id = ?", (anchor,)).fetchone()
    # UNDER THE QUESTION'S OWN RUN, so a replay that starts from the snapshot leaves out that run's answer rows, which the snapshot holds.
    keeper = blocks_mod.Keeper(conn, session_id, str(anchored["trace_id"] or "") if anchored is not None and anchored["trace_id"] else trace_id, anchor)
    keeper.snapshot(_signed(result, messages, vouch, session_id, trace_id) if record.rung == "summary" else result.messages)
    done = {"compacted": True, "before": record.before, "after": record.after, "trigger": "manual", "trace_id": trace_id}
    if record.rung != "summary":
        return done                            # a pass that only cut a result no window holds wrote no checkpoint, whatever an earlier one left in the replay: no divider row, and no old checkpoint written twice
    written = sessions_mod.append(conn, session_id, "assistant", _summary_text(result.messages), kind="compaction", compaction_boundary_id=_boundary(rows, result.tail))
    return {**done, "message_id": written.id}


def _file(conn: sqlite3.Connection, sink: SqliteEventSink, trace_id: str, record: Any, model: str | None, provider: str | None, tier: str | None, began: float,
          status: str) -> None:
    """ONE MODEL CALL, ONE ROW: when the summariser ran, its own call already wrote this trace's `model_call` row, and the record rides on that row, as an automatic pass's rides
    on the call after it. A synthetic event is the fallback when nothing real ran."""
    try:
        payload = dataclasses.asdict(record) if record is not None else None
        real = conn.execute("SELECT span_id FROM events WHERE trace_id = ? AND kind = 'model_call' ORDER BY id DESC LIMIT 1", (trace_id,)).fetchone() \
            if record is not None and record.summariser is not None else None
        if real is not None:
            with conn:
                conn.execute("INSERT OR REPLACE INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)",
                             (real["span_id"], trace_id, json.dumps(payload, separators=(",", ":"))))
        else:
            sink.emit(Event(trace_id=trace_id, span_id=new_id(), kind="model_call", provider=provider, model=model, tier=tier, ns=MEMORY_NS,
                            latency_ms=int((time.monotonic() - began) * 1000), status=status, compaction=payload))
    finally:
        sink.finish_run(trace_id, status, now_ms(), None)
