"""`GET /v1/forwards?trace=<id>[&span=<id>]` or `GET /v1/forwards?since_ms=<ms>` — what hostd recorded for each forward under one trace (or one span of it), or of
every trace since a time (the Overview's day), for the console's Overview. Exactly one of `trace` and `since_ms`; `span` goes with `trace` only.

Rows are picked field by field (`hostd/forwards.read`, `read_since`), at most `ROWS_CEILING`, oldest first (a window that is cut keeps its newest); `truncated` says
more matched than that, and a reader that cannot see every row must not claim a call proven (`core/security/keyproof`). `full` scope, the console's
bearer alone: a turn's capability, the agent's included, cannot ask what the record says of it. It names no secret and
leaves no custody row of its own, like `GET /v1/vault/audit`, and the console reads it here because it never mounts the
`secrets` volume the record lives on.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request

from core.clients import hostd_api as api
from hostd import forwards

__all__ = ["build_router", "mount"]


def build_router(authorize) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/forwards")
    def forward_rows(request: Request, trace: str | None = Query(default=None), span: str | None = Query(default=None), since_ms: int | None = Query(default=None, ge=0),
                     limit: int | None = Query(default=None), authorization: str | None = Header(default=None)) -> api.Forwards:
        authorize(request, authorization)
        if (trace is None) == (since_ms is None):
            raise HTTPException(status_code=400, detail="ask for one trace or for the rows since a time, not both and not neither")
        if trace is not None and not trace.strip():
            raise HTTPException(status_code=400, detail="trace is required")
        limit = forwards.ROWS_CEILING if limit is None else limit
        if not 1 <= limit <= forwards.ROWS_CEILING:
            raise HTTPException(status_code=400, detail=f"limit is between 1 and {forwards.ROWS_CEILING}")
        if span is not None and (since_ms is not None or not forwards.valid_span(span)):
            raise HTTPException(status_code=400, detail="span must be a 32-character lowercase hex id, and goes with a trace")
        rows, truncated = forwards.read_since(since_ms, limit) if since_ms is not None else forwards.read(trace.strip(), limit, span or "")
        return api.Forwards(forwards=rows, truncated=truncated)

    return router


def mount(app: Any, authorize) -> None:
    app.include_router(build_router(authorize))
