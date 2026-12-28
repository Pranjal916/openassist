"""The task text the critic judges a held call against: the conversation's goal, not one turn's words.

A follow-up turn is often one word ("?" nudging a held answer). Judged against that, every call in
the turn "was not asked for" and the critic challenged a fetch the owner had asked for two turns
earlier. So the line is the compiled spec's goal when it says something, else the last substantive
user message on the visible branch (the walk `core.sessions.thread.history` does), with this turn's
own words appended when they add any. The owner's last few asks before it ride on their own line, marked context and not the task
(`EARLIER_ASKS`, each clipped to `EARLIER_CHARS`): "restart them" names its target only through the message before it.

`done_for` is what the run did, by tool and outcome, and where `fetch_source` put code in it or an earlier run of the chat. No tool output
reaches the reviewer: only the platform's own lines around the fence, matched to a path's characters (`_FETCHED`, `_LANDED`).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3

from core.config import fence
from core.sessions import store as sessions_store

__all__ = ["MIN_WORDS_ENV", "DEFAULT_MIN_WORDS", "EARLIER_ASKS", "EARLIER_CHARS", "DONE_STEPS", "EARLIER_FETCHES", "task_for", "done_for"]

#: A message with fewer words than this is a nudge ("?", "go on"), not a task. Read from the
#: environment at each call, so a deploy can move it without code.
MIN_WORDS_ENV = "OPENASSIST_CRITIC_GOAL_MIN_WORDS"
DEFAULT_MIN_WORDS = 3
_WORD = re.compile(r"\w+")
#: The user rows that are the owner's words: an ordinary question, and a message sent while a run went. A follow-up's question is the system's.
_OWN_KINDS = (None, "steer")
#: How many of the owner's earlier asks in the chat ride beside the turn's own, and how much of each: the local reviewer's prompt stays small.
EARLIER_ASKS = 2
EARLIER_CHARS = 300
#: How many of the run's earlier steps the reviewer reads, newest kept: a few lines, so the local reviewer's prompt stays small.
DONE_STEPS = 10
#: How many fetch_source results of the chat's earlier runs ride before them, newest kept, from at most `_EARLIER_RUNS` runs: a follow-up turn
#: works in the folder an earlier turn fetched.
EARLIER_FETCHES = 3
_EARLIER_RUNS = 20


def _min_words() -> int:
    try:
        return max(1, int(os.environ.get(MIN_WORDS_ENV, "") or DEFAULT_MIN_WORDS))
    except ValueError:
        return DEFAULT_MIN_WORDS


def _words(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


def task_for(conn: sqlite3.Connection, trace_id: str | None, prompt: str = "") -> str:
    """The `task:` line for a call held in `trace_id`; `prompt` is this turn's own words."""
    row = conn.execute(
        "SELECT r.conversation_id, r.compiled_spec, r.raw_prompt, r.task, r.anchor_message_id, m.kind AS asked_kind FROM runs r "
        "LEFT JOIN messages m ON m.id = r.anchor_message_id WHERE r.trace_id = ?",
        (trace_id,)).fetchone() if trace_id else None
    # A RUN WHOSE QUESTION IS NO WORD OF THE OWNER'S (a parent's follow-up turn answers the system's line, `core.agent.subagents.followup`) is judged against
    # the owner's last request alone: neither its own line nor a goal compiled from it.
    theirs = not (row and row["asked_kind"] not in _OWN_KINDS)
    current = (prompt or (row and (row["raw_prompt"] or row["task"])) or "").strip() if theirs else ""
    floor = _min_words()
    goal = ""
    if theirs and row and row["compiled_spec"]:
        try:
            goal = str((json.loads(row["compiled_spec"]) or {}).get("goal") or "").strip()
        except (ValueError, AttributeError):
            goal = ""
    if not (row and row["conversation_id"]):
        # A RUN IN NO CONVERSATION (a scheduled task, a job): its compiled goal stands in for a prompt too short to say what it is for.
        return goal if len(_words(current)) < floor and len(_words(goal)) >= floor else current
    asks = _owner_asks(conn, row, floor)
    if len(_words(goal)) < floor:
        goal = "" if len(_words(current)) < floor else current
        if not goal and asks:
            goal = asks[-1]
    if not goal:
        return current
    task = goal
    if current and set(_words(current)) - set(_words(goal)):
        task = f"{goal} (this turn: {current})"
    earlier = [_clip(ask) for ask in asks if ask not in (goal, current)][-EARLIER_ASKS:]
    if earlier:
        # ITS OWN LINE, after the task's: the reviewer's `task:` line stays this turn's words, whole (`test_critic`'s whole-task wall).
        task += "\n(context only, not the task: earlier in this chat the owner asked " + "; ".join(f'"{ask}"' for ask in earlier) + ")"
    return task


def _owner_asks(conn: sqlite3.Connection, row: sqlite3.Row, floor: int) -> list[str]:
    """The owner's substantive messages on the visible branch up to and including the run's own, oldest first: never a message sent after it."""
    path = list(sessions_store.head_path(conn, row["conversation_id"]))
    ids = [message["id"] for message in path]
    if row["anchor_message_id"] in ids:
        path = path[:ids.index(row["anchor_message_id"]) + 1]
    return [message["content"].strip() for message in path
            if message["role"] == "user" and message["kind"] in _OWN_KINDS and len(_words(message["content"])) >= floor]


def _clip(text: str) -> str:
    return text if len(text) <= EARLIER_CHARS else text[:EARLIER_CHARS].rstrip() + "…"


#: `fetchsource.perform`'s first line and its unpack note, both outside the fence: a source and a path, never a sentence.
_FETCHED = re.compile(r"\AFetched ((?:github|pypi|npm):[\w.@/=<>!~^+-]{1,120}) into your workspace", re.ASCII)
# Only the first note line after the fence is read: fetch_source writes it, and a refusal's error text that follows
# "It was not unpacked:" can never supply a path, because that line is never searched for "Unpacked to".
_LANDED = re.compile(r"Unpacked to (/[\w./+-]{1,200}) \(|It was not unpacked: .*It is the archive (sources/[\w.+-]{1,200}),", re.ASCII)
_NAME = re.compile(r"[^\w.-]")
_OUTCOMES = {"ok": "ran", "error": "ran and failed", "denied": "refused by policy", "challenged": "not run (challenged)",
             "needs_approval": "waiting for approval"}


def done_for(conn: sqlite3.Connection | None, trace_id: str | None, skip_span: str | None = None) -> str:
    """The run's earlier tool steps, one line each (`tool: outcome`), the call under review (`skip_span`) left out, after the fetch_source
    results of the chat's earlier runs (`_earlier`); "" when there are none."""
    if conn is None or not trace_id:
        return ""
    try:
        steps = _steps(conn, [trace_id], skip_span)
        earlier = _earlier(conn, trace_id)
    except sqlite3.Error:
        return ""
    return "\n".join([f"earlier in this chat: {line}" for line in earlier] + [_step(*step) for step in steps[-DONE_STEPS:]])


def _steps(conn: sqlite3.Connection, traces: list[str], skip_span: str | None = None, tool: str | None = None) -> list[tuple[str, str, str]]:
    """`(tool, status, output)` per call of `traces`, oldest run first: the last status of each call, the output only fetch_source's."""
    marks = ",".join("?" * len(traces))
    rows = conn.execute(
        "SELECT e.trace_id, e.span_id, e.tool, e.status, o.output FROM events e LEFT JOIN tool_outputs o ON o.trace_id = e.trace_id "
        f"AND o.event_id = e.id AND e.tool = 'fetch_source' LEFT JOIN runs r ON r.trace_id = e.trace_id WHERE e.trace_id IN ({marks}) "
        f"AND e.kind = 'tool_call' {'AND e.tool = ? ' if tool else ''}ORDER BY r.started_ts, e.id", (*traces, *([tool] if tool else []))).fetchall()
    steps: dict[tuple[str, str], tuple[str, str, str]] = {}
    for trace, span, name, status, output in rows:
        if span and span != skip_span:
            kept = steps.pop((trace, span), ("", "", ""))
            steps[(trace, span)] = (str(name or ""), str(status or ""), str(output or "") or kept[2])
    return list(steps.values())


def _earlier(conn: sqlite3.Connection, trace_id: str) -> list[str]:
    """Where fetch_source put code in the newest of the chat's runs started before this one, oldest first, `EARLIER_FETCHES` at most. A run
    in no chat has none: runs that share no conversation share no folder."""
    run = conn.execute("SELECT conversation_id, started_ts FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if not (run and run[0]):
        return []
    traces = [row[0] for row in conn.execute(
        "SELECT trace_id FROM runs WHERE conversation_id = ? AND started_ts <= ? AND trace_id != ? ORDER BY started_ts DESC LIMIT ?",
        (run[0], run[1], trace_id, _EARLIER_RUNS))]
    fetched = [_step(*step) for step in _steps(conn, traces, tool="fetch_source") if step[1] == "ok"] if traces else []
    return [line for line in fetched if line.startswith("fetch_source ")][-EARLIER_FETCHES:]


def _step(tool: str, status: str, output: str) -> str:
    name, said = _NAME.sub("_", tool)[:48], _OUTCOMES.get(status, _NAME.sub("_", status)[:32])
    if name != "fetch_source" or status != "ok" or not (fetched := _FETCHED.match(output)):
        return f"{name}: {said}"
    after = fence.spans(output)
    note = next((line for line in output[after[2] if after else len(output):].splitlines() if line.strip()), "")
    landed = _LANDED.match(note.strip())
    where = (f"unpacked to {landed[1]}" if landed[1] else f"saved as {landed[2]}") if landed else "saved under sources/"
    return f"fetch_source {fetched[1]}: {where}"
