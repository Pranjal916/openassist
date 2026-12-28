"""`/api/v1/topics`: the named groups the Chats pane's Topics view sorts conversations into (`core.topics`). The nightly job proposes them; these
routes are the owner's: the list and a rename. A rename onto another topic's name is a 409, never a merge. The use cases are
`core.topics.app.view`.
"""

from __future__ import annotations

from typing import Any

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, guarded
from core.topics.adapters.store import SqliteTopics
from core.topics.app import view
from core.topics.ports import StoreError, NameTakenError

__all__ = ["list_topics", "rename_topic"]


def _unreadable(exc: StoreError) -> HTTPException:
    return HTTPException(503, {"error": "topics_unreadable", "detail": str(exc)})


def _none() -> HTTPException:
    return HTTPException(404, {"error": "no_such_topic", "detail": "No topic by that id."})


@guarded.get("/topics")
def list_topics(request: Request) -> dict[str, Any]:
    """The live topics that hold a conversation, the largest first."""
    try:
        return {"topics": view.rows(SqliteTopics(lambda: _conn(request)))}
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.patch("/topics/{topic_id}")
def rename_topic(topic_id: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"name"}`: the owner's name for a topic, which the nightly job keeps. 409 `name_taken` when another live topic has the name; 422 for no
    printable name."""
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(name, str):
        raise HTTPException(422, {"error": "bad_topic", "detail": "name is the topic's new name"})
    try:
        renamed = view.rename(SqliteTopics(lambda: _writable(request)), topic_id, name)
    except NameTakenError as taken:
        raise HTTPException(409, {"error": "name_taken", "detail": str(taken)}) from None
    except ValueError as exc:
        raise HTTPException(422, {"error": "bad_topic", "detail": str(exc)}) from None
    except StoreError as exc:
        raise _unreadable(exc) from None
    if renamed is None:
        raise _none()
    return renamed
