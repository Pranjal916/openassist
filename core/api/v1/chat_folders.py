"""The Chats pane's folders: `GET /api/v1/chat-folders`, `POST` to make one, `PATCH` and `DELETE /api/v1/chat-folders/{id}`.

A folder is a place to put conversations and nothing more (`core/views/surfaces/folders.py`); filing one is `PATCH /sessions/{id}` with `folder_id`. The path
is `chat-folders` because `/folders` is the install card's picker of host directories. Making a folder is idempotent on its name, so asking for one the
owner already has hands it back; removing one leaves its conversations, unfiled.
"""

from __future__ import annotations

import contextlib

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, guarded, router
from core.views.surfaces import folders as folders_mod

__all__ = ["list_chat_folders", "make_chat_folder", "rename_chat_folder", "remove_chat_folder"]


def _name(body: dict) -> str:
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(422, "a folder needs a name")
    return name


def _refused(exc: ValueError) -> HTTPException:
    """A name the store will not keep, in its own words: 409 for the name another folder has, 422 for none or a long one."""
    if isinstance(exc, folders_mod.NameTaken):
        return HTTPException(409, {"error": "name_taken", "detail": str(exc)})
    return HTTPException(422, str(exc))


@router.get("/chat-folders")
def list_chat_folders(request: Request) -> list[dict]:
    with contextlib.closing(_conn(request)) as c:
        return folders_mod.folders(c)


@guarded.post("/chat-folders", status_code=201)
def make_chat_folder(request: Request, body: dict = Body(default={})) -> dict:
    name = _name(body)
    try:
        with contextlib.closing(_writable(request)) as c:
            return folders_mod.create_folder(c, name)
    except ValueError as exc:
        raise _refused(exc) from None


@guarded.patch("/chat-folders/{folder_id}")
def rename_chat_folder(request: Request, folder_id: int, body: dict = Body(default={})) -> dict:
    name = _name(body)
    try:
        with contextlib.closing(_writable(request)) as c:
            renamed = folders_mod.rename_folder(c, folder_id, name)
    except ValueError as exc:
        raise _refused(exc) from None
    if renamed is None:
        raise HTTPException(404, "no such folder")
    return renamed


@guarded.delete("/chat-folders/{folder_id}")
def remove_chat_folder(request: Request, folder_id: int) -> dict:
    with contextlib.closing(_writable(request)) as c:
        return {"deleted": folders_mod.delete_folder(c, folder_id)}
