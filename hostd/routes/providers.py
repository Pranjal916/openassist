"""`/v1/providers`: holding, forgetting and listing a provider's key.

The value goes one way: `PUT` answers whether it was stored, `GET` answers presence. `_key_for` in `chat.py` is the
only reader. The write is here because a key written by `web` would land on its own volume, unseen by this process.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException, Request

from core.security import admission as admission_mod
from core.security import vault as vault_mod
from core.clients import hostd_api as api
from hostd import chosen as chosen_mod
from hostd.routes import vaultmeta

__all__ = ["build_router", "mount"]


def build_router(authorize) -> APIRouter:
    """The three provider-key routes, bound to the app's own authorizer — `chat.py`'s
    `build_router` shape exactly, for the same reason: one seam, not a second one that could
    drift from it."""
    router = APIRouter()

    @router.put("/v1/providers/{slug}/key")
    def provider_key_put(slug: str, request: Request, body: dict = Body(default={}),
                         authorization: str | None = Header(default=None)) -> api.ProviderKeyStored:
        """Hold this provider's key. Answers that it is held, never what it is."""
        authorize(request, authorization)
        key = str((body or {}).get("key") or "").strip()
        if not key:
            raise HTTPException(status_code=400, detail="key is required")
        try:
            result = vault_mod.LocalEncryptedStore().put(
                admission_mod.PROVIDER_MOUNT, slug, {"key": key})
        except vault_mod.VaultAuditUnavailable: raise
        except (ValueError, vault_mod.VaultError) as exc:
            # 400: a slug with a separator or leading dot is a person's keystroke, not a server fault.
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return api.ProviderKeyStored(slug=slug, stored=True, version=(result or {}).get("version"))

    @router.delete("/v1/providers/{slug}/key")
    def provider_key_delete(slug: str, request: Request,
                            authorization: str | None = Header(default=None)) -> api.ProviderKeyForgotten:
        """Forget it. Always allowed and always immediate — withdrawing reach never waits."""
        authorize(request, authorization)
        forgotten = False
        try:
            forgotten = bool(vault_mod.LocalEncryptedStore()
                             .delete(admission_mod.PROVIDER_MOUNT, slug))
        except vault_mod.VaultAuditUnavailable: raise
        except vault_mod.VaultError: pass
        return api.ProviderKeyForgotten(slug=slug, forgotten=forgotten)

    @router.get("/v1/providers")
    def providers_held(request: Request,
                       authorization: str | None = Header(default=None)) -> api.ProvidersHeld:
        """Which provider slugs this process holds a key for: presence and metadata only, via `status()`, never `get()`.

        Polled by the Models page, so it leaves a row per change, not per poll (`vaultmeta.described`).
        """
        authorize(request, authorization)
        try:
            described = vaultmeta.described(admission_mod.PROVIDER_MOUNT)
        except vault_mod.VaultAuditUnavailable: raise
        except vault_mod.VaultError: described = {}
        held = {slug: {
            "enrolled": bool(status.get("present")),
            "version": status.get("version"),
            "created": status.get("created_time") or "",
            "updated": status.get("updated_time") or "",
            "custodian": status.get("custodian") or "",
        } for slug, status in described.items()}
        return api.ProvidersHeld(providers=held, mount=admission_mod.PROVIDER_MOUNT)

    @router.get("/v1/models/chosen")
    def models_chosen(request: Request, authorization: str | None = Header(default=None)) -> api.ModelsChosen:
        """The pairs the owner chose and the observe counters (`hostd/chosen.py`): names, never a key."""
        authorize(request, authorization)
        return _answer()

    @router.put("/v1/models/chosen")
    def models_chosen_put(request: Request, body: dict = Body(default={}),
                          authorization: str | None = Header(default=None)) -> api.ModelsChosen:
        """Add pairs as one owner act (`source`), or drop them. `full` alone (`server.ROUTE_SCOPES`): a turn's capability never widens what
        the owner chose."""
        authorize(request, authorization)
        add, remove = _pairs(body, "add"), _pairs(body, "remove")
        source = (body or {}).get("source")
        if source not in chosen_mod.SOURCES:
            raise HTTPException(status_code=400, detail=f"source must be one of {', '.join(chosen_mod.SOURCES)}")
        seq = (body or {}).get("seq")
        if seq is not None and (not isinstance(seq, int) or isinstance(seq, bool) or seq < 0):
            raise HTTPException(status_code=400, detail="seq must be a whole number")
        return _changed(lambda: chosen_mod.change(add, remove, source=source, replace=(body or {}).get("replace") is True, seq=seq))

    @router.post("/v1/models/chosen/remove")
    def models_chosen_remove(request: Request, body: dict = Body(default={}),
                             authorization: str | None = Header(default=None)) -> api.ModelsChosen:
        """`{pairs}` drops those pairs whatever acts added them; `{slug}` drops every pair of one provider. One of the two. `full` alone."""
        authorize(request, authorization)
        slug = (body or {}).get("slug")
        if ((body or {}).get("pairs") is not None) == (slug is not None):
            raise HTTPException(status_code=400, detail="send pairs or slug, one of the two")
        if slug is not None:
            if not (isinstance(slug, str) and slug.strip() and len(slug) <= _NAME_MAX):
                raise HTTPException(status_code=400, detail="slug must be a provider name")
            return _changed(lambda: chosen_mod.remove_slug(slug.strip()))
        pairs = _pairs(body, "pairs")
        return _changed(lambda: chosen_mod.change([], pairs, source="settings"))

    @router.put("/v1/models/enforce")
    def models_enforce(request: Request, body: dict = Body(default={}),
                       authorization: str | None = Header(default=None)) -> api.ModelsChosen:
        """`{on}` turns refusing models the owner did not choose on or off. On also sends `roles`: every role in `chosen.ROLES`, each the
        `[provider, model]` pairs it answers from now; a 409 names each role on a pair not chosen. `full` alone."""
        authorize(request, authorization)
        on, roles = (body or {}).get("on"), (body or {}).get("roles")
        if not isinstance(on, bool):
            raise HTTPException(status_code=400, detail="on must be true or false")
        if on and not (isinstance(roles, dict) and set(chosen_mod.ROLES) <= set(roles)):
            raise HTTPException(status_code=400, detail=f"roles must name each of {', '.join(chosen_mod.ROLES)}")
        resolved = {role: _pairs(roles or {}, role) for role in chosen_mod.ROLES} if on else {}
        failing: dict = {}
        answer = _changed(lambda: failing.update(chosen_mod.enforce(on, resolved)))
        if failing:
            raise HTTPException(status_code=409, detail={"error": "roles_not_chosen",
                                                         "roles": {role: [list(p) for p in found] for role, found in failing.items()}})
        return answer

    return router


def _answer() -> api.ModelsChosen:
    return api.ModelsChosen(pairs=chosen_mod.rows(), observed=chosen_mod.observed(), **chosen_mod.switch())


def _changed(act) -> api.ModelsChosen:
    try:
        act()
    except OSError:
        # The record was left as it was (`chosen_mod.change`: atomic, and never written over one it could not read); the console logs it.
        raise HTTPException(status_code=503, detail="the chosen-models record could not be written; it was left as it was") from None
    return _answer()


#: Longest provider slug or model name a pair may carry: a name, not a payload.
_NAME_MAX = 200


def _pairs(body: dict, field: str) -> list[tuple[str, str]]:
    """`body[field]` as `(slug, model)` pairs, or the 400 naming the field (never echoing a value)."""
    raw = (body or {}).get(field) or []
    out = []
    for row in raw if isinstance(raw, list) else [None]:
        if not (isinstance(row, list) and len(row) == 2 and all(isinstance(p, str) and p.strip() and len(p) <= _NAME_MAX for p in row)):
            raise HTTPException(status_code=400, detail=f"{field} must be a list of [provider, model] pairs of names")
        out.append((row[0].strip(), row[1].strip()))
    return out


def mount(app: Any, authorize) -> None:
    app.include_router(build_router(authorize))
