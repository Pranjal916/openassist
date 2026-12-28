"""`/api/v1/spaces/{name}/files`: what the file index holds of the folders a space reads (`core.fileindex`), the search over it, and the owner's list of what is never indexed.

The owner's routes, behind the bearer like the rest. A space that reads no folders (no `files` in its manifest) has no index: a 404 that says so. The index is derived: the
overview reads it as it is and counts a folder the plugin was given that has no listing yet as waiting. The search is a question turned into its words and matched against the index;
no model reads a file for it. `PUT .../exclusions` replaces the owner's own patterns (the shipped ones can be added to and not taken away) and has every folder listed again.
"""

from __future__ import annotations

from typing import Any

from fastapi import Body, HTTPException, Query, Request

from core.api.v1._base import _conn, guarded
from core.fileindex.adapters.files import PluginFiles
from core.fileindex.adapters.store import SqliteIndex
from core.fileindex.app import overview as overviewing
from core.fileindex.app import search as searching
from core.fileindex.domain.exclude import MAX_OWN, refusal
from core.fileindex.ports import StoreError
from core.jobs.fileindex import PluginFolders, index_path
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.ports import StoreError as SpacesError
from core.tools.watchread import WatchReads

__all__ = ["file_exclusions", "file_search", "space_files"]


def _plugin(name: str, request: Request) -> str:
    try:
        found = next((item for item in SqliteSpaces(lambda: _conn(request)).installed() if item.space.name == name), None)
    except SpacesError as exc:
        raise HTTPException(503, {"error": "spaces_unreadable", "detail": str(exc)}) from None
    if found is None:
        raise HTTPException(404, {"error": "no_such_space", "detail": "No space by that name."})
    if not found.space.files:
        raise HTTPException(404, {"error": "no_files", "detail": "This space reads no folders, so it has no file index."})
    return found.space.files


def _unreadable(exc: StoreError) -> HTTPException:
    return HTTPException(503, {"error": "file_index_unreadable", "detail": str(exc)})


def _world(request: Request, plugin: str) -> tuple[SqliteIndex, PluginFolders, PluginFiles]:
    return SqliteIndex(index_path()), PluginFolders(), PluginFiles(plugin, WatchReads())


@guarded.get("/spaces/{name}/files")
def space_files(name: str, request: Request) -> dict[str, Any]:
    plugin = _plugin(name, request)
    index, folders, files = _world(request, plugin)
    try:
        return overviewing.view(plugin, folders, files, index)
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.get("/spaces/{name}/files/search")
def file_search(name: str, request: Request, q: str = Query("", max_length=searching.MAX_QUERY)) -> dict[str, Any]:
    plugin = _plugin(name, request)
    index, folders, files = _world(request, plugin)
    try:
        seen = overviewing.view(plugin, folders, files, index)
        return searching.find(plugin, q, index, seen["done"], seen["files"])
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.put("/spaces/{name}/files/exclusions")
def file_exclusions(name: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"patterns": [...]}`: the owner's own patterns, replacing the last. A pattern that is not one is a 400 naming why."""
    plugin = _plugin(name, request)
    raw = body.get("patterns") if isinstance(body, dict) and set(body) == {"patterns"} else None
    if not isinstance(raw, list) or len(raw) > MAX_OWN or not all(isinstance(p, str) for p in raw):
        raise HTTPException(400, {"error": "bad_patterns", "detail": f"a list of at most {MAX_OWN} patterns"})
    if bad := next((refusal(p) for p in raw if refusal(p)), ""):
        raise HTTPException(400, {"error": "bad_pattern", "detail": bad})
    index, folders, files = _world(request, plugin)
    try:
        index.set_own_patterns(raw)
        return overviewing.view(plugin, folders, files, index)
    except StoreError as exc:
        raise _unreadable(exc) from None
