"""What this install is set to run, in words an agent can use (`system_state`).

Reads settings and cached model lists, no socket. The first line is the model answering this run (a chat's
pick beats the Settings chain), the chain follows on its own line. A read: no argument selects anything,
which earns its exemption in `classify.go`; a failing section says so while the rest renders.

Cost is read off the ledger for this run, the previous one and the whole chat, with their tasks. Whether
a figure is a price is `pricestate.py`'s rule: an unpriced cloud call is said as that, never $0. Only
real calls count.
"""
from __future__ import annotations

import json
import sqlite3
from core.cost import pricestate
from core.inference import resolve as resolve_mod
from core.inference import modelcache
from core.config import roles as roles_mod

#: The most models to name individually before the list collapses to a count.
MAX_MODELS = 12

#: The labels, spelled once: the model answering this chat, and the chain a chat with no pick of its own answers on.
THIS_CHAT = "answering this chat now"
SETTINGS_CHAIN = "Settings → Models chat chain (used when a chat has no model picked)"


def _route_of(conn: sqlite3.Connection, trace_id: str) -> dict:
    """The run's recorded route (`runs.route`), or {} when there is no run or no route."""
    if not trace_id:
        return {}
    row = conn.execute("SELECT route FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    raw = row[0] if row is not None else None
    try:
        route = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return route if isinstance(route, dict) else {}


def _this_chat_section(conn: sqlite3.Connection, trace_id: str,
                       answering: tuple[str, str] | None) -> list[str]:
    """The model answering the run that asked, and why; the loop's `answering` wins when the chain fell through."""
    route = _route_of(conn, trace_id)
    slug, model = answering or (None, None)
    if not model:
        model = route.get("model") or None
    if not model:
        return [f"{THIS_CHAT}: not known for this call"]
    where = f" on {slug}" if slug else ""
    why = str(route.get("reason") or "").strip()
    return [f"{THIS_CHAT}: {model}{where}" + (f" ({why})" if why else "")]


def _models_section() -> list[str]:
    """The Settings chat chain in order, and what the machine's own daemon last listed."""

    chain = resolve_mod.resolve("chat").members
    said = (" → ".join(f"{slug}/{model}" for slug, model in chain) if chain
            else "not set — pick one in Settings → Models")
    lines = [f"{SETTINGS_CHAIN}: {said}"]
    local = list(modelcache.models_for(roles_mod.LOCAL_PROVIDER_SLUG))
    if not local:
        lines.append(f"{roles_mod.LOCAL_PROVIDER_SLUG}: no models listed")
    elif len(local) <= MAX_MODELS:
        lines.append(f"{roles_mod.LOCAL_PROVIDER_SLUG} lists: " + ", ".join(local))
    else:
        lines.append(f"{roles_mod.LOCAL_PROVIDER_SLUG} lists {len(local)} models")
    lines.append("side calls (safety check, page reader, summaries) may run on another model; they never answer this chat")
    return lines


#: What a set of runs' model calls read and wrote, as the provider counted them: `tokens_in` is the part not from the cache, `cache_read` the cached part.
_TOKENS = ("SELECT COALESCE(SUM(e.tokens_in), 0) AS fresh, COALESCE(SUM(e.cache_read), 0) AS cached, "
           "COALESCE(SUM(e.cache_write), 0) AS cache_write, COALESCE(SUM(e.tokens_out), 0) AS out "
           f"FROM events e WHERE {pricestate.MADE} AND e.trace_id IN ")

#: Why a call is not priced, by what it recorded (`pricestate.fold`'s counts). "Declared free" is said only of a call that recorded it left this machine.
_NOT_PRICED = (("free", "sent to an endpoint declared free of charge, so no price is recorded; the tokens are real"),
               ("unsaid", "no price is recorded, and where {it} ran is not recorded either"),
               ("unlisted", "the price book does not list the model"))


def _one(conn: sqlite3.Connection, sql: str, args: tuple) -> dict | None:
    """One row by column name, whatever row factory the connection carries."""
    cursor = conn.execute(sql, args)
    row = cursor.fetchone()
    return None if row is None else dict(zip((c[0] for c in cursor.description), tuple(row)))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def _cost_words(use: dict) -> str:
    """The cost of calls in words: priced dollars, each unpriced call with why, $0 only when all stayed here."""
    cost = float(use["cost"] or 0.0)
    unpriced = [f"{_plural(use[key], 'call')} not priced ({why.format(it='it' if use[key] == 1 else 'they')})"
                for key, why in _NOT_PRICED if use[key]]
    if unpriced:
        return "; ".join(([f"${cost:.4f} for the priced calls"] if cost else []) + unpriced)
    if cost:
        return f"${cost:.4f}, estimated from the price book's list prices"
    if use["here"] == use["calls"]:
        return "$0 (every call ran on this machine)"
    return "not known (no call reported a price)"


def _use_line(label: str, use: dict) -> str:
    calls = use.get("calls") or 0
    if not calls:
        return f"{label}: no model call recorded yet"
    read = use["fresh"] + use["cached"] + use["cache_write"]
    return (f"{label}: {read:,} input tokens ({use['cached']:,} of them read from the cache), {use['out']:,} output tokens, "
            f"{_plural(calls, 'model call')}; cost {_cost_words(use)}")


def _use(conn: sqlite3.Connection, runs: str, args: tuple) -> dict:
    """The calls of the runs `runs` names (a parenthesised subquery over `args`), summed: their tokens and what `pricestate` says of their price."""
    spent = pricestate.read(conn, f"e.trace_id IN {runs}", args).get("")
    return {**spent, **(_one(conn, _TOKENS + runs, args) or {})} if spent else {}


#: A run and the background tasks it started: a turn that started three tasks paid for their calls too.
_WITH_TASKS = "(SELECT trace_id FROM runs WHERE trace_id = ? OR parent_trace_id = ?)"


def _spend_section(conn: sqlite3.Connection, trace_id: str) -> list[str]:
    """What this turn, the turn before it and the whole chat used, from the ledger: the Details panel's figures, so "what did that cost" is answered, not guessed."""
    if not trace_id:
        return []
    run = _one(conn, "SELECT conversation_id, started_ts FROM runs WHERE trace_id = ?", (trace_id,))
    if run is None:
        return []
    lines = [_use_line("this turn so far, with any background tasks it started", _use(conn, _WITH_TASKS, (trace_id, trace_id)))]
    chat = run["conversation_id"]
    if not chat:
        return lines
    before = _one(conn,
                  "SELECT trace_id FROM runs WHERE conversation_id = ? AND trace_id != ? AND parent_trace_id IS NULL AND started_ts <= ? "
                  "ORDER BY started_ts DESC, rowid DESC LIMIT 1", (chat, trace_id, run["started_ts"]))
    if before is not None:
        lines.append(_use_line("the turn before this one, with any background tasks it started",
                               _use(conn, _WITH_TASKS, (before["trace_id"], before["trace_id"]))))
    lines.append(_use_line("this whole chat so far", _use(conn, "(SELECT trace_id FROM runs WHERE conversation_id = ?)", (chat,))))
    return lines


def describe(conn: sqlite3.Connection, *, trace_id: str = "",
             answering: tuple[str, str] | None = None) -> str:
    """One block of labelled facts for a model; never raises. `trace_id` and `answering` are empty outside a run."""
    lines: list[str] = []
    for section in (lambda: _this_chat_section(conn, trace_id, answering), _models_section,
                    lambda: _spend_section(conn, trace_id)):
        try:
            lines.extend(section())
        except Exception as exc:                                          # noqa: BLE001
            lines.append(f"(a probe failed: {type(exc).__name__})")
    return "\n".join(lines)
