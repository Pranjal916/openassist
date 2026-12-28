"""`GET /api/v1/overview/live`: what the machine is doing, for the Overview page.

The query is `core.views.reads.overview`; this module gathers what only the route layer may reach (the gateway's audit files, the bus's live topics,
the rooms broker, the plugin store, the chat chain, the pending cards, the console's daily-cap setting) and hands it in; the slow ones are kept between refetches (`overview_sources`,
built with the app). The two windows of what crossed the walls (the rooms broker's `egress`, hostd's `forwards`) are read from local midnight and kept for two seconds (`Window`). The spend is the console's own tally of what its ledger priced today beside the daily cap it holds as a setting and checks before each metered call: hostd's vault and its
own spend ledger are not read, and hostd enforces a separate cap. A reader the page can do without fails soft: a broker
that cannot be asked is `rooms_read: false` and `egress_read: false`, hostd `forwards_read: false`, never a 503, so the map still draws what the database knows. `since` is the cursor the page holds
(the last answer's `cursor`) and `trace` replays one run's spans.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
from typing import Any

from fastapi import HTTPException, Query, Request

from core.views import reads
from core.api.v1._base import _conn, router
from core.clients import hostd as hostd_client
from core.inference import resolve as resolve_mod
from core.agent.loop import runbus
from core.plugins.adapters import policystore
from core.views.reads import schedule as schedule_read
from core.views.reads.overview import DAY_MS, WINDOW_MS
from core.sandbox.rooms import URL_ENV, RoomsBroker, RoomsError
from core.security import approvals as approvals_store
from core.security import audit as audit_mod
from core.settings import budget as budget_mod
from core.types import now_ms

__all__ = ["overview_live"]

#: How long hostd has to answer the day's forwards before the page does without them.
FORWARDS_TIMEOUT_S = 3.0


def _rooms() -> list[dict[str, Any]] | None:
    """The broker's live rooms, `[]` where no broker is named (nothing else starts one), and `None` where it is named and could not be asked."""
    if not os.environ.get(URL_ENV):
        return []
    try:
        return [room for room in RoomsBroker().live() if isinstance(room, dict) and room.get("plugin")]
    except (RoomsError, OSError, ValueError, KeyError, TypeError):
        return None


def _egress(since_ms: int) -> dict[str, Any] | None:
    """What crossed every plugin room's smokescreen since `since_ms` (`GET /v1/egress?since_ms=`); nothing where no broker is named, and `None` where it is named and could not be asked."""
    if not os.environ.get(URL_ENV):
        return {"rooms": [], "rows": [], "truncated": False}
    try:
        return RoomsBroker().egress(since_ms=since_ms)
    except (RoomsError, OSError, ValueError, KeyError, TypeError):
        return None


def _forwards(since_ms: int) -> dict[str, Any] | None:
    """What hostd forwarded since `since_ms` (`GET /v1/forwards?since_ms=`), or `None` where it could not be asked. A short wait: a hung hostd must not hold the page for its usual ten seconds."""
    try:
        return hostd_client.forwards(since_ms=since_ms, timeout=FORWARDS_TIMEOUT_S)
    except (RuntimeError, OSError, ValueError):
        return None


def _next_job(conn: sqlite3.Connection, now: int) -> dict[str, Any] | None:
    """The clock's next run, or nothing where the schedule cannot be read: the page does without it."""
    try:
        return schedule_read.next_job(conn, now)
    except Exception:                                                        # noqa: BLE001
        return None


@router.get("/overview/live")
def overview_live(request: Request, since: int | None = Query(None, ge=0), trace: str | None = Query(None, min_length=1, max_length=200)) -> dict:
    """`since` and `trace` are two different questions (what came after the page's cursor; one run's own newest spans), so asking both is refused."""
    if since is not None and trace is not None:
        raise HTTPException(422, {"error": "since_with_trace", "detail": "ask for what came after a cursor, or for one run's spans, not both"})
    now, sources = now_ms(), request.app.state.overview_sources
    midnight = budget_mod.start_of_today_ms(now)
    audit, partial = sources.audit.lines(audit_mod.audit_dir(), now - DAY_MS, full_since_ms=now - WINDOW_MS)
    with contextlib.closing(_conn(request)) as conn:
        return reads.overview_live(
            conn, now=now, since=since, trace=trace, audit=audit, audit_partial=partial, cards=approvals_store.pending_approvals(conn),
            flying=runbus.live_topics(), rooms=sources.rooms.get(_rooms), installed=sources.plugins.read(policystore.files()),
            chain=[slug for slug, _model in resolve_mod.resolve("chat").members], hint_ceiling=budget_mod.hint(conn),
            egress=sources.egress.get(midnight, lambda: _egress(midnight)), forwards=sources.forwards.get(midnight, lambda: _forwards(midnight)), next_job=_next_job(conn, now))
