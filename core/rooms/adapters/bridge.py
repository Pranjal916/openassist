"""The bridge behind the `Bridge` port: `core.rooms.bridge`'s client, which hands the process that speaks MCP a room's stream as a descriptor
over the bridge's hop socket (`hop rooms bridge`) and keeps that connection as the session. What the client raises is the bridge's
code; this says it in the port's own exception, and gives the number of rooms the bridge serves at once."""

from __future__ import annotations

from typing import Any

from core.rooms.bridge.adapters.client import Bridge as Client
from core.rooms.bridge.adapters.client import BridgeError, Room
from core.rooms.bridge.domain.protocol import MAX_ROOMS
from core.rooms.ports import BridgeFailed

__all__ = ["HopBridge"]

#: What the client raises for a reply that is not the bridge's shape (not JSON, no `tools`, a socket that went): the session is over.
UNREADABLE = (ValueError, KeyError, TypeError, OSError, RecursionError)


class _Session:
    def __init__(self, room: Room) -> None:
        self._room, self.tools, self.pin, self.instructions = room, room.tools, room.pin, room.instructions

    def call(self, tool: str, arguments: dict[str, Any], *, deadline_s: float, max_bytes: int | None = None) -> dict[str, Any]:
        try:
            return self._room.call(tool, arguments, deadline_s=deadline_s, max_bytes=max_bytes)
        except BridgeError as exc:
            raise BridgeFailed(exc.code, exc.detail) from None
        except UNREADABLE as exc:
            raise BridgeFailed("closed", f"the bridge's answer was not readable ({type(exc).__name__})") from None

    def close(self) -> None:
        self._room.close()


class HopBridge:
    #: The compose service runs the bridge at its default, which is what `MAX_ROOMS` is.
    capacity = MAX_ROOMS

    def __init__(self, client: Client | None = None) -> None:
        self._client = client or Client()

    def open(self, room: str, stream_fd: int, *, deadline_s: float, max_bytes: int | None = None) -> _Session:
        try:
            return _Session(self._client.open(room, stream_fd, deadline_s=deadline_s, max_bytes=max_bytes))
        except BridgeError as exc:
            raise BridgeFailed(exc.code, exc.detail) from None
        except UNREADABLE as exc:
            raise BridgeFailed("unavailable", f"the bridge's answer was not readable ({type(exc).__name__})") from None
