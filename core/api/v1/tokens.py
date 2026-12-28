"""`/tokens`: the tokens an OpenAI-compatible client is given (Settings > Advanced; wall W11). The owner lists them, makes one (its value is in that one answer and never again) and
revokes one. The store is on the policy volume, which only the console writes (`core/security/client_tokens.py`). These are owner routes: `require_token` does not accept a client token, so a client cannot list, make or revoke any."""

from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, HTTPException, Request

from core.api.v1._base import guarded
from core.api.v1.account import presence_always
from core.security import client_tokens as tokens_mod

__all__ = ["list_tokens", "make_token", "revoke_token"]


@guarded.get("/tokens")
def list_tokens(request: Request) -> list[dict[str, Any]]:
    return tokens_mod.live()


@guarded.post("/tokens", status_code=201, dependencies=[Depends(presence_always)])
def make_token(request: Request, body: dict = Body(...)) -> dict[str, Any]:
    """The token as listed, plus `token`: the value, which nothing stores and nothing can show again."""
    name = body.get("name")
    if not isinstance(name, str):
        raise HTTPException(400, {"error": "bad_name", "detail": "Name the client this token is for."})
    try:
        row, token = tokens_mod.mint(name)
    except tokens_mod.BadName as exc:
        raise HTTPException(400, {"error": "bad_name", "detail": str(exc)}) from None
    except tokens_mod.NameTaken as exc:
        raise HTTPException(409, {"error": "token_name_taken", "detail": str(exc)}) from None
    except tokens_mod.TooMany as exc:
        raise HTTPException(409, {"error": "too_many_tokens", "detail": str(exc)}) from None
    except OSError as exc:
        raise HTTPException(503, {"error": "tokens_unavailable", "detail": f"The token store could not be written ({exc.__class__.__name__}); nothing was made."}) from None
    return {**row, "token": token}


@guarded.delete("/tokens/{token_id}")
def revoke_token(request: Request, token_id: str) -> dict[str, Any]:
    try:
        ended = tokens_mod.revoke(token_id)
    except OSError as exc:
        raise HTTPException(503, {"error": "tokens_unavailable", "detail": f"The token store could not be written ({exc.__class__.__name__}); nothing was revoked."}) from None
    if not ended:
        raise HTTPException(404, {"error": "no_such_token", "detail": "No live token has that id."})
    return {"revoked": True}
