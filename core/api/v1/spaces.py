"""`/api/v1/spaces`: the spaces the owner has installed (`docs/specs/spaces.md`), one of them by name (P3-17b), the blocks of one with the state and last
result of its watch rules (P3-19), the removal of one (P3-18), the templates a new one starts from, asking for one from a template, and the owner's layout of one
(Customize). The owner's routes, behind the bearer like the rest; the use cases are `core.spaces.app.listing`, `.blocks`, `.removal`, `.draft` and `.layout`.
A space that cannot be read is a 503, never a shorter list.

A space is installed by `POST /plugins/install` and the tap on its card, like a plugin (`space_route` is what that install is wired with). `POST /spaces` writes
no space: it keeps a draft, which makes `checked:<name>` the owner's own card for a day (`app/draft.py`).
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from collections.abc import Collection
from typing import Any

from fastapi import Body, HTTPException, Request

from core import lab as lab_file
from core.api.v1._base import _conn, _decider, _writable, guarded
from core.db import migrate as migrations
from core.memory import ports as memory_errors
from core.memory.factory import service as memory_service
from core.plugins.adapters import policystore
from core.plugins.ports import SpaceRefused
from core.plugins.ports import StoreError as PluginsStoreError
from core.security import standing_grants
from core.settings import store as settings_mod
from core.spaces.adapters import checked
from core.spaces.adapters import presets as shipped_presets
from core.spaces.adapters import templates as shipped
from core.spaces.adapters.drafts import SqliteDrafts
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app import arrange
from core.spaces.app import draft as drafting
from core.spaces.app import layout as laying
from core.spaces.app import presets as presetting
from core.spaces.app.blocks import view
from core.spaces.app.listing import row, rows
from core.spaces.app.removal import remove
from core.spaces.app.summary import summarise
from core.spaces.app.route import DRAFT_MS, SpaceInstalls
from core.spaces.app.watch import rearm_plugin
from core.sessions import store as sessions_mod
from core.spaces.ports import Installed, Layout, StoreError
from core.api.v1.spaces_feeds import ConsoleFeeds
from core.tools.watchread import WatchReads
from core.types import now_ms
from core.workload import catalog

__all__ = ["arrange_blocks", "arrange_plugins", "ask_for_space", "block_catalog", "choose_preset", "list_presets", "list_spaces", "rearm_rules_of", "remove_space", "retry_rule",
           "set_layout", "space_blocks", "space_one", "space_route", "space_templates", "spaces_summary"]

log = logging.getLogger(__name__)


class _Templates:
    """The templates the build ships, read each time so a release that changes them is seen without a restart."""

    def all(self):  # noqa: ANN201
        return shipped.load()


class _Presets:
    """The presets the build ships, each checked against the templates, read each time like the templates."""

    def all(self):  # noqa: ANN201
        return shipped_presets.load(shipped.load())


def _sealed_areas(db: Any) -> frozenset[str]:
    """The memory areas the owner sealed, whoever owns them now (through the memory seam, as the memory page reads them): a new space is not given one. THE READ IS NEVER GUESSED: an
    unreadable seal (a space whose manifest does not name its area stays unreadable until it is fixed) is a `StoreError`, so no space is made on the guess that nothing is sealed."""
    with contextlib.closing(migrations.connect(db)) as conn:
        try:
            return memory_service(conn).sealed_areas()
        except (sqlite3.Error, memory_errors.MemoryServiceError):
            raise StoreError("The memory areas you sealed could not be read, so the space was not made. Nothing was changed; try again once Memory loads.") from None


def _noted_areas(db: Any) -> frozenset[str]:
    """The memory areas that hold a live note, whoever wrote it: a package's space is not given one (`SpaceInstalls._free`). Never guessed, as `_sealed_areas`."""
    with contextlib.closing(migrations.connect(db)) as conn:
        try:
            return frozenset(row.name for row in memory_service(conn).roster("area"))
        except (sqlite3.Error, memory_errors.MemoryServiceError):
            raise StoreError("The memory areas could not be read, so the space was not installed. Nothing was changed; try again once Memory loads.") from None


def _configured_areas() -> frozenset[str]:
    """The areas the owner's configuration names: neither a checked-list space nor a package's is given one (`SpaceInstalls._own_area`, `_free`). Never guessed, as `_sealed_areas`."""
    try:
        return memory_service().configured_areas()
    except (OSError, ValueError, memory_errors.MemoryServiceError):
        raise StoreError("The configured memory areas could not be read, so the space was not installed. Nothing was changed.") from None


def space_route(db: Any) -> SpaceInstalls:
    """The space-only install route: the checked list's spaces, the installed ones and the plugins whose names are taken."""
    return SpaceInstalls(checked.load, SqliteSpaces(lambda: migrations.connect(db)), lambda: policystore.files().names(),
                         SqliteDrafts(lambda: migrations.connect(db)), _Templates(), held_areas=lambda: _sealed_areas(db),
                         noted_areas=lambda: _noted_areas(db), configured_areas=_configured_areas)


def _chats(request: Request, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each row with `chats`, the conversations that have been spoken in and are filed under the space: a count the page draws and a read of the sessions, so it
    is composed here and not in `core.spaces`, which reaches no other feature but through its ports."""
    with contextlib.closing(_conn(request)) as conn:
        return [{**one, "chats": len(sessions_mod.listing(conn, limit=500, spoken_in_only=True, overhead=False, space=one["name"]))} for one in found]


def _unreadable(exc: StoreError) -> HTTPException:
    return HTTPException(503, {"error": "spaces_unreadable", "detail": str(exc)})


@guarded.get("/spaces")
def list_spaces(request: Request) -> list[dict[str, Any]]:
    try:
        return _chats(request, rows(SqliteSpaces(lambda: _conn(request)), SqliteLayouts(lambda: _conn(request))))
    except StoreError as exc:
        raise _unreadable(exc) from None


def _packs() -> tuple[dict[str, str], frozenset[str]]:
    """`checked:<name>` and its pack, for each checked plugin in an optional pack (`catalog.packed`), and those the owner's lab file does not opt in
    (`catalog.offered`): a template or preset that brings one is left out. `StoreError` when the catalog or the lab file cannot be read."""
    try:
        packs, opted = catalog.packed(), lab_file.read().rows
    except (OSError, ValueError) as exc:
        raise StoreError(f"the checked list could not be read ({exc})") from None
    return {f"checked:{name}": pack for name, pack in packs.items()}, frozenset(f"checked:{name}" for name in packs if name not in opted)


def _pack_of(sources: Collection[str], packs: dict[str, str]) -> str | None:
    """The pack of the first source that is in one: a template or preset that brings a pack plugin is in that pack, and is offered only with it."""
    return next((packs[source] for source in sources if source in packs), None)


@guarded.get("/spaces/templates")
def space_templates() -> list[dict[str, Any]]:
    """The templates a new space starts from, as the build ships them: what each pre-picks and the manifest it carries, and `pack`, the optional pack it
    belongs to (null for one anyone can use). Before `/spaces/{name}`, which would read `templates` as a name."""
    try:
        packs, withheld = _packs()
        return [{**template.to_dict(), "pack": _pack_of(template.space.plugins, packs)} for template in shipped.load().values()
                if withheld.isdisjoint(template.space.plugins)]
    except StoreError as exc:
        raise HTTPException(503, {"error": "templates_unreadable", "detail": str(exc)}) from None


@guarded.get("/spaces/presets")
def list_presets(request: Request) -> list[dict[str, Any]]:
    """The first-run presets with the spaces each brings and whether the owner holds each already, and `pack` as a template's: a preset with a space of
    the homelab pack is in it. Before `/spaces/{name}`, which would read `presets` as a name."""
    try:
        (packs, withheld), made = _packs(), shipped.load()
        found = presetting.listing(_Presets(), _Templates(), SqliteSpaces(lambda: _conn(request)))
        brings = [[*one["picks"], *(p for s in one["spaces"] for p in made[s["template"]].space.plugins)] for one in found]
        return [{**one, "pack": _pack_of(sources, packs)} for one, sources in zip(found, brings, strict=True) if withheld.isdisjoint(sources)]
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.post("/spaces/presets/{preset_id}")
def choose_preset(preset_id: str, request: Request) -> dict[str, Any]:
    """Choose a preset: remember it (`setup.preset`) and ask for each of its spaces the owner does not hold yet, answering the source of each card to start
    (`POST /plugins/install`). Nothing is installed or removed here; choosing the same preset again asks for nothing twice."""
    try:
        store = SqliteSpaces(lambda: _writable(request))
        todo = presetting.choose(preset_id, _Presets(), _Templates(), SqliteDrafts(lambda: _writable(request)), store, policystore.files().names(), checked.load(),
                                 now_ms(), now_ms() - DRAFT_MS)
    except ValueError as exc:
        raise HTTPException(400, {"error": "bad_preset", "detail": str(exc)}) from None
    except StoreError as exc:
        raise _unreadable(exc) from None
    with contextlib.closing(_writable(request)) as conn:
        try:
            settings_mod.set_values(conn, {"setup.preset": preset_id})
        except settings_mod.BadValue as exc:
            conn.rollback()
            raise HTTPException(400, {"error": "bad_preset", "detail": str(exc)}) from None
        conn.commit()
    return {"preset": preset_id, "spaces": todo}


@guarded.post("/spaces")
def ask_for_space(request: Request, body: object = Body(...)) -> dict[str, Any]:
    """Ask for a space from a template: `{"template", "title"?}`. Answers the name it would be installed under and the source to install it with
    (`checked:<name>`, the plugins' one card), and writes no space: nothing is installed until the owner taps that card. A space that runs nothing and
    installs nothing (`route.plain`: no plugin, no tool read on a clock) is made here and now, by the same rules a tap is held to, and answers `made`
    with no source: a name and a button, and no card."""
    try:
        store = SqliteSpaces(lambda: _writable(request))
        asked = drafting.ask(body, _Templates(), SqliteDrafts(lambda: _writable(request)), store, policystore.files().names(), checked.load(), now_ms(),
                             now_ms() - DRAFT_MS, layouts=SqliteLayouts(lambda: _conn(request)))
        made = space_route(request.app.state.openassist_db).make(asked.name)
    except (ValueError, SpaceRefused) as exc:
        raise HTTPException(400, {"error": "bad_space", "detail": str(exc)}) from None
    except (StoreError, PluginsStoreError) as exc:
        raise _unreadable(StoreError(str(exc))) from None
    if made:
        # NO CARD, BUT A RECORD: who made the space and when, as the card path's tap would have written it.
        with contextlib.closing(_writable(request)) as conn:
            standing_grants.record_space_made(conn, name=asked.name, title=asked.title, by=_decider(request))
    return {"name": asked.name, "title": asked.title, "template": asked.template, "source": "" if made else f"checked:{asked.name}", "made": made}


def _installed(name: str, request: Request) -> Installed:
    try:
        found = SqliteSpaces(lambda: _conn(request)).one(name)
    except StoreError as exc:
        raise _unreadable(exc) from None
    if found is None:
        raise HTTPException(404, {"error": "no_such_space", "detail": "No space by that name."})
    return found


def _viewed(request: Request, found: Installed, layout: Layout | None, installed: Collection[str]) -> dict[str, Any]:
    """The space's blocks as `view` gives them, and the numbers the pages say of it (`summary`): counted here, once, with the blocks the owner hid left out."""
    body = view(found, SqliteResults(lambda: _conn(request)), WatchReads(), ConsoleFeeds(lambda: _conn(request)), installed)
    return {**body, "summary": summarise(body, layout.hide if layout else ())}


@guarded.get("/spaces/summary")
def spaces_summary(request: Request) -> list[dict[str, Any]]:
    """What every installed space says of itself in numbers, for the pages that draw a row for each (Today, the Spaces page): `{name, summary}`, `summary` the same
    object `GET /spaces/{name}/blocks` carries, or null for a space whose blocks could not be read, whatever the fault was, which is not a quiet space: one space's fault never fails the list. Before `/spaces/{name}`."""
    try:
        layouts = SqliteLayouts(lambda: _conn(request)).all()
        listed = SqliteSpaces(lambda: _conn(request)).installed()
    except StoreError as exc:
        raise _unreadable(exc) from None
    names = policystore.files().names()
    out: list[dict[str, Any]] = []
    for item in listed:
        try:
            out.append({"name": item.space.name, "summary": _viewed(request, item, layouts.get(item.space.name), names)["summary"]})
        except StoreError:
            out.append({"name": item.space.name, "summary": None})
        except Exception:                                               # noqa: BLE001 -- a space whose blocks fail in any other way is blank, logged, and the others still answer
            log.warning("spaces summary: the blocks of %r could not be read", item.space.name, exc_info=True)
            out.append({"name": item.space.name, "summary": None})
    return out


@guarded.get("/spaces/{name}")
def space_one(name: str, request: Request) -> dict[str, Any]:
    """The same row `GET /spaces` gives, for a page that opens by name and must tell a space that is gone (404) from one it cannot read (503)."""
    found = _installed(name, request)
    try:
        return _chats(request, [row(found, SqliteLayouts(lambda: _conn(request)).of(name))])[0]
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.put("/spaces/{name}/layout")
def set_layout(name: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """The owner's change to how a space looks: `{"hide"?, "title"?}`, a patch over what is kept, so a page that read nothing of it cannot erase it. Answers
    the space's row as it is now."""
    found = _installed(name, request)
    layouts = SqliteLayouts(lambda: _writable(request))
    try:
        kept = laying.patch(found, layouts, body)
    except ValueError as exc:
        raise HTTPException(400, {"error": "bad_layout", "detail": str(exc)}) from None
    except StoreError as exc:
        raise _unreadable(exc) from None
    return _chats(request, [row(found, kept)])[0]


@guarded.get("/spaces/{name}/blocks")
def space_blocks(name: str, request: Request) -> dict[str, Any]:
    found = _installed(name, request)
    try:
        return _viewed(request, found, SqliteLayouts(lambda: _conn(request)).of(name), policystore.files().names())
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.post("/spaces/{name}/rules/{rule}/retry")
def retry_rule(name: str, rule: str, request: Request) -> dict[str, Any]:
    """Read a failing rule again at the next pass, whatever its wait: the owner has mended the cause (a sign-in, a new pin) and does not wait out the backoff. The last good
    data stays. Answers `{"rule", "retrying"}`: false for a rule that was not failing, which keeps its clock."""
    found = _installed(name, request)
    if not any(watch.id == rule for watch in found.space.watch):
        raise HTTPException(404, {"error": "no_such_rule", "detail": "That space has no rule by that name."})
    try:
        retrying = SqliteResults(lambda: _writable(request)).rearm(name, rule)
    except StoreError as exc:
        raise _unreadable(exc) from None
    return {"rule": rule, "retrying": retrying}


def rearm_rules_of(db: Any, plugin: str) -> None:
    """Re-arm the failing rules of every space that reads `plugin`, once an update of it has landed. A store that cannot be written is no reason to undo the update."""
    with contextlib.suppress(StoreError):
        rearm_plugin(SqliteSpaces(lambda: migrations.connect(db)), SqliteResults(lambda: migrations.connect(db)), plugin)


@guarded.get("/spaces/{name}/blocks/catalog")
def block_catalog(name: str, request: Request) -> dict[str, Any]:
    """The blocks the build can give this space and it does not have: the ones its templates carry (`core.spaces.domain.catalog`), with whether the plugin each
    reads is installed."""
    found = _installed(name, request)
    try:
        return arrange.offers(found, shipped.load(), policystore.files().names())
    except (StoreError, ValueError) as exc:
        raise HTTPException(503, {"error": "templates_unreadable", "detail": str(exc)}) from None


@guarded.put("/spaces/{name}/blocks")
def arrange_blocks(name: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """The owner arranges a space's blocks: `{"add": id}`, `{"remove": id}` or `{"order": [ids]}`. Answers the blocks as `GET` gives them."""
    found = _installed(name, request)
    try:
        changed = arrange.blocks(found, SqliteSpaces(lambda: _writable(request)), shipped.load(), body)
        if any(b.id not in {kept.id for kept in changed.blocks} for b in found.space.blocks):
            laying.prune(changed, SqliteLayouts(lambda: _writable(request)))
        return _viewed(request, Installed(changed, found.source, found.at_ms), SqliteLayouts(lambda: _conn(request)).of(name), policystore.files().names())
    except ValueError as exc:
        raise HTTPException(400, {"error": "bad_blocks", "detail": str(exc)}) from None
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.put("/spaces/{name}/plugins")
def arrange_plugins(name: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """The owner names a plugin as one the space uses, or takes one off its list: `{"add": source}` or `{"remove": source}`. Neither installs or removes the plugin.
    Answers the space's row."""
    found = _installed(name, request)
    try:
        changed = arrange.plugins(found, SqliteSpaces(lambda: _writable(request)), body)
    except ValueError as exc:
        raise HTTPException(400, {"error": "bad_plugins", "detail": str(exc)}) from None
    except StoreError as exc:
        raise _unreadable(exc) from None
    try:
        return _chats(request, [row(Installed(changed, found.source, found.at_ms), SqliteLayouts(lambda: _conn(request)).of(name))])[0]
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.delete("/spaces/{name}")
def remove_space(name: str, request: Request) -> dict[str, Any]:
    try:
        done = remove(SqliteSpaces(lambda: _writable(request)), SqliteLayouts(lambda: _conn(request)), name)
    except StoreError as exc:
        raise _unreadable(exc) from None
    if done is None:
        raise HTTPException(404, {"error": "no_such_space", "detail": "No space by that name."})
    return done
