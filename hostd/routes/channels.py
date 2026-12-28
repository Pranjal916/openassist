"""`/v1/channels/{platform}/entry`: a chat channel's vault entry (the bot's token and the owner binding), lent to the `channels` service alone.

The service (`core/channels/service.py`) runs the platforms' clients through its own smokescreen; hostd runs none and reaches no
chat host. Scope `channels` opens to the hop gate's name for that uid and to no bearer (`hostd/identity.py`), so each read is a custody row
naming the service. A PUT is checked again here (`registry.entry`): a service gone wrong stores ids and one token, nothing else.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException, Request

from core.channels.registry import entry
from core.security import vault as vault_mod
from hostd.secrets import CHANNEL_MOUNT

__all__ = ["PATH", "mount"]

PATH = "/v1/channels/{platform}/entry"
_NAME = re.compile(r"[a-z0-9]{1,32}")


def _named(platform: str) -> str:
    if not _NAME.fullmatch(platform):
        raise HTTPException(status_code=404, detail="a platform is 1 to 32 lowercase letters and digits")
    return platform


def mount(app: Any, authorize) -> None:
    router = APIRouter()

    @router.get(PATH)
    def lend(platform: str, request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(request, authorization)
        held = vault_mod.LocalEncryptedStore().get(CHANNEL_MOUNT, _named(platform))
        if held is None:
            raise HTTPException(status_code=404, detail=f"{platform!r} is not enrolled")
        return dict(held)

    @router.put(PATH)
    def hold(platform: str, request: Request, body: Any = Body(default=None),
             authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(request, authorization)
        try:
            checked = entry(body, _named(platform))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        vault_mod.LocalEncryptedStore().put(CHANNEL_MOUNT, platform, checked)
        return {"platform": platform, "stored": True}

    @router.delete(PATH)
    def forget(platform: str, request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize(request, authorization)
        return {"platform": platform, "forgotten": bool(vault_mod.LocalEncryptedStore().delete(CHANNEL_MOUNT, _named(platform)))}

    app.include_router(router)
