"""`GET /api/v1/sessions/{id}/trace`: the whole conversation as one read.

Read-only (`_conn`). What a turn shows is `core.views.reads.conversation`'s call, not this route's.
"""

from __future__ import annotations

import contextlib

from fastapi import HTTPException, Request

from core.api.v1._base import _conn, router
from core.views.reads.conversation import conversation_trace


@router.get("/sessions/{session_id}/trace")
def session_trace(request: Request, session_id: str) -> dict:
    with contextlib.closing(_conn(request)) as c:
        found = conversation_trace(c, session_id)
    if found is None:
        raise HTTPException(404, "no such session")
    return found
