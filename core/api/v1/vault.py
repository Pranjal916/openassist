"""`/api/v1/vault`: what the vault holds, its access log, and the doors in. Relays hostd, which holds the store: nothing here has a
parameter, branch or import that could ask for a value. `POST /vault` forwards an entry unread, and `PUT` and `DELETE /vault/{kind}/{name}`
replace and forget one the same way: a value is in the request and in the one call to hostd, never in an answer, a log line or a file here.
A trail hostd cannot append to is its 503 `vault-audit-unavailable`, never an empty list.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import Body, Depends, HTTPException, Query

from core.api.v1._base import guarded
from core.api.v1.account import presence_always
from core.api.v1.connect import _hostd
from core.clients import hostd as hostd_client
from core.security import admission as admission_mod
from core.security import audit as audit_mod
from core.security import rails as rails_mod
from core.security import vault_anchor

__all__ = ["vault_entries", "vault_audit_rows", "vault_forget", "vault_put", "vault_replace"]

AUDIT_ROWS = rails_mod.agent_required_positive_int("vault_audit_rows_max")

_DOWN = ("the credential boundary is not answering, so what the vault holds cannot be "
         "read. The vault service (hostd) is not running — restart it.")


@guarded.get("/vault")
def vault_entries() -> dict:
    return {"entries": _hostd(hostd_client.vault_entries, unreachable=_DOWN)}


def _in_catalog(slug: str) -> None:
    """A model key is held only for a provider the catalog lists."""
    try:
        known = admission_mod.provider(slug) is not None
    except admission_mod.NotAdmitted as exc:
        raise HTTPException(503, str(exc)) from None
    if not known:
        raise HTTPException(404, f"{slug!r} is not in the provider catalog")


@guarded.post("/vault", dependencies=[Depends(presence_always)])
def vault_put(body: dict = Body(default={})) -> dict:
    """Store one provider key or typed secret through hostd. hostd's refusal reaches the page with its reason."""
    if body.get("kind") == "api_key":
        _in_catalog(str(body.get("name") or ""))
    return _hostd(lambda: hostd_client.vault_put(body), unreachable=_DOWN)


@guarded.put("/vault/{kind}/{name}", dependencies=[Depends(presence_always)])
def vault_replace(kind: str, name: str, body: Any = Body(default=None)) -> dict:
    """Replace what is held under `name` with `{value}`, through hostd. Answers `held`, never the value."""
    value = body.get("value") if isinstance(body, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(400, {"error": "bad_value", "hint": "send {value}: the text to hold"})
    if kind == "api_key":
        _in_catalog(name)
    return _hostd(lambda: hostd_client.vault_replace(kind, name, value), unreachable=_DOWN)


@guarded.delete("/vault/{kind}/{name}")
def vault_forget(kind: str, name: str) -> dict:
    """Forget what is held under `name`, through hostd. Withdrawing reach is never gated, so a model key's provider is not looked up."""
    return _hostd(lambda: hostd_client.vault_forget(kind, name), unreachable=_DOWN)


@guarded.get("/vault/audit")
def vault_audit_rows(name: str | None = Query(default=None), kind: str | None = Query(default=None)) -> dict:
    """The access log, newest first (one held `name` if given), with the chain's verdict: `broken`
    for a break hostd found or a broken or unreadable anchor; an unfiled anchor is `unanchored`, not
    a break."""
    answer = _hostd(lambda: hostd_client.vault_audit(AUDIT_ROWS, name, kind), unreachable=_DOWN)
    anchor = vault_anchor.state(audit_mod.audit_dir())
    if anchor["state"] == "anchored":
        report = _hostd(lambda: hostd_client.vault_trail(anchor["lines"]), unreachable=_DOWN)
        if report is not None and report["lines"] < anchor["lines"]:
            anchor = {"state": "broken", "break_at": report["lines"] + 1, "findings": [
                f"vault.jsonl: the custody trail was cut after the anchor's last fold ({anchor['lines']} lines "
                f"anchored, {report['lines']} present)", *anchor["findings"]]}
    broken = answer.get("break_at") is not None or anchor["state"] in ("broken", "unreadable")
    return {"name": name, "rows": answer.get("rows", []), "chain": {
        "state": "broken" if broken else "verified", "rows": answer.get("lines", 0), "break_at": answer.get("break_at") or anchor.get("break_at"),
        "anchor": anchor["state"], "findings": anchor["findings"], "checked_ms": int(time.time() * 1000)}}
