"""`GET /rooms`: which plugins have a room running now, read from the rooms broker's own list.

The Plugins pages say Running or Idle from it, a plugin's page says how long its room has run, and How it works lists them. The answer holds the plugin, the
room's id, how many seconds it has run for, whether a call is running in it, the runtime it was started under and the memory its container holds now (`memory_bytes`, the
engine's own count, null when it cannot say): no mount, host, secret or ticket, which
the broker's own list carries and this route does not repeat. A plugin with no room here is Idle: its room starts on its first use. A stack with no broker named
(`OPENASSIST_ROOMS_URL` unset) has no room running, since rooms are the broker's and nothing else starts or serves one, so its answer is the empty list. A broker that is named and
refuses the connection (it crashed or was stopped), answers wrongly, times out or cannot be reached any other way is a 503 that says so, and never an empty list, since "no room
runs" and "nobody could say" are different answers: the rail reads the 503 as "rooms not read". `chat` is the chat a room is kept for ("" for a turn's own
room); `DELETE /rooms/{room}` closes a kept one, the chat's "Close" (`BrowserDock.tsx`), and refuses any other. `?stats=0` is the lean list that chip polls:
the broker takes no memory sample for it, and every `memory_bytes` is null.
"""

from __future__ import annotations

import os
import threading
import time
import urllib.error
from typing import Any

from fastapi import HTTPException, Query

from core.api.v1._base import guarded
from core.sandbox.rooms import URL_ENV, RoomsBroker, RoomsError

__all__ = ["close_kept", "live_rooms", "stop_chat"]


def stop_chat(chat: str) -> None:
    """Stop the rooms kept for a deleted chat, off the request so a slow broker never holds the delete; none with no broker named."""
    if os.environ.get(URL_ENV):
        threading.Thread(target=RoomsBroker().stop_chat, args=(chat,), daemon=True, name="rooms-chat-stop").start()


def _row(raw: Any, now: float) -> dict[str, Any] | None:
    """One room of the broker's list as the page reads it, or `None` for a room that is no plugin's (the broker's own one-shots are not listed)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("plugin"), str) or not raw["plugin"]:
        return None
    started = raw.get("started")
    if not isinstance(raw.get("room"), str) or not isinstance(started, (int, float)):
        raise ValueError("a room of the broker's list has no id or no start")
    held = raw.get("memory_bytes")
    return {"plugin": raw["plugin"], "room": raw["room"], "up_s": max(0, int(now - started)), "busy": raw.get("busy") is True,
            "runtime": raw["runtime"] if isinstance(raw.get("runtime"), str) else "",
            "memory_bytes": held if isinstance(held, int) and not isinstance(held, bool) and held >= 0 else None,
            "chat": raw["chat"] if isinstance(raw.get("chat"), str) else ""}


@guarded.get("/rooms")
def live_rooms(stats: int = Query(1, ge=0, le=1)) -> list[dict[str, Any]]:
    if not os.environ.get(URL_ENV):
        return []
    return _asked(lambda: _rows(RoomsBroker(), stats=bool(stats)))


@guarded.delete("/rooms/{room}")
def close_kept(room: str) -> dict[str, str]:
    def close() -> dict[str, str]:
        broker = RoomsBroker()
        found = next((row for row in _rows(broker, stats=False) if row["room"] == room), None)
        if found is None:
            raise HTTPException(404, {"error": "no_such_room", "detail": "No room of that id runs."})
        if not found["chat"]:
            raise HTTPException(409, {"error": "not_kept", "detail": "That room is a turn's own; it ends with the turn."})
        broker.stop(room)
        return {"closed": room}
    if not os.environ.get(URL_ENV):
        raise HTTPException(404, {"error": "no_such_room", "detail": "No room runs on this stack."})
    return _asked(close)


def _rows(broker: RoomsBroker, *, stats: bool = True) -> list[dict[str, Any]]:
    now = time.time()
    return [row for raw in broker.live(stats=stats) if (row := _row(raw, now)) is not None]


def _asked(ask):
    """`ask`'s answer, a broker that could not answer said as a 503."""
    try:
        return ask()
    except RoomsError as exc:
        raise HTTPException(503, {"error": "rooms_unreachable", "detail": f"The rooms broker could not be asked which rooms run: {exc}"}) from None
    except OSError as exc:
        refused = isinstance(exc, ConnectionRefusedError) or (isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, ConnectionRefusedError))
        raise HTTPException(503, {"error": "rooms_unreachable", "detail": (
            "The rooms broker refused the connection, so which rooms run is not known." if refused
            else "The rooms broker could not be reached, so which rooms run is not known.")}) from None
    except (ValueError, KeyError, TypeError):
        raise HTTPException(503, {"error": "rooms_unreadable", "detail": "The rooms broker's list of rooms was not the shape of one."}) from None
