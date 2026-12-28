"""Wait, with a time limit, until a run's background tasks have ended or parked.

`wait_for` reads `runs.status` and nothing else. It never waits on delivery: `deliver_leg`
holds a report behind a live foreground turn, and the turn that joins IS that live turn, so a
join keyed on the thread's rows would wait for itself. It never waits on a person either: a task
parked on a card is returned as parked, with a line saying so.

Only the wall clock is spent while waiting. The text it returns counts toward the parent's
tokens like any other tool result. `answer` is what the `join` tool returns to the model.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from core.config import fence
from core.runs import cancel as cancel_mod
from core.security import rails
from core.agent.subagents import escalate as escalate_mod
from core.agent.subagents import reader as reader_mod
from core.agent.subagents import sources as sources_mod
from core.agent.subagents.delivery import report_text

__all__ = ["Joined", "wait_for", "answer", "answer_with_reports", "ended_since", "reported_by_join", "ended", "sections", "join_seconds", "poll_seconds", "reserve_seconds"]

#: Used when the policy has no `agent.max_join_seconds`: the longest one join waits.
_DEFAULT_JOIN_S = 900
#: Used when the policy has no `agent.join_reserve_seconds`: the turn's wall a join leaves unspent.
_DEFAULT_RESERVE_S = 120
#: Used when the policy has no `agent.join_poll_ms`: how often a join re-reads the runs.
_DEFAULT_POLL_MS = 1000

# Seams for the tests' fake clock.
_now = time.monotonic
_sleep = time.sleep


def join_seconds() -> float:
    """The longest one join waits: `agent.max_join_seconds`, else 900."""
    return float(rails.agent_optional_positive_int("max_join_seconds") or _DEFAULT_JOIN_S)


def reserve_seconds() -> float:
    """The wall time a join leaves the turn to read its result and answer:
    `agent.join_reserve_seconds`, else 120 (the answer call's own budget)."""
    return float(rails.agent_optional_positive_int("join_reserve_seconds")
                 or _DEFAULT_RESERVE_S)


def poll_seconds() -> float:
    """How long between reads of the runs: `agent.join_poll_ms`, else 1000."""
    return (rails.agent_optional_positive_int("join_poll_ms") or _DEFAULT_POLL_MS) / 1000.0


@dataclass(frozen=True)
class Joined:
    """One child as the join found it. `state` is "ended", "parked" (waiting on the owner) or
    "running" (still going when the wait stopped); `text` is what the parent is told.

    `stuck` is True for an ended child whose status is one of `escalate_mod.STUCK_STATUSES`.
    The caller sees that failed attempt. `stuck` does NOT promise a retry: one follows only for
    some light tasks (`escalate_mod.escalate_if_stuck` decides), so the text told to the model
    must say the task ended with an error and never that another attempt is coming."""
    trace_id: str
    state: str
    text: str
    stuck: bool = False
    title: str = ""


#: What a join says of a task that is not over; `ended_since` reads them back out of what the model was told.
_STILL_RUNNING = "still running when the wait ended"
_WAITING_ON_THE_OWNER = "waiting on the user to decide"


#: What the model is told of a task parked on a card. Only a tap on the card decides it (a parent must never tell the owner to "just say the word"). The
#: answer names it (a parent that leaves a task out of its answer drops it with no word).
_PARKED_LINE = ("It is paused on its own approval card until the user taps Allow or Don't allow there; a chat message does not approve it, so never ask "
                "the user to reply to let it go on. Its report lands in the chat after. Your answer names this task as waiting on its card and "
                "leaves its part open: never leave it out, and never fill its part in yourself.")


def _card_reason(conn: sqlite3.Connection, trace: str) -> str:
    """The sentinel's own reason on the card `trace` waits on, so the parent can say truly why it asks; "" when none can be read."""
    try:
        row = conn.execute("SELECT reason FROM approvals WHERE trace_id = ? AND decided_at IS NULL ORDER BY id DESC LIMIT 1", (trace,)).fetchone()
    except sqlite3.Error:
        return ""
    return " ".join(str(row[0] or "").split())[:400] if row is not None else ""


def _read(conn: sqlite3.Connection, parent_trace: str, children: Sequence[str]) -> list[Joined]:
    out = []
    for trace in children:
        row = conn.execute(
            "SELECT status, title, output, parent_trace_id, cancel_requested_by FROM runs WHERE trace_id = ?",
            (trace,)).fetchone()
        if row is None or row["parent_trace_id"] != parent_trace:
            raise ValueError(f"run {trace} is not a background task of run {parent_trace}")
        name = row["title"] or "a background task"
        if row["status"] in cancel_mod.UNSETTLED:
            out.append(Joined(trace, "running", f"Background · {name} · {_STILL_RUNNING}."))
        elif row["status"] in cancel_mod.PARKED:
            why = _card_reason(conn, trace)
            out.append(Joined(trace, "parked", f"Background · {name} · {_WAITING_ON_THE_OWNER}" + (f". Its card says why it asks: {why}" if why else ".")))
        else:
            out.append(Joined(trace, "ended", report_text(
                row["title"] or "", row["status"], row["output"] or "", trace,
                sources=sources_mod.fetched(conn, trace),
                reader=reader_mod.received(conn, trace), stopped_by=row["cancel_requested_by"]),
                stuck=row["status"] in escalate_mod.STUCK_STATUSES, title=name))
    return out


def wait_for(conn: sqlite3.Connection, parent_trace: str, children: Sequence[str], *,
             seconds_left: float, stopped: Callable[[], bool]) -> list[Joined]:
    """Each child of `parent_trace`, as soon as every one has ended or parked.

    The wait is bounded by `min(join_seconds(), seconds_left)`; `seconds_left` is the parent's
    remaining wall time. `stopped()` is read at each poll and ends
    the wait at once with the states as they are. A child that is not a task of `parent_trace`
    raises `ValueError` naming it, before any wait, so a join cannot read another run's report.
    """
    limit = _now() + min(join_seconds(), seconds_left)
    poll = poll_seconds()
    while True:
        found = _read(conn, parent_trace, children)
        if all(j.state != "running" for j in found):
            return found
        remaining = limit - _now()
        if remaining <= 0 or stopped():
            return found
        _sleep(min(poll, remaining))


#: What the model is told when the turn started no background task: the answer to the owner must not read as if it had fanned out.
_NONE_STARTED = ("Nothing to join: no background tasks were started in this turn, so nothing ran in parallel. "
                 "If the request asked for sub-agents, say in your answer that you did the work yourself.")


def _children_of(conn: sqlite3.Connection, parent_trace: str) -> list[str]:
    return [r["trace_id"] for r in conn.execute(
        "SELECT trace_id FROM runs WHERE parent_trace_id = ? ORDER BY started_ts, trace_id",
        (parent_trace,))]


def _told(joined: Joined) -> str:
    """What the parent is told of one child: the platform's own sentence while it is not over, and its report fenced as data once it is (`fence.report`:
    what a task brought back is words from outside whatever the task was, so it never rides as the model's own)."""
    return fence.report(joined.text) if joined.state == "ended" else joined.text


def answer(conn: sqlite3.Connection, parent_trace: str, arguments: dict, *,
           seconds_left: float | None, stopped: Callable[[], bool]) -> tuple[str, str | None]:
    """The `join` tool's result: `(text, reason)`, `reason` None unless the call failed. `answer_with_reports` is the same call and says which reports it held."""
    text, reason, _ = answer_with_reports(conn, parent_trace, arguments, seconds_left=seconds_left, stopped=stopped)
    return text, reason


def answer_with_reports(conn: sqlite3.Connection, parent_trace: str, arguments: dict, *, seconds_left: float | None,
                        stopped: Callable[[], bool]) -> tuple[str, str | None, tuple[tuple[str, str, str], ...]]:
    """`(text, reason, reports)`: the `join` tool's result and the reports it hands the model, `(task's run id, title, words)` for each task that has ended and none for one still going or parked.
    THE REPORTS ARE WORDS FROM OUTSIDE WHATEVER THE TASK WAS (`_told` fences them), and a join is the one way they reach a turn with no console delivery between: the loop tells the sentinel of them
    (`core.agent.reads`) before the model is shown the text. A call that failed names none.

    `arguments["tasks"]` is the ids to wait for; omitted, every task this turn started. A run
    that is not this turn's task refuses the whole call, before any wait, naming the id.
    `seconds_left` None is a caller with no run-level limit: the policy's join limit alone.
    Otherwise the wait stops `reserve_seconds()` short of it, because a join that spends the
    turn's whole wall has the turn ended `budget_exceeded` before the model reads the result."""
    asked = arguments.get("tasks")
    if asked is not None and (not isinstance(asked, list)
                              or not all(isinstance(t, str) and t for t in asked)):
        return "join takes `tasks` as a list of task ids, or nothing for all of them.", \
            "malformed_call", ()
    ids = list(dict.fromkeys(asked)) if asked else _children_of(conn, parent_trace)
    if not ids:
        return _NONE_STARTED, None, ()
    try:
        found = wait_for(conn, parent_trace, ids, stopped=stopped,
                         seconds_left=join_seconds() if seconds_left is None
                         else max(0.0, seconds_left - reserve_seconds()))
    except ValueError as exc:
        return str(exc), "not_run", ()
    parts = []
    for j in found:
        lines = [f"[{j.trace_id}]"]
        if j.stuck:
            # The failure leads the section: a combined answer that only learns of it
            # after the report's body presents that half as done.
            lines.append("This task ended with an error.")
        lines.append(_told(j))
        if j.state == "running":
            lines.append("Its report will land in the chat when it is done.")
        elif j.state == "parked":
            lines.append(_PARKED_LINE)
        parts.append("\n".join(lines))
    failed = [f"[{j.trace_id}]" for j in found if j.stuck]
    if failed:
        parts.append(f"Failed: {', '.join(failed)}. Name each in your combined answer and say what is missing from it.")
    return "\n\n".join(parts), None, tuple((j.trace_id, j.title, j.text) for j in found if j.state == "ended")


#: The tool whose earlier results `_last_joined` reads back.
_TOOL = "join"
_SECTION = re.compile(r"^\[([^\]\n]+)\]\n", re.MULTILINE)


def ended_since(conn: sqlite3.Connection, parent_trace: str, messages: Sequence[dict]) -> str:
    """What the model must be told when its turn comes back after waiting on the owner: the background tasks a `join` told it were not over (still running, or waiting
    on a card) and that are over now, each with the report the join would have given. "" when there is nothing to correct.

    A turn paused on its own card keeps the history it paused with, so a closing sentence written after the owner's tap says what the join said, "still waiting", of a
    task whose own card the owner has since answered and which has finished. `messages` is that history; only a task a join named as not over, last, is told of."""
    last = _last_joined(messages)
    ours = set(_children_of(conn, parent_trace))
    open_then = [trace for trace, was_open in last.items() if was_open and trace in ours]
    if not open_then:
        return ""
    found = [j for j in _read(conn, parent_trace, open_then) if j.state == "ended"]
    if not found:
        return ""
    return ("While this waited for the user, a background task you were told was not over has ended. "
            "What you were told of it before is out of date:\n\n" + sections(found))


def _last_joined(messages: Sequence[dict]) -> dict[str, bool]:
    """`{task: still open}` for each task a `join` in `messages` named, as the last join that named it said."""
    last: dict[str, bool] = {}
    for message in messages:
        if message.get("role") != "tool" or message.get("name") != _TOOL:
            continue
        content = str(message.get("content") or "")
        marks = list(_SECTION.finditer(content))
        for n, mark in enumerate(marks):
            body = content[mark.end():(marks[n + 1].start() if n + 1 < len(marks) else len(content))]
            last[mark.group(1)] = _STILL_RUNNING in body or _WAITING_ON_THE_OWNER in body
    return last


def reported_by_join(messages: Sequence[dict]) -> set[str]:
    """The tasks whose report a `join` in `messages` already handed the model: the last join that named each found it over."""
    return {trace for trace, still_open in _last_joined(messages).items() if not still_open}


def ended(conn: sqlite3.Connection, parent_trace: str, children: Sequence[str]) -> list[Joined]:
    """Each of `children` as a join would find it now, without waiting: only those that have ended."""
    return [j for j in _read(conn, parent_trace, children) if j.state == "ended"]


def sections(found: Sequence[Joined]) -> str:
    """Ended tasks as a join tells them: each under its id, a failure said first, the report fenced as data."""
    return "\n\n".join(f"[{j.trace_id}]\n" + ("This task ended with an error.\n" if j.stuck else "") + _told(j) for j in found)
