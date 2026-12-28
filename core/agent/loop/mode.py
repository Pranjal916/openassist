"""Manual, Accept edits, Plan and Auto: how much a conversation's turns may do before they ask.

The loop only narrows. A mode that lets a call through without a card is enforced in the sentinel
(`gateway/internal/policy/modes.go`), stated at mint from the console's own record (`moderecord`), never
from a row the agent can write; `runs.mode` is the loop's narrowing and nothing reads it to widen.

* manual asks before every edit and command; read-only commands run.
* accept_edits (the default) runs workspace writes and its own programs without a card.
* plan: one read-only leg writes the plan and the turn stops on the held plan; approval sends it back as a
  new turn with `plan_approved`. While unapproved, write-class calls are held under `MODE:plan`.
* auto: Accept edits plus workspace deletes, fetched code and computed targets. No model decides.

`ask` and `act` are retired and read as Manual; `MODE:ask` stays a rule name for waiting cards.
"""
from __future__ import annotations

import sqlite3

from core.agent import spacehold
from core.agent import toolbox as tools_mod
from core.inference.toolsummary import summarise
from core.util import fingerprint as fingerprint_mod
from core.security import modehold as modehold_mod
from core.settings import store as settings_mod

__all__ = ["MODES", "MANUAL", "ACCEPT_EDITS", "PLAN", "AUTO", "DEFAULT", "LEGACY", "RULE_ASK", "RULE_PLAN", "OWN_RULES", "READ_ONLY",
           "Held", "default", "normalise", "narrower", "stored", "stamp", "of_run", "plan_pending", "hold_for"]

MANUAL, ACCEPT_EDITS, PLAN, AUTO = "manual", "accept_edits", "plan", "auto"
MODES = (MANUAL, ACCEPT_EDITS, PLAN, AUTO)
DEFAULT = ACCEPT_EDITS
#: Narrowest first, as the password asks for a widening (`core.security.presence`, `chat.mode`): an approved plan runs as Accept edits.
WIDTH = (MANUAL, PLAN, ACCEPT_EDITS, AUTO)
#: The retired words and what they read as. `act` was today's Manual (the sentinel's asks, all on); `ask` held even reads, and is gone.
LEGACY = {"act": MANUAL, "ask": MANUAL}
RULE_ASK, RULE_PLAN = "MODE:ask", "MODE:plan"
#: Rules whose card is the owner's own word (modes, another space's plugin), so the critic stays silent.
OWN_RULES = frozenset({RULE_ASK, RULE_PLAN, spacehold.RULE})

#: Tools marked `read_only` on their record; a new tool is write-class until marked (`test_modes.py`).
READ_ONLY = tools_mod.READ_ONLY

_WHY = {RULE_PLAN: "Plan mode: the plan is not approved yet, so this write waits for you."}


def normalise(raw) -> str | None:
    """The mode a word names, a retired one read as Manual; None for none. Any other word is a ValueError."""
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError(f"mode must be one of {MODES}, got {raw!r}")
    if raw in LEGACY:
        return LEGACY[raw]
    if raw not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {raw!r}")
    return raw


def narrower(stated: str, recorded: str) -> str:
    """The narrower of a turn's stated mode and its chat's recorded one: a turn only narrows, and only the owner's PATCH widens."""
    return stated if WIDTH.index(stated) <= WIDTH.index(recorded) else recorded


def default(conn: sqlite3.Connection) -> str:
    """A new conversation's mode when none is named: the `chat.mode` lever (policy volume), never Auto.

    The old `settings` row may only narrow it, so an upgrade or an agent write widens nothing."""
    try:
        found = normalise(settings_mod.get(conn, "chat.mode")) or DEFAULT
        kept = normalise(settings_mod.legacy(conn, "chat.mode"))
    except (ValueError, sqlite3.Error):
        return DEFAULT
    found = DEFAULT if found == AUTO else found
    return narrower(found, kept) if kept else found


def stored(mode: str) -> str:
    """The `runs.mode` word (migration 108): `plan`, or `act` for every other mode; the real one is `sessions.permission_mode`."""
    return PLAN if mode == PLAN else "act"


class Held:
    needs_approval = True
    allowed = False

    def __init__(self, rule: str) -> None:
        self.rule, self.reason = rule, _WHY[rule]


def stamp(conn: sqlite3.Connection, trace_id: str, request) -> None:
    mode, approved = getattr(request, "mode", DEFAULT), getattr(request, "plan_approved", False)
    if mode != PLAN and not approved:
        return
    with conn:
        conn.execute("UPDATE runs SET mode = ?, plan_approved = ? WHERE trace_id = ?",
                     (stored(mode), 1 if approved else 0, trace_id))


def of_run(conn: sqlite3.Connection, trace_id: str) -> tuple[str, bool]:
    """The loop's mode of a run and whether its plan was approved: `plan`, or Manual for every mode the loop adds nothing to."""
    row = conn.execute("SELECT mode, plan_approved FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    if row is None:
        return MANUAL, False
    return (PLAN if row["mode"] == PLAN else MANUAL), bool(row["plan_approved"])


def plan_pending(request) -> bool:
    """Does this turn stop on the plan card first? Plan, plan not yet approved, a person waiting."""
    return (getattr(request, "mode", DEFAULT) == PLAN and not getattr(request, "plan_approved", False)
            and request.interactive and not request.job and not request.unattended)


def hold_for(conn: sqlite3.Connection | None, call, *, trace_id: str, ns: str, cwd: str,
             unattended: bool = False, file: bool = True) -> Held | None:
    """This mode's hold on one call (filing its card when `file`), else None; only an unapproved plan holds.

    Nobody to ask means no mode; `file=False` is a retry that must not stack a card.
    """
    if conn is None or unattended:
        return None
    mode, approved = of_run(conn, trace_id)
    if not (mode == PLAN and not approved and call.name not in READ_ONLY):
        return None
    held = Held(RULE_PLAN)
    arguments = call.arguments or {}
    if file:
        modehold_mod.file_mode_hold(
            conn, rule=RULE_PLAN, reason=held.reason, trace_id=trace_id, span_id=call.id, ns=ns,
            tool=call.name, input_digest=summarise(call.name, arguments),
            input_sha256=fingerprint_mod.input_sha256(call.name, arguments, ns, cwd), cwd=cwd)
    return held
