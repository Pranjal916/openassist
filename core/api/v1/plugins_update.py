"""`POST /api/v1/plugins/{name}/update`: bring an installed plugin to the pin its source names now, on the owner's tap and no other (`docs/specs/plugins.md`).
`GET` reads what the tap would change first (`update.preview`), with the same refusals.

It answers `{job}` at once, or a refusal before any room starts: 404 `no_such_plugin`, 409 `plugin_off`, `source_not_updatable` (the plugin's
recorded source can no longer be read again, e.g. it left the checked list) or `up_to_date`, 503 `checked_list_unreadable`. The update itself
takes as long as an install, on a thread, and is followed at `GET /plugins/install/{job}`: `needs_accept` with a `card_id` (a `PLUGIN:update`
approval, decided at `POST /approvals/{id}/decide`) when the new pin can do more than the accepted one, else `installed` with `says`, what was
written (or that the plugin is at the pin its source names). Nothing starts an update but this route, and it takes no body: the source is the
origin the plugin's sealed spec records, never one the request names and never the plugin's name alone. It is the owner's: the agent holds no
bearer that opens it (`tests/api/test_the_agents_hop_writes_nothing.py`). The use case is `core.plugins.app.update`.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Any

from fastapi import HTTPException, Request

from core.api.v1._base import guarded
from core.api.v1 import plugins_install
from core.api.v1.plugins_install import card_pending
from core.api.v1.plugins_pages import listed_of
from core.api.v1.spaces import rearm_rules_of
from core.db import migrate as migrations
from core.plugins.adapters import policystore
from core.plugins.adapters.changes import PluginChanges
from core.plugins.adapters.sentinel import PRINCIPAL, Reloader
from core.plugins.app import update
from core.plugins.app.install import trace_of
from core.plugins.ports import StoreError
from core.security import audit as audit_mod
from core.types import plugin_title

__all__ = ["collaborators", "update_plugin", "update_preview"]

_STATUS = {"missing": 404, "state": 409}
#: What an update takes of an install's collaborators: the checked list, the broker, the tickets, the staging place, the profile and the day,
#: the vault, and the registry a registry plugin is read again from with the hosts it is given.
INSTALLS = ("load", "rooms", "tickets", "staging", "profile", "today", "vault", "registry", "known")


def collaborators(db: Any) -> dict[str, Any]:
    """What an update runs on: an install's (`plugins_install.collaborators`, which alone wires the staging place), with the card it files as
    an update's, and the plugin store it reads and writes, the activity it keeps and the sentinel's reload."""

    def file(job: str, card: dict[str, Any]) -> int | None:
        with contextlib.closing(migrations.connect(db)) as conn:
            return audit_mod.file_plugin_install(conn, trace=trace_of(job), job=job, plugin=card, by=f"job:{PRINCIPAL}", rule="PLUGIN:update")

    wired = {key: value for key, value in plugins_install.collaborators(db).items() if key in INSTALLS}
    return {**wired, "file": file, "store": policystore.files(), "changes": PluginChanges(lambda: migrations.connect(db)), "sentinel": Reloader(),
            "landed": lambda plugin: rearm_rules_of(db, plugin)}


@guarded.get("/plugins/{name}/update")
def update_preview(name: str, request: Request) -> dict:
    """What tapping Update would change: the versions and images it moves between and what the checked entry lets it do that it could not."""
    wiring = collaborators(request.app.state.openassist_db)
    listed = listed_of(wiring)
    try:
        return {**update.preview(name, store=wiring["store"], listed=listed, profile=wiring["profile"](), today=wiring["today"]()),
                "title": plugin_title(name)}
    except update.Refusal as exc:
        raise HTTPException(_STATUS[exc.kind], {"error": exc.code, "detail": str(exc)}) from None
    except StoreError as exc:
        raise HTTPException(503, {"error": "store_unreadable", "detail": str(exc)}) from None


@guarded.post("/plugins/{name}/update")
def update_plugin(name: str, request: Request) -> dict:
    db = request.app.state.openassist_db
    wiring = collaborators(db)
    try:
        source = update.begin(name, store=wiring["store"], listed=listed_of(wiring))
    except update.Refusal as exc:
        raise HTTPException(_STATUS[exc.kind], {"error": exc.code, "detail": str(exc)}) from None
    installs = request.app.state.plugin_installs
    waiting = plugins_install.card_waiting(db)
    # The names the other installed plugins and the waiting cards declare, which a registry server's update may not take (`update.run`).
    claimed = lambda other: {*wiring["store"].secret_names(other_than=other), *installs.declared(waiting, other)}  # noqa: E731
    kept, fresh = plugins_install.begin(installs, source, card_pending(db), update=True, name=name)
    if fresh:
        threading.Thread(target=update.execute, args=(installs, kept), kwargs={"name": name, "claimed": claimed, **wiring},
                         name=f"plugin-update-{kept.id[:8]}", daemon=True).start()
    return {"job": kept.id}
