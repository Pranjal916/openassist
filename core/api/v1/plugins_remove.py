"""`GET /api/v1/plugins/{name}/removal` and `DELETE /api/v1/plugins/{name}`: what removing a plugin does, read first and then done (`docs/specs/plugins.md`).

The read is a GET, not a `?dry_run` on the DELETE: a verb that deletes should not be one dropped parameter from deleting, and a GET can be
asked by a page, a retry or a crawler any number of times. It answers `{name, blocked, goes, stays}`, lines of `{kind, name?, says}` the
page prints as they are (the Remove button's dialog); `blocked` is `{code: "call_running", says}` while a call of the plugin's is running,
which the DELETE then refuses with a 409. The DELETE answers the same lines it did, `removed: true` and `left`, the cleanup steps that did
not happen. Both are the owner's and neither takes an approval; the agent holds no bearer that opens them. The use case is
`core.plugins.app.removal`.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from core.api.v1._base import guarded
from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.plugins.adapters.hostd import HostdGrants, HostdVault
from core.plugins.adapters.keys import KeyRefusals
from core.plugins.adapters.rooms import ConsoleRooms
from core.plugins.adapters.sentinel import Reloader
from core.plugins.adapters.skills import PluginSkills
from core.plugins.app.removal import Refusal, Removal

__all__ = ["collaborators", "plugin_removal", "remove_plugin"]

_STATUS = {"missing": 404, "state": 409, "unavailable": 503}


def collaborators(db: Any) -> dict[str, Any]:
    """What a removal runs on: the plugin store, the rooms broker, the skills registry, the sentinel's reload, hostd's grants and the vault that keeps the plugin's typed tokens."""
    return {"store": policystore.files(), "rooms": ConsoleRooms(), "skills": PluginSkills(lambda: migrations.connect(db)),
            "sentinel": Reloader(), "grants": HostdGrants(), "vault": HostdVault()}


def _refused(exc: Refusal) -> HTTPException:
    return HTTPException(_STATUS[exc.kind], {"error": exc.code, "detail": str(exc)})


@guarded.get("/plugins/{name}/removal")
def plugin_removal(name: str, request: Request) -> dict:
    try:
        return Removal(**collaborators(request.app.state.openassist_db)).plan(name).to_dict()
    except Refusal as exc:
        raise _refused(exc) from None


@guarded.delete("/plugins/{name}")
def remove_plugin(name: str, request: Request) -> dict:
    try:
        done = Removal(**collaborators(request.app.state.openassist_db)).remove(name)
    except Refusal as exc:
        raise _refused(exc) from None
    seen = done.plan.to_dict()
    # ITS KEY GOES WITH IT (the vault forgets the plugin's typed tokens), so a refusal of that key is no word about a plugin installed under the name later.
    KeyRefusals(lambda: migrations.connect(request.app.state.openassist_db)).clear(name)
    return {"removed": True, "name": name, "goes": seen["goes"], "stays": seen["stays"],
            "left": [{"step": left.step, "says": left.says} for left in done.left]}
