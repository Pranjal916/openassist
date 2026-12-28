"""`GET /waiting/plans`: the runs held at their plan, which wait on the owner's yes and file no card (`core/views/reads/waiting.py`).

The owner's read, behind the bearer like the approvals list the shell's one number adds it to (`frontend/src/kernel/lib/needsyou.tsx`). A plan is answered in its conversation (Accept,
Change) or by `POST /runs/{id}/cancel` with `{"reason": "plan-rejected"}`, which closes one whose plan can no longer be drawn too (`card` false).
"""

from __future__ import annotations

import contextlib

from fastapi import Request

from core.api.v1._base import _conn, router
from core.views.reads import waiting as waiting_mod

__all__ = ["plans_waiting"]


@router.get("/waiting/plans")
def plans_waiting(request: Request) -> list[dict]:
    """Every run held at its plan, newest first: `{kind, trace_id, session_id, title, since_ms, card}`."""
    with contextlib.closing(_conn(request)) as conn:
        return waiting_mod.held_plans(conn)
