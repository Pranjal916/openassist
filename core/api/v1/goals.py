"""`/api/v1/goals` and `/today/strip`: the strip on Today (`core.jobs.goals`). A goal is the owner's title and the conversations that work
toward it; an idea is a link the nightly job filed, which holds no tool, argument or grant and which a tap only follows. These routes are the
owner's: they make, link and finish, and the strip reads. The use cases are `core.jobs.goals.strip`.
"""

from __future__ import annotations

from typing import Any

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, guarded
from core.jobs.goals.store import SqliteGoals
from core.jobs.goals.store import SqliteIdeas
from core.jobs.goals import strip as strip_app
from core.jobs.goals.store import StoreError

__all__ = ["finish_goal", "link_goal", "make_goal", "today_strip"]


def _unreadable(exc: StoreError) -> HTTPException:
    return HTTPException(503, {"error": "goals_unreadable", "detail": str(exc)})


def _no_goal() -> HTTPException:
    return HTTPException(404, {"error": "no_such_goal", "detail": "No open goal by that id."})


def _no_session() -> HTTPException:
    return HTTPException(404, {"error": "no_such_session", "detail": "No conversation by that id."})


@guarded.get("/today/strip")
def today_strip(request: Request) -> dict[str, Any]:
    """The cards Today's strip draws: the open goals, then the open ideas."""
    try:
        return {"items": strip_app.strip(SqliteGoals(lambda: _conn(request)), SqliteIdeas(lambda: _conn(request)))}
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.post("/goals", status_code=201)
def make_goal(request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"title", "session_id"?}`: a new open goal, with the conversation that works toward it."""
    title = body.get("title") if isinstance(body, dict) else None
    session = body.get("session_id") if isinstance(body, dict) else None
    if not isinstance(title, str) or not title.strip() or not (session is None or isinstance(session, str)):
        raise HTTPException(422, {"error": "bad_goal", "detail": "title is the goal; session_id, if given, is a conversation's id"})
    try:
        return strip_app.goal_row(SqliteGoals(lambda: _writable(request)).create(title, session))
    except LookupError:
        raise _no_session() from None
    except ValueError as exc:
        raise HTTPException(422, {"error": "bad_goal", "detail": str(exc)}) from None
    except StoreError as exc:
        raise _unreadable(exc) from None


@guarded.post("/goals/{goal_id}/finish")
def finish_goal(goal_id: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"how": "done" | "dropped"}`: take an open goal off the strip, as met or as given up."""
    how = body.get("how") if isinstance(body, dict) else None
    if how not in ("done", "dropped"):
        raise HTTPException(422, {"error": "bad_goal", "detail": "how is done or dropped"})
    try:
        if not SqliteGoals(lambda: _writable(request)).finish(goal_id, how):
            raise _no_goal()
    except StoreError as exc:
        raise _unreadable(exc) from None
    return {"id": goal_id, "how": how}


@guarded.post("/goals/{goal_id}/sessions")
def link_goal(goal_id: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"session_id"}`: a conversation that works toward this open goal."""
    session = body.get("session_id") if isinstance(body, dict) else None
    if not isinstance(session, str):
        raise HTTPException(422, {"error": "bad_goal", "detail": "session_id is a conversation's id"})
    try:
        linked = SqliteGoals(lambda: _writable(request)).link(goal_id, session)
    except LookupError:
        raise _no_session() from None
    except StoreError as exc:
        raise _unreadable(exc) from None
    if linked is None:
        raise _no_goal()
    return strip_app.goal_row(linked)
