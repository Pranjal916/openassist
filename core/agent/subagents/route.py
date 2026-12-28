"""Which role a background task answers on, and why — decided at the spawn, read back later.

`resolve` takes the task's spec, the request of the turn that started it, and the dial's
current reading (read here when the caller hands none), and answers a `SubagentRoute`. The role
is what `core/agent/loop/run._role_chain` hands `core.inference.resolve`, so a subagent keeps the chain's fallback and
its rate-limit waits exactly as a turn does — a single `provider=` pick would lose both. `why`
is stored on the run row (`runs.route_why`) and shown beside the task, so "what you pick is
what answers" holds for work nobody watched.

TWO ROLES, AND ONLY THE OWNER SETS THE SECOND. `effort=light` answers on `models.background` when the
owner has set it, and on the chat chain — saying "no background model set" — when they have not; every
other effort is the chat chain. The model never picks a chain: it asks for an effort, and the
background chain is refused to an agent's settings write (`core/settings/selfmanage.DENIED`).
An unset background role answers by `auto` for the memory jobs, which a task never borrows: it rides the chat chain.

THE PARENT'S REACH IS NEVER WIDENED. A turn pinned to this machine starts tasks pinned to it
(`allow_cloud` is copied in `core/agent/subagents/tasks.request_for`, never set here), whichever chain
the route names.

A TASK ANSWERS ON THE MODEL THE OWNER PICKED FOR THE CHAT, when they picked one (invariant 6: what you pick is
what answers). A pick beats every chain, `models.background` and the stuck-light retry included, and it has no fallback:
a task that cannot get its model says so. The worst way to get this wrong is the quiet one: a local pick chosen
for privacy, a chain with a cloud member in it, and a task that rides the chain. Two limits:

* A READER takes the pick only when it is on this machine. It holds a plugin's raw output, which a cloud pick should not carry
  off the machine when the parent never needed to read it; on a cloud pick it keeps the chain it had.
* THE PICK IS THE PARENT'S, READ FROM THE PARENT'S ROW when the parent is a resumed leg with no request (`spawn.parent_request`),
  so a task started after a card was answered is as private as one started before.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from core.inference import resolve as resolve_mod
from core.agent.subagents import reader as reader_mod

__all__ = ["SubagentRoute", "resolve", "retry_route", "role_of_run", "inherited_pick", "EFFORTS",
           "DEFAULT_EFFORT", "WHY_BACKGROUND"]

#: The efforts a model may ask for. Anything else is read as the default.
EFFORTS = ("light", "standard")
DEFAULT_EFFORT = "standard"

#: The one `why` that means the task runs on `models.background`. A constant because it is read back
#: as well as written: a resumed leg has no request, and its role is recovered from the row's
#: `route_why` by exact match (`role_of_run`), never by parsing prose. Migration `background_route_why` rewrote the rows that held the old words.
WHY_BACKGROUND = "effort=light → background models"


@dataclass(frozen=True)
class SubagentRoute:
    #: The role the task's chain comes from (`core.inference.resolve`): `chat` or `background`.
    role: str
    #: One line: the effort asked for and what it resolved to.
    why: str
    #: `(slug, model)` the owner picked for the chat, when the task rides it; None for a task on a chain.
    provider: tuple[str, str] | None = None


def _on_this_machine(slug: str, model: str) -> bool:
    """Does this model answer from this machine? The admission gate's own measure of the endpoint and the model, never the catalog's claim; an
    answer that cannot be had is no."""
    from core.security import admission

    try:
        return admission.model_on_machine_here(slug, model, admission.resolve_base_url(slug))
    except Exception:                                                     # noqa: BLE001
        return False


def inherited_pick(spec, parent_request) -> tuple[str, str] | None:
    """The `(slug, model)` a task rides because the owner picked it for the chat, or None: the parent is on Auto, or the task is a
    reader and the pick is not on this machine."""
    pick = resolve_mod.picked(parent_request) if parent_request is not None else None
    if pick is None:
        return None
    if getattr(spec, "kind", None) == reader_mod.KIND and not _on_this_machine(*pick):
        return None
    return pick


def _riding(pick: tuple[str, str]) -> str:
    return f"the model you picked for this chat: {pick[1]} on {pick[0]}"


def resolve(spec, parent_request, *, dial=None) -> SubagentRoute:
    """The route for one background task: the chat's pick, else `spec.effort` against the dial as it stands.

    `dial` is the reading to decide against; the caller that already holds one passes it, so
    the chain it then dispatches over is the one this decided on.
    """
    pick = inherited_pick(spec, parent_request)
    if pick is not None:
        return SubagentRoute(role="chat", why=_riding(pick), provider=pick)
    effort = getattr(spec, "effort", None)
    effort = effort if effort in EFFORTS else DEFAULT_EFFORT
    if effort != "light":
        return SubagentRoute(role="chat", why=f"effort={effort} → chat chain")
    if resolve_mod.resolve("background", dial=dial).rule == resolve_mod.RULE_ROLE_CHAIN:
        return SubagentRoute(role="background", why=WHY_BACKGROUND)
    return SubagentRoute(role="chat", why="effort=light → chat chain (no background model set)")


def retry_route(parent_request=None, spec=None) -> SubagentRoute:
    """The route of a stuck light task's one retry (`core/agent/subagents/escalate`): the chat
    chain, and a `why` that says this node is a retry rather than an effort anybody asked for. A chat the owner picked a model
    for keeps it: the retry is the pick again, never the chain."""
    pick = inherited_pick(spec, parent_request)
    if pick is not None:
        return SubagentRoute(role="chat", why=f"retry of a stuck task → {_riding(pick)}", provider=pick)
    return SubagentRoute(role="chat", why="retry of a stuck effort=light task → chat chain")


def role_of_run(conn, trace_id: str) -> str:
    """The role a run's first leg was routed to, read back from its row: `background` only for a
    background task whose route said `models.background`, `chat` for every other run.

    FOR A RESUMED LEG, which has no request: rebuilding its chain from `chat` would move a
    background task that parked on a card onto the chat chain the moment the owner answered it —
    a model nobody picked for it, and a stuck-path comparison made against the wrong chain.
    """
    try:
        row = conn.execute("SELECT route_why FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
    except sqlite3.OperationalError:
        return "chat"            # a store behind migration 092 has no background tasks
    return "background" if row is not None and row["route_why"] == WHY_BACKGROUND else "chat"
