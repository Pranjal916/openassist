"""Standing grants, listed and revoked here. ITS OWN MODULE, registered before `approvals.py`: `GET
/approvals/grants` would otherwise meet `GET /approvals/{approval_id}` first and answer 422. NOTHING
HERE WRITES A GRANT (only the gateway does); a revoke can only take away, so neither route needs an
approval card.
"""
from __future__ import annotations

import contextlib

from fastapi import HTTPException, Request

from core.api.v1._base import _conn, _decider, _writable, guarded, router
from core.security import standing_grants


@router.get("/approvals/grants")
def approval_grants(request: Request) -> dict:
    """Every standing grant: `id`, `what` (tool and target), `scope` (`run`, `chat` for a private mark allowed in a chat, or `task`),
    `granted_at`, `until` (unix ms), `given_by` (null if the ledger has no such row), `last_used`
    (null while unused)."""
    try:
        grants = standing_grants.list_grants()
    except standing_grants.GrantsUnavailable as exc:
        raise HTTPException(503, {"error": "gateway_unavailable", "detail": str(exc)}) from exc
    with contextlib.closing(_conn(request)) as conn:
        return {"grants": standing_grants.given_and_last_used(conn, grants)}


@guarded.post("/approvals/grants/{grant_id}/revoke")
def revoke_approval_grant(request: Request, grant_id: str) -> dict:
    """Drop one grant, so the next call it covered asks again. 404 when the gateway holds no live
    grant with that id (unknown, foreign or already expired); every revoke is audited."""
    try:
        listed = {g.get("id"): g for g in standing_grants.list_grants()}
        if not standing_grants.revoke_grant(grant_id):
            raise HTTPException(404, {"error": "no_such_grant",
                                      "detail": "no standing grant has that id"})
    except standing_grants.GrantsUnavailable as exc:
        raise HTTPException(503, {"error": "gateway_unavailable", "detail": str(exc)}) from exc
    with contextlib.closing(_writable(request)) as conn:
        audit_id = standing_grants.record_revoke(
            conn, grant_id=grant_id, grant=listed.get(grant_id), by=_decider(request))
    return {"id": grant_id, "revoked": True, "audit_id": audit_id}
