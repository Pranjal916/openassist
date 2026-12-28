"""What a turn is given before it runs: the retrieval depth, the memory digest and the `Context`.

The context stage of `core/agent/loop/run.py`, which re-exports these names.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Sequence

from core.inference import router as router_mod
from core.inference import window as window_mod
from core.types import Context
from core.agent.loop import contextpin as contextpin_mod
from core.agent.loop import toolflag
from core.security import posture as posture_mod
from core.security import rails
from core.settings import store as settings_mod
from core.agent.context import persona as persona_mod, sections as sections_mod
from core.agent import prompt as loopprompt, specs as toolspecs, toolbox as tools_mod
from core.agent.context import sources as sources_mod
from core.memory import door as door_mod
from core.memory.wiring import door_for
from core.agent.context.turnintent import TurnIntent
from core.agent.context import memory as loop_memory
from core.agent.subagents import reader as reader_mod
from core.agent.subagents.tasks import HEAVY_TOOL, KIND as TASK_SOURCE
from core.util.fingerprint import sha256_hex

logger = logging.getLogger(__name__)

__all__ = ["_assembled_context", "_retrieval_depth", "_context_stage", "first_turn_prefix"]


def _pinned_memory(prefix: str, pinned_notes: Sequence[dict]) -> str:
    """The memory text of a pinned prefix: its last N bytes, as the pin recorded; none for an older pin."""
    for n in pinned_notes:
        if _is_persona_mark(n.get("path")) and n.get("bytes"):
            tail = prefix.encode("utf-8")[-int(n["bytes"]):]
            return tail.decode("utf-8", "ignore")
    return ""


def _turn_tools(conn, request, ctx) -> frozenset[str]:
    """The registry tools this run is offered: the executor reads the same row, and a background task is told it is one."""
    # Lazy: `core.agent.subagents.tasks` imports this module back through `core.agent.loop.run`.
    from core.agent.subagents import tasks as subagents_mod

    names = subagents_mod.offered(conn, ctx.trace_id, not_yet_written=getattr(request, "source", None) != subagents_mod.KIND)
    if getattr(request, "job", None):
        names = names - subagents_mod.TASK_MAKING        # a job's prompt is built before its row is written: it must not name a tool its run is refused
    return toolflag.narrowed(names, getattr(request, "tools", None))


def _turn_plugins(conn, request, ctx, route=None) -> dict[str, tuple[str, ...]]:
    """The plugins this run is offered with their tool names; none on a `tools=memory` turn.

    The persona names exactly these. Marked `Deferred` when tools are held behind `tool_search`. Never
    raises. A job says so in the request (`sources.reach_of_run`), so prompt and attach agree."""
    try:
        if toolflag.memory_only(_turn_tools(conn, request, ctx)):
            return {}
        attached = sources_mod.attach_mcp(conn, ctx.trace_id, job=getattr(request, "job", None))
        try:
            return _offered_by(attached, route)
        finally:
            attached.close()
    except Exception:                                                     # noqa: BLE001
        return {}


def _offered_by(attached, route=None) -> dict[str, tuple[str, ...]]:
    """`attached.offered`, marked `Deferred` when `route`'s model gets plugins via `tool_search`, or when
    another space's plugins are held (`away`); the space's own stay `direct`."""
    provider = router_mod.provider_of(route.adapter) if route is not None else None
    window = window_mod.window_for(route.model, provider=provider) if route is not None else None
    held, away = attached.should_defer(window), bool(attached.away_plugins)
    if not held and not away:
        return attached.offered
    return persona_mod.Deferred(attached.offered, direct=attached.space_plugins if held else attached.offered, away=away)


def _assembled_context(conn, request, route, ctx, memory_used, pinned, memory_block,
                       note: str | None = None, plugins: dict[str, tuple[str, ...]] | None = None):
    """The persona and assembled prefix; `(ctx, memory_used)`. `plugins` is `_turn_plugins`'s answer if known."""
    # Lazy: `core.agent.subagents.tasks` imports this module back through `core.agent.loop.run`.
    from core.agent.subagents import tasks as subagents_mod

    conversation = request.workdir_key
    # The write side of the pin must agree with the read side; every provider lane is pinned.
    stable_prefix = router_mod.keeps_a_stable_prefix(route.adapter)
    # 2c. Identity with this turn's model, lane and tools, before the memory block: a run that retrieved
    # nothing still has to know what it is.
    persona_block = ""
    try:

        # Read here and passed in, as the persona is the cache prefix. A background task is told it is one.
        name = settings_mod.get(conn, "assistant.name")
        if plugins is None:
            plugins = _turn_plugins(conn, request, ctx, route)
        # `PERSONA.md` is spliced in by `identity_block`, outside the fixed budget; the Memory preview calls it too.
        persona_block = persona_mod.identity_block(
            conn, name=name, spoken=request.spoken, route=route, plugins=plugins,
            background=getattr(request, "source", None) == subagents_mod.KIND, note=note)
        # A BACKGROUND TASK HAS NOBODY TO ASK: the first-run question is for a watched turn.
        if getattr(request, "source", None) != subagents_mod.KIND:
            persona_block = persona_mod.with_onboarding_note(persona_block)
    except rails.PolicyKeyError:
        raise                  # a bad policy value fails the turn, naming its key
    except Exception:
        persona_block = ""     # a turn without identity beats no turn at all

    # 2d. Assemble the prefix: replayed verbatim on a pinned conversation, built once otherwise.
    if pinned is not None:
        ctx = Context(trace_id=ctx.trace_id, parent_span_id=ctx.parent_span_id,
                      cwd=ctx.cwd, system_prompt=pinned[0], persona=persona_block,
                      memory=_pinned_memory(pinned[0], pinned[1]))
        # The run row says what the model could see: pinned notes are still in front of it, in the same item
        # shape with `reason: "pinned"`. Keyed on (path, line_no), so a fresh hit in the same file never
        # drops a pinned claim from the record. A provider line is never replayed from the pin.
        already = {(m.get("path"), m.get("line_no")) for m in memory_used}
        memory_used = [_pinned_item(n) for n in pinned[1]
                       if n.get("path") and (n.get("path"), n.get("line_no")) not in already
                       and not str(n.get("path") or "").startswith("provider:")
                       and not _is_persona_mark(n.get("path"))
                       ] + memory_used
    else:
        parts = [p for p in (persona_block, ctx.system_prompt, memory_block) if p]
        if parts:
            ctx = Context(
                trace_id=ctx.trace_id,
                parent_span_id=ctx.parent_span_id,
                cwd=ctx.cwd,
                system_prompt="\n\n".join(parts),
                # The same persona, so the scratch dir's CLAUDE.md cannot describe another assistant.
                persona=persona_block, memory=memory_block,
            )
        if conversation and stable_prefix and ctx.system_prompt and getattr(request, "source", None) != subagents_mod.KIND:
            try:
                # The whole item, so a later pinned row carries `line_no`, `claim` and `bytes` too.
                contextpin_mod.pin_context(
                    conn, conversation, ctx.system_prompt,
                    [{**m, "ns": route.ns} for m in memory_used if m.get("reason") != "hit"]
                    + [{"ns": route.ns, "path": persona_mark(note, plugins),
                         "bytes": len(memory_block.encode("utf-8"))}], route.ns)
            except sqlite3.Error:
                pass           # pinning is an optimisation; a run must not fail over it

    return ctx, memory_used


#: A pin records its `PERSONA.md` as a `persona:<16-hex digest>` row of its note list, never replayed.
PERSONA_MARK = "persona:"
_MARK_SHAPE = re.compile(r"persona:[0-9a-f]{16}")


def _is_persona_mark(path) -> bool:
    return bool(_MARK_SHAPE.fullmatch(str(path or "")))


def persona_mark(note: str | None = None, plugins: dict[str, tuple[str, ...]] | None = None) -> str:
    """`persona:<digest>` of `note` and of the plugins sentence, so a plugin installed after pinning re-pins once.

    No plugin leaves the digest of `note` alone."""
    if note is None:
        note = persona_mod.persona_note()
    said = persona_mod.plugins_line(plugins)
    return PERSONA_MARK + sha256_hex(f"{note}\n{said}" if said else note)[:16]


def _persona_moved(pinned: tuple[str, list[dict], list[str]], note: str,
                   plugins: dict[str, tuple[str, ...]] | None = None) -> bool:
    """True when the pin was built from another `PERSONA.md` or other plugins, so the conversation re-pins once.

    A pin with no persona row re-pins only if there is a persona or plugin to carry."""
    marks = [n["path"] for n in pinned[1] if _is_persona_mark(n.get("path"))]
    if not marks:
        return bool(note) or bool(persona_mod.plugins_line(plugins))
    return marks[0] != persona_mark(note, plugins)


def first_turn_prefix(conn, *, name: str | None = None, owner: str | None = None,
                      note: str | None = None) -> str:
    """A new conversation's opening prefix minus route- and tool-dependent lines, for the Memory preview.

    `name`, `owner` and `note` stand in for unsaved fields; `note` is already capped."""
    block, head, _ = _first_turn(conn, name=name, owner=owner, note=note)
    return "\n\n".join(part for part in (block, head) if part)


def _first_turn(conn, *, name: str | None = None, owner: str | None = None,
                note: str | None = None) -> tuple[str, str, list[dict]]:
    """A new conversation's persona block, its memory head, and the plugin tool schemas it is offered."""
    name = settings_mod.get(conn, "assistant.name") if name is None else name
    digest = door_mod_digest(conn)
    attached = sources_mod.attach_mcp(conn)
    try:
        plugins, specs = _offered_by(attached), list(attached.specs)
    finally:
        attached.close()
    block = persona_mod.with_onboarding_note(
        persona_mod.identity_block(conn, name=name, owner=owner,
                                   note=digest.persona if note is None else note, plugins=plugins))
    return block, digest.head, specs


def fixed_prompt_tokens(conn) -> dict[str, int]:
    """A new chat's fixed prompt by section, counted as the receipt's "What was sent" counts a call (`sections.tokens_by_section`,
    never a second counter): the persona, the memory head, the loop's own line, and the schemas a plain chat turn is offered
    (the built-in tools but `heavy`, `recall_output`, the plugins'). `openassist prompt-size` prints it."""
    persona, memory, plugins = _first_turn(conn)
    system = "\n\n".join(part for part in (persona, memory, loopprompt.SYSTEM_PROMPT) if part)
    tools = [*tools_mod.offered_specs(frozenset(tools_mod.tool_names()) - {HEAVY_TOOL}), toolspecs.RECALL_SPEC, *plugins]
    return sections_mod.tokens_by_section([{"role": "system", "content": system}], Context(persona=persona, memory=memory), tools)


def door_mod_digest(conn):
    """The memory door's digest for a first turn: the persona, the head."""
    return door_for(conn).digest(door_mod.Turn(run="", persona_bytes=persona_mod.persona_bytes()), None)


def _pinned_item(n: dict) -> dict:
    """One pinned row in `memory_used`'s shape with `reason` `"pinned"`, carrying only the fields it has."""
    item = {"path": n.get("path", "")}
    for key in ("line_no", "claim", "bytes", "lineage"):
        if n.get(key) is not None:
            item[key] = n[key]
    item["reason"] = "pinned"
    return item


def _retrieval_depth(conn, request, dial):
    """Claim lines per turn: `memory.caps.lines_per_turn`, never more than 20 (the free lane's budget)."""

    return max(0, min(door_mod.caps()["lines_per_turn"], 20))


def _digest_turn(conn, request, spec, intent: TurnIntent, ctx, dial, pinned) -> door_mod.Turn:
    """What this turn asks of the digest: the words hits must match (none when intent skips search), and on a
    pinned conversation its prefix and the claims it names, excluded by claim, not by file. A pinned row with
    no `line_no` is not excluded: show again rather than hide."""
    # A reader fork reads a plugin's words, so it is handed neither notes nor persona (`is_reader` fails closed).
    bare = reader_mod.is_reader(conn, ctx.trace_id)
    memory = bool(request.memory) and not bare
    # A HELPER IS HANDED NO `PERSONA.md` (it writes a report, not a chat reply) and the head of `MEMORY.md` only when its spawn asked for it (`spawn.request_for`).
    helper = request.source == TASK_SOURCE
    words, depth = "", 0
    if memory:
        # A background task gets no notes found by its brief: that would read the owner's notes nobody asked
        # for and taint the chat. Its `memory_search` is still offered.
        hits = loop_memory.wants_notes(intent) and request.source != TASK_SOURCE
        depth = _retrieval_depth(conn, request, dial)
        if hits and depth > 0:
            # NO MODEL IS ASKED BEFORE THE FIRST TOKEN: the search runs on the owner's own words, matched by word and by meaning (`core.memory.adapters.door`).
            words = loop_memory.inherited_query(conn, request.workdir_key, spec.goal or spec.raw)
    seen = (frozenset((n.get("path"), n.get("line_no")) for n in pinned[1] if n.get("path"))
            if pinned else frozenset())
    return door_mod.Turn(
        run=ctx.trace_id, words=words, depth=depth,
        persona_bytes=0 if bare or helper else persona_mod.persona_bytes(),
        memory=memory, prefix=pinned[0] if pinned else None, seen=seen)


def _context_stage(conn, request, spec, route, ctx, dial, intent: TurnIntent):
    """Retrieval, pinned prefix, persona and the assembled Context; `intent` says whether this turn searches.

    Returns `(ctx, memory_used, supplement)`; the supplement is handed to the model as a tool result after the question."""

    # A provider-lane conversation keeps its prefix byte-for-byte; later hits ride as a suffix.
    conversation = request.workdir_key
    pinned: tuple[str, list[dict]] | None = None
    # A HELPER NEVER REPLAYS ITS CHAT'S PIN: that prefix is the chat's persona and memory, which its own slim one leaves out (`persona.render`).
    if conversation and router_mod.keeps_a_stable_prefix(route.adapter) and request.source != TASK_SOURCE:
        try:
            pinned = contextpin_mod.pinned_context(conn, conversation, route.ns)
        except sqlite3.Error:
            pinned = None      # an un-migrated database is a cold cache, not a failure

    # One digest per turn and one log row: a changed `PERSONA.md` is read first, unlogged, to know whether
    # to ask the head afresh.
    door = door_for(conn)
    plugins = _turn_plugins(conn, request, ctx, route)
    if pinned is not None and _persona_moved(
            pinned, door.persona(persona_mod.persona_bytes()).shown, plugins):
        pinned = None
    digest = door.digest(_digest_turn(conn, request, spec, intent, ctx, dial, pinned),
                         posture_mod.at_turn_start())
    # Hits ride after the owner's words, never in the system block (shared bytes keep caches hitting) and
    # never inside the owner's message (a note can hold a page's words): as a system call's result.
    ctx, memory_used = _assembled_context(
        conn, request, route, ctx, list(digest.used), pinned,
        "" if pinned else digest.head, note=digest.persona, plugins=plugins)
    return ctx, memory_used, digest.suffix
