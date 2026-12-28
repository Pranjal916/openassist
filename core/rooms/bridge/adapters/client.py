"""The broker's end of the bridge: one connection per room, the stream sent once as a descriptor, then lines.

The bridge is found by its hop table name, and its socket must be held by the table's uid, or nothing is sent.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
from typing import Any
from urllib.parse import urlsplit

from core.rooms.bridge.domain import protocol
from core.util import hops

__all__ = ["Bridge", "BridgeError", "Room", "URL_ENV"]

#: In the stack the name is the hop table's `bridge`, which `core.util.hops` turns into the bridge's socket.
URL_ENV = "OPENASSIST_MCP_URL"
DEFAULT_URL = "http://bridge"
#: Beyond a request's own deadline, how long the broker waits for the bridge to say it has ended the call.
REPLY_GRACE_S = 10.0
REPLY_LIMIT = 3 * protocol.MAX_BYTES


class BridgeError(RuntimeError):
    """The bridge refused or the session ended; `code` is the bridge's, or `unavailable`."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _connect(timeout_s: float) -> socket.socket:
    try:
        sock = hops.dial(urlsplit(os.environ.get(URL_ENV, DEFAULT_URL)).hostname or "bridge", timeout_s)
    except (OSError, hops.PeerRefused) as exc:
        raise BridgeError("unavailable", str(exc)) from None
    if sock is None:
        raise BridgeError("unavailable", f"{hops.HOP_DIR_ENV} is not set, so the bridge has no socket")
    return sock


class Room:
    """An open session. Not safe for two threads: a request is sent and its answer read before the next."""

    def __init__(self, sock: socket.socket, tools: list[dict[str, Any]], pin: str, instructions: str = "") -> None:
        self._sock, self._reader = sock, sock.makefile("rb")
        self.tools, self.pin, self.instructions = tools, pin, instructions

    def call(self, tool: str, arguments: dict[str, Any], *, deadline_s: float, max_bytes: int | None = None) -> dict[str, Any]:
        """The tool's result as sent; `BridgeError` ends the session unless `bad_request` or `server_error`."""
        request = {"op": "call", "tool": tool, "arguments": arguments, "deadline_s": deadline_s, "max_bytes": max_bytes}
        self._sock.settimeout(max(deadline_s, 0) + REPLY_GRACE_S)
        return dict(_exchange(self._sock, self._reader, request)["result"])

    def close(self) -> None:
        """End the session; the socket is shut first so a stop does not wait out another thread's call."""
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        self._reader.close()
        self._sock.close()


def _exchange(sock: socket.socket, reader: Any, request: dict[str, Any], fds: tuple[int, ...] = ()) -> dict[str, Any]:
    data = json.dumps({k: v for k, v in request.items() if v is not None}, separators=(",", ":")).encode() + b"\n"
    try:
        if fds:
            socket.send_fds(sock, [data], list(fds))
        else:
            sock.sendall(data)
    except OSError:
        pass                          # the bridge may have answered and hung up (it is full): its answer is read below
    try:
        line = reader.readline(REPLY_LIMIT)
    except OSError as exc:
        raise BridgeError("closed", str(exc)) from None
    if not line.endswith(b"\n"):
        raise BridgeError("closed", "the bridge ended the connection")
    reply = json.loads(line)
    if not reply.get("ok"):
        raise BridgeError(str(reply.get("error")), str(reply.get("detail", "")))
    return dict(reply)


class Bridge:
    def ping(self) -> None:
        """The bridge answers. A full one (`busy`) is answering."""
        with _connect(REPLY_GRACE_S) as sock:
            try:
                _exchange(sock, sock.makefile("rb"), {"op": "ping"})
            except BridgeError as exc:
                if exc.code != "busy":
                    raise

    def open(self, room: str, stream_fd: int, *, deadline_s: float, max_bytes: int | None = None) -> Room:
        """Run `initialize` and `tools/list` on the room's stream; the caller must close its descriptor copy afterwards."""
        request = {"op": "open", "room": room, "deadline_s": deadline_s, "max_bytes": max_bytes}
        sock = _connect(max(deadline_s, 0) + REPLY_GRACE_S)
        reader = sock.makefile("rb")
        try:
            reply = _exchange(sock, reader, request, (stream_fd,))
        except BaseException:
            reader.close()
            sock.close()
            raise
        return Room(sock, list(reply["tools"]), str(reply["pin"]), str(reply.get("instructions") or ""))
