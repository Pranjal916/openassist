"""What a run on the owned loop writes down about what it did: rows about calls, no decisions.

Helpers take a connection rather than carrying one: `run_together` runs read-only tools on pool threads with
their own connections.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from core import runtime
from core.db.tool_input import INPUT_CAP, cap_input, redacted_tool_input
from core.inference.toolsummary import summarise
from core.runs import kept as kept_mod
from core.util.plural import plural
from core.types import LOADED, Event

__all__ = ["STALLED", "approval_id_for", "conversation_of", "plugin_tools_listed", "tool_event", "LOADED", "cap_input", "INPUT_CAP",
           "what_ran", "exit_of", "redacted_tool_input", "parsed_tool_input",
           "TOOL_FAILURES", "ToolResult", "recorded"]

#: Why an executed call failed, a value a reader branches on, not prose. `exception`: the tool raised.
#: `timeout`: no answer in budget. `http_error`: a fetch got 4xx/5xx. `not_run`: not performed (the gateway
#: did not act or refused a resumed tap, or a `spawn` this run may not make). `search_refused`: the engine
#: refused. `malformed_call`: nothing to run. `runner_unavailable`: no runner for `bash` (`core.sandbox.runner`);
#: `runner_refused`: no or bad signed ticket (L2). `not_found`/`ambiguous`: the named path or line is missing
#: or matches more than one, store unchanged. `unrecorded`: answer withheld because the sentinel could not be
#: told (`core.agent.reads`). `room_unavailable`: the rooms broker failed. `credential_*`, `folder_missing`,
#: `folder_not_allowed`: see `core.runs.notices`. `folder_read_only[_outside]`: a write refused before any
#: card on a read-only folder (`core.tools.folders.read_only_hit`). `folder_not_given`: path in no given
#: folder. `folder_elsewhere`: a given folder by its own name (`notices.granted_at`). Not here: an honest
#: empty search, or a run-ending failure (`_terminal`). `tool_outputs.reason` has no CHECK: this tuple is the
#: vocabulary.
TOOL_FAILURES = ("exception", "timeout", "http_error", "not_run", "search_refused",
                 "malformed_call", "runner_unavailable", "runner_refused", "not_found",
                 "ambiguous", "unrecorded",
                 "credential_missing", "credential_refused", "folder_missing", "folder_not_allowed", "room_unavailable",
                 "folder_read_only", "folder_read_only_outside", "folder_not_given", "folder_elsewhere")

# `LOADED` (a held-back plugin tool's row status) is `core.types.LOADED`, re-exported for the loop.


@dataclass(frozen=True)
class ToolResult:
    """What one executed call gave back: the text the model sees, and why it failed, if it
    did. `reason` is None for a call that worked, else one of `TOOL_FAILURES`."""

    text: str
    reason: str | None = None
    #: Whether the call ran inside a real isolation boundary: `False` for `bash` on the
    #: compose lane and the host lane (`core.sandbox`), `None` for a tool with no such claim.
    isolated: bool | None = None
    #: Which session box ran the call: its id, set only on a call whose sandbox driver said it
    #: ran in one (`core.sandbox`), `None` on every other lane and tool.
    box: str | None = None
    #: Background task reports this result hands the model, `(run id, title, words)`, set only by `join`. The
    #: loop tells the sentinel before the model sees them (`core.agent.reads`). Never stored.
    reports: tuple[tuple[str, str, str], ...] = ()
    #: A shell command's exit code, set by `bash` on a command that ran. Non-zero makes the row `error`; the
    #: model's text and `reason` stay as they were, so the prompt is unchanged.
    exit: int | None = None
    #: The wall time the tool itself ran, in ms, set by `core.agent.toolbox.perform` around the call. A measurement of the call, not
    #: part of what it gave back, so two results are equal however long each took.
    ran_ms: int | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.reason is not None and self.reason not in TOOL_FAILURES:
            raise ValueError(f"{self.reason!r} is not one of {TOOL_FAILURES}")


def recorded(result: ToolResult) -> dict:
    """`status`, `says` and `reason` for an executed call's event: `error` iff a reason or a non-zero exit.

    A failure without a sentence is refused: the sink keeps `tool_outputs` only for a non-empty `says`, so a
    silent failure would lose its reason.
    """
    says = "" if result.text is None else str(result.text)
    extra = {} if result.isolated is None else {"isolated": result.isolated}
    if result.box is not None:
        extra["box"] = result.box
    extra.update({key: value for key, value in (("exit", result.exit), ("ran_ms", result.ran_ms)) if value is not None})
    if result.reason is None:
        return {"status": "ok" if result.exit in (0, None) else "error", "says": says, "reason": None, **extra}
    if not says.strip():
        raise ValueError(f"a {result.reason} failure carries no sentence to show anyone")
    return {"status": "error", "says": says, "reason": result.reason, **extra}

#: `cap_input`, `INPUT_CAP` and `redacted_tool_input` live in `core.db.tool_input` (`core.db.events` needs
#: them); re-exported here for `__all__`.


def parsed_tool_input(text: str | None):
    """`redacted_tool_input`'s string read back for the API and run tree. `None` when nothing was stored
    (unlike `{}`, no arguments); the raw string when `cap_input`'s truncation made it invalid JSON.
    """
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def approval_id_for(conn, trace_id: str, span_id: str) -> str | None:
    """The approval this call resumes under, as a string for `safe_write`: newest first, since a retried run
    can hold a span more than once.
    """
    row = conn.execute(
        "SELECT id FROM approvals WHERE trace_id = ? AND span_id = ? AND decided_at IS NOT NULL"
        " ORDER BY id DESC LIMIT 1", (trace_id, span_id)).fetchone()
    return str(row[0]) if row else None


def conversation_of(conn, trace_id: str) -> str:
    """The chat this run answers (`runs.conversation_id`, written at launch), threaded into every tool call so
    a memory search never quotes the conversation back at it. A job run gets "", which excludes nothing.
    """
    try:
        row = conn.execute(
            "SELECT conversation_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0] or "") if row is not None else ""


def plugin_tools_listed(conn, trace_id: str, search: str = "", loaded_in: Callable[[str], Sequence[str]] = lambda said: ()) -> list[list[tuple[str, bool]]]:
    """Each run of this run's conversation, oldest first and this one last, with the plugin tools it put in
    its list in that order, each `(wire, called)`: a call by wire name (a `LOADED` one counts) and, not called, what each `search` answer
    loaded (`loaded_in` reads it). [] with no conversation or an unreadable ledger. A run that holds tools back
    offers these after its pins (`core.tools.discovery.pinned`): servers drop unlisted calls."""
    chat = conversation_of(conn, trace_id)
    if not chat:
        return []
    try:
        rows = conn.execute(
            "SELECT e.trace_id, e.tool, o.output FROM events e LEFT JOIN tool_outputs o ON o.event_id = e.id "
            "WHERE e.kind = 'tool_call' AND (e.tool LIKE 'mcp\\_\\_%' ESCAPE '\\' OR e.tool = ?) "
            "AND e.trace_id IN (SELECT trace_id FROM runs WHERE conversation_id = ?) ORDER BY e.ts, e.id", (search, chat)).fetchall()
    except sqlite3.Error:
        return []
    runs: dict[str, list[tuple[str, bool]]] = {}
    for trace, tool, said in rows:
        runs.setdefault(trace, []).extend([(wire, False) for wire in loaded_in(said or "")] if tool == search else [(tool, True)])
    return [*(tools for trace, tools in runs.items() if trace != trace_id), runs.get(trace_id, [])]


def tool_event(call, task, ctx, parent: str, began: float, *, allowed: int | None,
               status: str, provider: str, model: str, tier: str, says: str = "",
               reason: str | None = None, isolated: bool | None = None,
               box: str | None = None, hosts: tuple[str, ...] | None = None,
               source: int | None = None, exit: int | None = None,
               ran_ms: int | None = None) -> Event:
    """One tool call's row. `began` is this call's own start, not the run's, so latency measures the call."""
    return Event(
        trace_id=ctx.trace_id,
        # The model's own call id, as the Claude path uses `tool_use_id`, so the gateway's audit line joins
        # here.
        span_id=call.id,
        parent_id=parent,
        kind="tool_call",
        provider=provider,
        model=model,
        tier=tier,
        tool=call.name,
        ns=task.ns,
        allowed=allowed,
        latency_ms=int((time.monotonic() - began) * 1000),
        status=status,
        # What it was asked to do: the same redacted summary line the Claude path carries.
        input_summary=summarise(call.name, call.arguments),
        # The arguments themselves; the sink caps and redacts them into `tool_inputs` (migration 086).
        tool_input=call.arguments or {},
        # WHOLE, AS THE MODEL RECEIVED IT: the trace is what the model saw, and recall reads it.
        says="" if says is None else str(says),
        # WHY IT FAILED, beside what it said — `recorded` sets the pair together.
        reason=reason,
        isolated=isolated,
        box=box,
        hosts=hosts,
        source=source,
        exit=exit,
        ran_ms=ran_ms,
    )


#: The shell result opens with `exit N` (`core/agent/toolbox.py`); the fetch result with `Source:`, redirect
#: or `Title:` and the untrusted-data warning, or `Fetch failed: HTTP ...`. Neither header is what ran.
_EXIT_LINE = re.compile(r"^exit -?\d+$")
_FETCH_HEAD = re.compile(
    r"^(Source: .*|\(redirected to .*\)|Title: .*|This arrived from outside\b.*|"
    r"Fetch failed: HTTP \d{3}\b.*)$")


def exit_of(tool: str | None, says: str | None, recorded: int | None = None) -> int | None:
    """A shell call's exit code: the one recorded with the row (migration 167), else off the `exit N` line our own `bash`
    writes first, for a row older than that; None for any other call."""
    if recorded is not None:
        return recorded
    if tool != "bash" or not says:
        return None
    first = says.split("\n", 1)[0].strip()
    return int(first[5:]) if _EXIT_LINE.match(first) else None


#: How many steps the sentence names before it counts the rest.
_NAMED_STEPS = 3


def _one_step(tool: str, arguments: dict, output: str) -> str:
    lines = [line for line in str(output or "").splitlines()]
    if tool == "bash":
        body = lines[1:] if lines and _EXIT_LINE.match(lines[0].strip()) else lines
        body = body[1:] if body and body[0].startswith("[FAILED") else body       # `core.agent.bash.exit_header`'s second line
        body = [] if [b.strip() for b in body] == ["(no output)"] else body
        while body and not body[-1].strip():
            body.pop()
        command = " ".join(str(arguments.get("command") or "").replace("`", "'").split())
        command = command if len(command) <= 80 else command[:79] + "…"
        return f"I ran `{command}` ({plural(len(body), 'line')})"
    if tool == "web_fetch":
        body = lines
        while body and _FETCH_HEAD.match(body[0].strip()):
            body = body[1:]
        host = urlsplit(str(arguments.get("url") or "")).hostname or "a page"
        return f"I fetched {host} ({plural(len(' '.join(body).split()), 'word')})"
    if tool == "web_search":
        query = " ".join(str(arguments.get("query") or "").replace("`", "'").split())
        query = query if len(query) <= 80 else query[:79] + "…"
        found = sum(1 for line in lines if " · http" in line)
        return f"I searched for `{query}` ({plural(found, 'result')})"
    return f"{tool} ran"


def what_ran(steps: list[tuple[str, dict, str]]) -> str:
    """One sentence naming the tools a turn already ran (`I ran `ls -la` (14 lines)`), from
    `(tool, arguments, output)` in order, or "". It prefixes a failed turn's line: what ran, then the failure.
    """
    if not steps:
        return ""
    named = [_one_step(tool, arguments or {}, output) for tool, arguments, output
             in steps[:_NAMED_STEPS]]
    rest = len(steps) - len(named)
    if rest:
        named.append(f"{plural(rest, 'more step')} ran")
    return ", then ".join(named)


#: A turn whose model went quiet twice: one plain sentence, the provider's own line in brackets, and the way on.
STALLED = "The model stopped responding ({said}). Nothing was lost; Retry asks it again."


def exhausted_ending(steps: list[tuple[str, dict, str]], human: str, detail: str = "") -> str:
    """The text a turn ends on when the model could not compose its answer: `human` first, then, when tools
    ran, what they did and returned (capped at `runtime.kept_output_chars`). The thread draws the first
    paragraph as the failure and folds the rest behind Details; retry is the thread's button. `detail` (the
    chain's account) is the second paragraph, folded behind Why. No steps and no detail: `human` alone.
    """
    head = [human, detail] if detail and detail != human else [human]
    if not steps:
        return kept_mod.scrubbed("\n\n".join(head))
    cap = runtime.kept_output_chars()
    out = [*head, f"{what_ran(steps)} but could not compose the answer."]
    for tool, arguments, output in steps[:_NAMED_STEPS]:
        body = str(output or "").strip()
        if body:
            shown = f"{body[:cap]}{'…' if len(body) > cap else ''}"
            # Fenced, so untrusted tool text renders verbatim in the Markdown thread; the fence outruns any
            # backtick run inside, so the text cannot close it.
            fence = "`" * max(3, max((len(r) for r in re.findall(r"`+", shown)), default=0) + 1)
            out.append(f"{_one_step(tool, arguments or {}, output)}:\n{fence}\n{shown}\n{fence}")
    # A TOOL'S WORDS ARE A PAGE'S: the line that leads the words a turn had written (`core.runs.kept`) must not stand in them.
    return kept_mod.scrubbed("\n\n".join(out))
