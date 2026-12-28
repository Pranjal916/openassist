"""`GET /agents` — the principals around the one door. Read-only by construction: the only handler
is a GET, so anything that would change an agent gets the router's 405. Composed in
`core/views/reads/agents.py`."""
from __future__ import annotations

import contextlib

from fastapi import Request

from core.views import reads
from core.api.v1._base import _conn, router
from core.api.v1.ledger import _audit_lines
from core.jobs import chainstate as chainstate_mod
from core.views.reads import agents as agents_mod
from core.security import audit as audit_mod
from core.security import rails as rails_mod
from core.types import now_ms


def _decisions_today(now: int) -> int | None:
    """How many calls were decided today, through the one reader `GET /audit` uses. `None`
    when this instance keeps no audit log: a missing log is not a quiet day."""
    directory = audit_mod.audit_dir()
    if not directory.is_dir():
        return None
    return int(_audit_lines(directory, 1, day=agents_mod.day_iso(now))["total"])


@router.get("/agents")
def list_agents(request: Request) -> dict:
    now = now_ms()
    with contextlib.closing(_conn(request)) as c:
        return reads.agents_dict(c, rails_mod.effective()[0], now_ms=now,
                                 decisions_today=_decisions_today(now),
                                 chain=chainstate_mod.state(c))
