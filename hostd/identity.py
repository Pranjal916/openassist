"""Which service is calling the vault, and which routes the policy grants it.

`config/policy.json` carries `services.vault`: for each service the hop table admits to the vault's
socket, the routes it may reach. `deploy/uids.table` is the other half: `load` refuses to start when the
two disagree, naming the key, so a caller the table admits is never left without an entry and an entry
never grants a route to a service the table does not admit.

A unix caller is named by the hop gate from SO_PEERCRED (`core/util/hops.gated` sets it as the request's
client). A TCP peer has no uid and is never named a hop caller: the vault's own loopback (its healthcheck)
is named `vault` and may reach `/healthz` only; every other TCP peer is unnamed and refused.

The grants are read once, at start. The vault has no reload, so a change to the block takes a restart.
They are enforced when the vault serves on its gated socket (`OPENASSIST_HOP_DIR` set); with it unset
(the host lane, where every peer is a loopback address) only the rooms broker's route is walled, as before.
A route is granted by its template, as `app.openapi()` writes it; an entry ending in `/` grants every
route under it.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import HTTPException, Request

from core import datadir
from core.util import hops

__all__ = ["CALLEE", "ONLY", "ROOMS", "Grants", "IdentityError", "load", "admit"]

CALLEE = "vault"
ROOMS = "rooms"
#: The scopes that open to one hop-named caller and to no bearer: the rooms broker's room secrets, the channels service's entries.
ONLY = {"rooms": ROOMS, "channels": "channels"}
_LOOPBACK = frozenset({"127.0.0.1", "::1"})
_SELF = "vault"


class IdentityError(ValueError):
    """The policy and the hop table disagree about who may call the vault; the message names the key."""


class Grants:
    def __init__(self, unix: dict[str, list[str]]):
        self.unix = unix

    def routes(self, caller: str) -> list[str]:
        return self.unix.get(caller) or []

    def caller_of(self, request: Request) -> str:
        host = request.client.host if request.client else ""
        if host in self.unix:
            return host
        if host in _LOOPBACK:
            return _SELF
        return ""

    def allows(self, caller: str, route: str) -> bool:
        if caller == _SELF:
            return route == "/healthz"
        return any(route == r or (r.endswith("/") and route.startswith(r)) for r in self.routes(caller))


def _routes(key: str, value) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(r, str) and r.startswith("/") for r in value):
        raise IdentityError(f"{key} must list the absolute routes it may reach (an empty list is not a grant)")
    if len(set(value)) != len(value):
        raise IdentityError(f"{key} lists a route twice")
    return list(value)


def load(*, policy_path: Path | None = None, table: hops.Table | None = None) -> Grants | None:
    """The grants, or None when this process is not behind the hop gate. Refuses naming the key."""
    if hops.hop_dir() is None:
        return None
    path = policy_path or datadir.shipped_root() / "config" / "policy.json"
    try:
        block = (json.loads(path.read_text(encoding="utf-8")).get("services") or {}).get(CALLEE)
    except (OSError, ValueError) as exc:
        raise IdentityError(f"{path} cannot be read for services.{CALLEE}: {exc}") from exc
    if not isinstance(block, dict):
        raise IdentityError(f"services.{CALLEE} is required in {path}: it lists the routes each caller the "
                            f"hop table admits to the vault may reach")
    table = table or hops.load()
    unix = {name: _routes(f"services.{CALLEE}.{name}", v) for name, v in block.items()}
    want = set(table.callers_of(CALLEE))
    for name in sorted(want - set(unix)):
        raise IdentityError(f"services.{CALLEE}.{name} is missing: the hop table admits {name} "
                            f"to the vault, so the policy must say which routes it may reach")
    for name in sorted(set(unix) - want):
        raise IdentityError(f"services.{CALLEE}.{name} names a service the hop table does not "
                            f"admit to the vault")
    return Grants(unix)


def admit(grants: Grants | None, request: Request, route: str, scope: str) -> str:
    """The caller's name, or the refusal. A route in `ONLY` answers its one caller alone, 401 to anyone else."""
    host = request.client.host if request.client else ""
    caller = grants.caller_of(request) if grants else host
    only = ONLY.get(scope)
    ok = grants.allows(caller, route) if grants else (host == only if only else host not in ONLY.values())
    if only and caller != only:
        ok = False
    if not ok:
        who = caller or f"an unnamed peer ({host}: not a hop caller and not loopback)"
        raise HTTPException(status_code=401 if scope in ONLY else 403,
                            detail=f"service-not-granted: {who} is not granted this route by the policy's "
                                   f"services.{CALLEE} block")
    return caller
