"""`openassist bridge`: the parent. It listens on the bridge's hop socket, admits the uids the table lists for it, and forks one
child per connection. It reads nothing from a connection, parses nothing and holds no room's stream: a connection, or a room's
flood, can cost the child that holds it and no one else. It runs no thread and no event loop, which is what makes a fork safe.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import sys

from core.rooms.bridge.adapters import child
from core.rooms.bridge.domain.protocol import CHILD_MEMORY_BYTES, MAX_ROOMS, failure
from core.util import hops

__all__ = ["serve"]

#: How often the parent looks for children that have exited when no one is connecting.
REAP_EVERY_S = 1.0


def _reap(children: set[int]) -> None:
    for pid in list(children):
        try:
            done, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            done = pid
        if done:
            children.discard(pid)


def _fork(conn: socket.socket, listener: socket.socket, memory_bytes: int) -> int:
    pid = os.fork()
    if pid == 0:
        code = 70
        try:
            listener.close()
            code = child.run(conn, memory_bytes)
        except BaseException as exc:                                               # noqa: BLE001
            print(f"  bridge  a room's process failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        finally:
            os._exit(code)
    return pid


def _admit(conn: socket.socket, listener: socket.socket, allowed: dict[str, int], children: set[int], max_rooms: int,
           memory_bytes: int) -> None:
    try:
        hops.check_peer(conn, allowed)
    except Exception as exc:                                                       # noqa: BLE001
        # ANY failure to name the peer refuses it, before a byte is read.
        print(f"  bridge  refused a peer: {exc}", file=sys.stderr, flush=True)
        conn.close()
        return
    _reap(children)                       # a child that has exited since the loop last looked is not a room
    if len(children) < max_rooms:
        children.add(_fork(conn, listener, memory_bytes))
    else:
        with contextlib.suppress(OSError):
            conn.settimeout(1.0)
            conn.sendall(failure("busy", f"{max_rooms} rooms are open"))
    conn.close()


def serve(max_rooms: int = MAX_ROOMS, memory_bytes: int = CHILD_MEMORY_BYTES) -> None:
    directory = hops.hop_dir()
    if directory is None:
        raise hops.HopError(f"{hops.HOP_DIR_ENV} is not set: the bridge answers its hop socket alone and has no other way to be asked")
    table = hops.load()
    allowed = hops.allowed_callers("bridge", table)
    listener = hops.listen("bridge", directory, table=table)
    listener.settimeout(REAP_EVERY_S)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"  bridge  serving {', '.join(sorted(allowed))}, up to {max_rooms} rooms", flush=True)
    children: set[int] = set()
    while True:
        _reap(children)
        try:
            conn, _address = listener.accept()
        except TimeoutError:
            continue
        conn.setblocking(True)
        _admit(conn, listener, allowed, children, max_rooms, memory_bytes)
