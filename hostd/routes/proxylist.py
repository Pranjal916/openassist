"""`/v1/egress` — the owner's model hosts on the vault's proxy (`hostd/proxylist.py`).

`PUT` WIDENS, SO IT TAKES THE ACCOUNT PASSWORD AND CHECKS IT HERE: the console's bearer alone is not enough, so a console bug cannot send a
key anywhere on its own. The password is read off the body and never stored, echoed or logged. `DELETE` withdraws and asks nothing. Every
route is `full` (`hostd/server.ROUTE_SCOPES`): a turn's capability opens none of them.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException, Request

from core.clients import hostd_api as api
from core.security import admission as admission_mod
from core.security import hoststore as hoststore_mod
from core.security import vault as vault_mod
from hostd import chosen as chosen_mod
from hostd import proxylist as proxylist_mod
from hostd.routes import account as account_mod

__all__ = ["build_router", "mount"]


def _hosts() -> api.EgressHosts:
    try:
        proxylist_mod.reconcile()
        listed = {(r["slug"], r["host"], r["port"]) for r in proxylist_mod.published()}
        held = proxylist_mod.rows()
    except (OSError, ValueError, hoststore_mod.StoreError) as exc:
        raise HTTPException(status_code=503, detail=f"the vault's proxy list could not be read: {exc}") from None
    return api.EgressHosts(hosts=[api.EgressHost(slug=r["slug"], url=r.get("url", ""), host=r.get("host", ""), port=r.get("port", 0),
                                                 listed=(r["slug"], r.get("host"), r.get("port")) in listed) for r in held],
                           copied=proxylist_mod.copy_path() is not None)


def _password_opens(password: object) -> None:
    """403 unless `password` opens the owner's account, checked against the vault's own verifier."""
    if not isinstance(password, str) or not password:
        raise HTTPException(status_code=403, detail={"error": "presence_required", "detail": "Allowing a model host takes your account password."})
    try:
        status = account_mod.status()
        opened = status.get("exists") and account_mod.verify(str(status.get("username") or ""), password).get("ok")
    except vault_mod.VaultAuditUnavailable: raise
    except vault_mod.VaultError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not opened:
        raise HTTPException(status_code=403, detail={"error": "wrong_password", "detail": "That is not your account password. Nothing was allowed."})


def build_router(authorize) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/egress")
    def egress_hosts(request: Request, authorization: str | None = Header(default=None)) -> api.EgressHosts:
        """The hosts the owner typed and whether the proxy carries each (its card is approved). Writes the proxy's copy when it is stale."""
        authorize(request, authorization)
        return _hosts()

    @router.put("/v1/egress/{slug}")
    def egress_put(slug: str, request: Request, body: dict = Body(default={}),
                   authorization: str | None = Header(default=None)) -> api.EgressHosts:
        """`{url, password}`: the owner typed this endpoint for `slug`. The proxy carries it once the provider's card for that URL is approved."""
        authorize(request, authorization)
        body = dict(body or {})
        password = body.pop("password", None)
        try:
            known = admission_mod.provider(slug)
        except admission_mod.NotAdmitted as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None
        if known is None:
            raise HTTPException(status_code=404, detail=f"{slug!r} is not in the provider catalog")
        try:
            proxylist_mod.check(str(body.get("url") or ""))
        except proxylist_mod.Refused as exc:
            raise HTTPException(status_code=400, detail={"error": "proxy_refuses", "why": exc.code, "detail": str(exc)}) from None
        _password_opens(password)
        before = next((r.get("url") for r in proxylist_mod.rows() if r.get("slug") == slug), None)
        try:
            row = proxylist_mod.add(slug, str(body.get("url")))
        except (OSError, hoststore_mod.StoreError) as exc:
            raise HTTPException(status_code=503, detail=f"the vault's proxy list could not be written: {exc}") from None
        if before is not None and before != row.get("url"):
            # A MODEL CHOSEN ON THE OLD ADDRESS IS NOT A CHOICE ON THE NEW ONE: the owner chooses again on the Models page.
            try:
                chosen_mod.remove_slug(slug)
            except OSError as exc:
                raise HTTPException(status_code=503, detail=f"the models chosen on the old address could not be cleared: {type(exc).__name__}") from None
        return _hosts()

    @router.delete("/v1/egress/{slug}")
    def egress_delete(slug: str, request: Request, authorization: str | None = Header(default=None)) -> api.EgressHosts:
        """Take the provider's host off the proxy. Asks nothing: withdrawing reach never waits."""
        authorize(request, authorization)
        try:
            proxylist_mod.remove(slug)
        except (OSError, ValueError, hoststore_mod.StoreError) as exc:
            raise HTTPException(status_code=503, detail=f"the vault's proxy list could not be written: {exc}") from None
        return _hosts()

    return router


def mount(app: Any, authorize) -> None:
    app.include_router(build_router(authorize))
