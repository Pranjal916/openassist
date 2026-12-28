"""`POST /api/v1/plugins/{name}/secrets`: the owner types the token a plugin's sealed spec names (`docs/specs/plugins.md`).

The console is the relay for one value. It checks the name is a `token` the plugin's `spec.json` declares (`core.plugins.app.typed`), forwards
the value to hostd's vault with the plugin's name (hostd keeps it for that plugin alone), which holds it in the room mount and lends it to that plugin's room, whose accepted spec names it, as a 0400 file, and answers
`{name, held: true}`. It stores nothing, logs nothing and echoes nothing: the value is in the request and in the one call to hostd. Replace
and forget are `PUT` and `DELETE /vault/{kind}/{name}` (`vault.py`). The owner's alone: the agent holds no bearer that opens it
(`tests/api/test_the_agents_hop_writes_nothing.py` walks every mutating route).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import Body, Depends, HTTPException, Request

from core.api.v1._base import guarded
from core.api.v1.account import presence_always
from core.api.v1.connect import _hostd
from core.api.v1.plugins_settings import refused
from core.api.v1.spaces import rearm_rules_of
from core.clients import hostd
from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.plugins.adapters.keys import KeyRefusals
from core.plugins.app import postures, typed

__all__ = ["provide_secret"]

_DOWN = "the credential boundary is not answering, so the secret cannot be kept. The vault service (hostd) is not running — restart it."


def _bad(error: str, hint: str) -> HTTPException:
    return HTTPException(400, {"error": error, "hint": hint})


@guarded.post("/plugins/{name}/secrets", dependencies=[Depends(presence_always)])
def provide_secret(name: str, request: Request, body: Any = Body(default=None)) -> dict:
    body = body if isinstance(body, dict) else {}
    secret, value = body.get("name"), body.get("value")
    if not isinstance(secret, str) or not secret:
        raise _bad("bad_secret", "name is the secret to give a value for")
    if not isinstance(value, str) or not value.strip():
        raise _bad("bad_value", "value is the text to keep")
    try:
        row, origin = typed.typed_row(policystore.files(), name, secret)
    except postures.Refusal as exc:
        raise refused(exc) from None
    kept = _hostd(lambda: hostd.vault_replace("secret", row.name, value, name, origin), unreachable=_DOWN)
    if not (isinstance(kept, Mapping) and kept.get("held") is True):
        raise HTTPException(502, {"error": "vault_answer", "hint": "the vault did not say it holds the secret, so it may not"})
    # A NEW KEY IS NOT THE ONE ITS SERVICE REFUSED: the plugin's "Key rejected" goes, and its next call says whether this one works.
    KeyRefusals(lambda: migrations.connect(request.app.state.openassist_db)).clear(name)
    rearm_rules_of(request.app.state.openassist_db, name)       # and its watches paused on the old key are read again
    return {"name": row.name, "held": True}
