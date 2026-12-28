"""Plan mode's first leg: the model writes the plan the held-plan card shows (`core.agent.loop.hold`).

One leg on the turn's route, offered only `mode.READ_ONLY` tools; its numbered answer becomes the spec's
`steps`. Tools the turn is not offered are dropped from steps. It writes nothing, spends from the turn's
caps, and an unwritable plan leaves the card with the goal alone.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import replace

from core.agent.context import sources as sources_mod
from core.agent.loop import executors as executors_mod
from core.agent.loop import mode as mode_mod
from core.agent.subagents import spawn as spawn_mod
from core.types import Task

__all__ = ["write_plan", "parse_steps"]

log = logging.getLogger(__name__)
_STEP = re.compile(r"^\s*\d+[.)]\s+(.+?)\s*$")
#: A segment after a `|`: `tools: a, b`, or `asks: why` (a bare `asks` or `will ask` is an ask with no reason given).
_TOOLS_SEG = re.compile(r"^tools?\s*:\s*(.*)$", re.IGNORECASE)
_ASKS_SEG = re.compile(r"^(?:will\s+)?asks?\b[:\s,-]*(.*)$", re.IGNORECASE)
#: The older spellings on the step's own text: `... · leaves this machine, will ask` and `... · asks: why`.
_ASKS = re.compile(r"\s*·\s*(?:will\s+)?asks?\b[:\s,-]*(.*)$", re.IGNORECASE)
_WILL_ASK = re.compile(r"\s*·\s*(.+?)[,\s]*will ask\W*$", re.IGNORECASE)
_TAIL_ASK = re.compile(r"[,\s]*\bwill\s+asks?\W*$", re.IGNORECASE)
#: Bounds on names per step, names in the brief, and a reason's length, so a card stays a card.
_PER_STEP, _LISTED, _WHY_CHARS = 4, 120, 60
_BRIEF = (
    "Write the plan for the request below. Do not carry it out. You may read the user's notes "
    "with the read tools you are offered; nothing else is available to you.\n"
    "Answer with a numbered list and nothing else: one action per line, in the order you would "
    "take them. When a step will need the owner's tap (it leaves this machine, writes, sends or "
    "deletes), end that line with ` | asks: <why>`.\n")
_NAMING = (
    "When a step will call tools, end that line with ` | tools: <name>, <name>`, using only names "
    "from this list, exactly as written: ")


def _named(raw: str, known: frozenset[str]) -> list[str]:
    """The tools of one step's `| tools:` segment that the turn is offered, once each, in the order written."""
    found: list[str] = []
    for word in re.split(r"[\s,]+", raw):
        name = word.strip("`'\".;")
        if name in known and name not in found:
            found.append(name)
    return found[:_PER_STEP]


def _why(raw: str) -> str:
    """An ask's reason as one short line: `needs your tap` when none was given, cut at `_WHY_CHARS` with an ellipsis."""
    said = re.sub(r"[,\s]*will ask\W*$", "", raw, flags=re.IGNORECASE).strip(" .") or "needs your tap"
    return said if len(said) <= _WHY_CHARS else said[:_WHY_CHARS - 1].rstrip() + "…"


def _use_words(tools: list[str]) -> str:
    """A step that named only tools: `Use list directory and read text file`, the tools as a person says them."""
    said = [re.sub(r"[-_]+", " ", re.sub(r"^mcp__[^_].*?__", "", name)) for name in tools]
    return "Use " + (said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1])


def parse_steps(answer: str, known: frozenset[str] = frozenset(), reads: frozenset[str] = frozenset()) -> tuple[dict, ...]:
    """`{"text", "asks"}` for each numbered line of `answer` (plus `"tools"`), or empty with no steps.

    Parts after `|` in any order (`tools: a, b`, `asks: why`); `tools` keeps only `known` names. A line
    opening with its tools takes its reason as its words. An ask is the model's claim: a step whose tools
    are all in `reads` (sealed reads the owner set to Allow, and built-in reads) carries none."""
    steps = []
    for line in (answer or "").splitlines():
        found = _STEP.match(line)
        if not found:
            continue
        head, *parts = found.group(1).replace("**", "").split("|")
        text, asks, tools, reason = head.strip(), "", [], ""
        if _TOOLS_SEG.match(text):
            parts, text = [text, *parts], ""
        for part in (p.strip() for p in parts):
            tooled, asked = _TOOLS_SEG.match(part), _ASKS_SEG.match(part)
            if tooled:
                # Words after the names are the ask's (`tools: write_file · asks: write`, `tools: write_file, will ask`), never the list's.
                names, _, after = tooled.group(1).partition("·")
                tail, said = _TAIL_ASK.search(names), _ASKS_SEG.match(after.strip())
                if said:
                    asks = _why(said.group(1))
                elif tail:
                    asks = asks or _why("")
                tools = _named(names[:tail.start()] if tail else names, known)
            elif asked:
                asks, reason = _why(asked.group(1)), asked.group(1).strip(" .")
        if not asks:
            marked = _ASKS.search(text) or _WILL_ASK.search(text)
            if marked:
                text, asks = text[:marked.start()].strip(), _why(marked.group(1))
        only_reads = bool(tools) and all(name in reads for name in tools)
        if not text and tools:
            # No words of its own. A read's reason is what the step is for, so it is the step; a write keeps its reason as the ask and the step names its tools.
            text = reason[:1].upper() + reason[1:] if reason and only_reads else _use_words(tools)
        if asks and only_reads:
            asks = ""
        if text:
            steps.append({"text": text, "asks": asks, **({"tools": tools} if tools else {})})
    return tuple(steps)


def _offered_names(conn, trace_id) -> tuple[frozenset[str], frozenset[str]]:
    """Every tool the next leg is offered, and which only read and run with no card (an Ask-set read is a card)."""
    attached = sources_mod.attach_mcp(conn, trace_id)
    known = frozenset(spawn_mod.offered(conn, trace_id)) | {spec["function"]["name"] for spec in attached.specs}
    return known, (attached.unasked_reads | mode_mod.READ_ONLY) & known


async def write_plan(conn, request, spec, route, ctx, sink, budget=None):
    """`spec` carrying the model's steps, filed on the run's row; `spec` itself when none came."""
    if request.dry_run:
        return spec
    try:
        known, reads = _offered_names(conn, ctx.trace_id)
    except Exception:                                                     # noqa: BLE001
        log.warning("the plan leg could not list the tools; its steps name none (trace_id=%s)",
                    ctx.trace_id, exc_info=True)
        known, reads = frozenset(), frozenset()
    listed = sorted(known)[:_LISTED]
    brief = _BRIEF + (_NAMING + ", ".join(listed) + "\n" if listed else "") + "\nThe request:\n"
    task = Task(prompt=brief + spec.to_prompt(), ns=route.ns)
    try:
        status, output, _ = await executors_mod.execute_provider(
            task, route, ctx, sink, conn=conn, prior=request.history,
            budget_remaining_usd=budget(conn) if budget else None,
            offered_only=mode_mod.READ_ONLY)
    except Exception:                                                     # noqa: BLE001
        log.warning("plan leg failed; the card shows the goal (trace_id=%s)", ctx.trace_id,
                    exc_info=True)
        return spec
    steps = parse_steps(output, known, reads) if status.startswith("ok") else ()
    if not steps:
        return spec
    planned = replace(spec, steps=steps)
    with conn:
        conn.execute("UPDATE runs SET compiled_spec = ? WHERE trace_id = ?",
                     (json.dumps(planned.to_dict()), ctx.trace_id))
    return planned
