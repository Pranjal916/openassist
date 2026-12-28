"""`openassist runner`: the listener, one unix socket, one command per connection.

A socket, not a fork: what runs here could be anything a mail or a page talked the agent into, so it must
not cost the agent's bearers, its `/data` or any route. Commands reach `/run/openassist/runner.sock`, shared
with the agent only, and run as a uid with no credential on a network with only `lo`.

One connection, one command, one reply. A bare health check (connect, send nothing) is harmless: EOF is
read first. A `"stream": true` request gets progress lines first, at most one each half second.
"""

from __future__ import annotations

import base64
import json
import math
import os
import socket
import threading
import time
from pathlib import Path

from core.sandbox.runner import ticket as ticket_mod
from core.sandbox.runner import unpack as unpack_mod
from core.util import hops, shape
from core.sandbox.runner.protocol import (DEFAULT_WORKSPACE, WORKSPACE_ENV, Snapshots, become_reaper, cancel, capped, escaping, named_env,
                                  reap_wait_s, run_shell, sweep)

__all__ = ["serve", "handle_request", "handle_put", "handle_unpack"]

#: Pending connections the kernel queues: generous, since a turn's subagents may all call at once.
BACKLOG = 64

#: A request with no timeout gets this floor; `core.agent.toolbox` always sends its own.
DEFAULT_TIMEOUT_S = 60.0

#: How many commands may run at once; a burst waits for a slot rather than racing the container's
#: `pids_limit` (256). Held around `handle_request` only, so a health check never holds a slot.
MAX_CONCURRENT_COMMANDS = 16
_SLOTS = threading.Semaphore(MAX_CONCURRENT_COMMANDS)

#: Seconds between `protocol.sweep` runs besides each command's end: a double-forked process is owned by
#: nothing once handed to the runner.
SWEEP_EVERY_S = 5.0


def _workspace_root() -> Path:
    return Path(os.environ.get(WORKSPACE_ENV) or DEFAULT_WORKSPACE)


def _resolve_cwd(requested: str) -> Path | None:
    """The requested cwd, only if its RESOLVED path is the workspace root or under it (`..` included)."""
    root = _workspace_root().resolve()
    candidate = Path(requested) if requested else root
    resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        return None
    return resolved


#: The one directory a `put` writes into, under the workspace: where `fetch_source` keeps what it downloaded (`core.agent.fetchsource`).
PUT_DIR = "sources"

#: The most one `put` carries: a piece of a download, which `fetch_source` writes as it streams in (`core.agent.fetchsource`).
PUT_BYTES_MAX = 32 << 20

#: The largest file the pieces may make: the policy's own bound on a download (`config/policy.json`, `edge.source_bytes_max`).
FILE_BYTES_MAX = 256 << 20


def handle_put(payload: dict) -> dict:
    """Write one piece of a downloaded file into a workspace `sources/` folder, or drop it. Runs nothing, so
    no ticket: the peer is the agent (`hops.check_peer`) and the bytes are a download the gateway recorded.
    The path must resolve under the workspace with a parent named `sources`; no executable bit. `offset` 0
    starts the file, any other appends only at its end. `{"written": n}` or `{"error": why}`."""
    raw = str(payload.get("path") or "")
    target = _resolve_cwd(raw)
    name = Path(raw).name
    if target is None or target.parent.name != PUT_DIR or target.name != name or not name or name.startswith("."):
        return {"error": f"{raw!r} is not a file in a {PUT_DIR}/ directory of the workspace"}
    if target.is_symlink() or target.parent.is_symlink():
        return {"error": f"{raw!r} is a link, which a put does not follow"}
    if payload.get("drop") is True:
        target.unlink(missing_ok=True)
        return {"written": 0}
    offset = payload.get("offset", 0)
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        return {"error": "the offset is not a whole number of bytes"}
    try:
        data = base64.b64decode(str(payload.get("data") or ""), validate=True)
    except ValueError:
        return {"error": "the file's bytes are not base64"}
    if len(data) > PUT_BYTES_MAX:
        return {"error": f"one piece is over {PUT_BYTES_MAX} bytes"}
    if offset + len(data) > FILE_BYTES_MAX:
        return {"error": f"the file would be over {FILE_BYTES_MAX} bytes"}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.parent.is_symlink():
            return {"error": f"{raw!r} is a link, which a put does not follow"}
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | (os.O_TRUNC if offset == 0 else os.O_APPEND)
        fd = os.open(target, flags, 0o640)
        with os.fdopen(fd, "wb") as out:
            if offset and os.fstat(out.fileno()).st_size != offset:
                return {"error": f"the file is not {offset} bytes long, so this piece does not follow it"}
            out.write(data)
    except OSError as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"written": len(data)}


def handle_unpack(payload: dict) -> dict:
    """Unpack a `fetch_source` repo tarball from `sources/` beside it (`core.sandbox.runner.unpack`: a fresh
    folder, no link out, no device, no setuid). No ticket, as for a put. `{"folder", "files", "dropped",
    "dropped_names"}` or `{"error": why}`."""
    raw = str(payload.get("path") or "")
    got = unpack_mod.unpack(Path(raw), _workspace_root(), name=str(payload.get("name") or ""), keep=payload.get("keep") is True)
    if got.error:
        return {"error": got.error}
    return {"folder": got.folder, "files": got.files, "dropped": got.dropped, "dropped_names": list(got.dropped_names)}


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode("ascii")


def handle_request(payload: dict, send=None) -> dict:
    """One decoded request to one reply dict, with no socket, so a test can drive it. `send(line)` gets each
    progress line when the request asked `"stream": true`; the reply is the same either way."""
    command = str(payload.get("command") or "")
    if not command.strip():
        return {"exit": None, "output": _b64("bash needs a command."), "status": "exception"}
    trace_id = str(payload.get("trace_id") or "")
    try:
        timeout_s = float(payload.get("timeout_s") or DEFAULT_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout_s = DEFAULT_TIMEOUT_S
    if not math.isfinite(timeout_s):
        # `json` reads NaN/Infinity, and `communicate()` raises a non-`OSError` on them, killing the thread.
        return {"exit": None, "output": _b64(f"timeout_s={timeout_s!r} is not a finite number"),
                "status": "exception"}
    cwd = _resolve_cwd(str(payload.get("cwd") or ""))
    if cwd is None:
        return {"exit": None,
                "output": _b64(f"{payload.get('cwd')!r} is not under {_workspace_root().resolve()}"),
                "status": "exception"}

    # No signed ticket, nothing runs: a missing, mismatched, replayed or expired ticket is refused before the
    # cwd exists, with the closed reason the agent reports to the ledger.
    verified = ticket_mod.verify(str(payload.get("ticket") or ""), command=command,
                                 cwd=str(cwd), trace_id=trace_id)
    if not verified.ok:
        return {"exit": None, "output": _b64(f"refused: {verified.reason}"),
                "status": "refused", "reason": verified.reason}

    # Where the sentinel placed it, on this disk: it followed links on its own disk. One landing outside runs
    # nothing.
    escaped = escaping(verified.contained, cwd)
    if escaped is not None:
        place, real = escaped
        reason = (f"refused: {place} resolves to {real}, outside the workspace ({_workspace_root().resolve()}); "
                  "it was let through as a change inside the workspace, so nothing ran. Name the real place to be asked instead")
        return {"exit": None, "output": _b64(reason), "status": "exception", "nonce": verified.nonce, "reason": reason}

    if not cwd.exists():
        cwd.mkdir(mode=0o700, parents=True)        # a run's own folder: the agent's gid has no reason to read it; a sibling run (same uid) still can
    try:
        env = named_env(trace_id)
    except OSError as exc:
        reason = f"no home of its own for this run: {type(exc).__name__}: {exc}"
        return {"exit": None, "output": _b64(reason), "status": "exception", "nonce": verified.nonce, "reason": reason}
    try:
        # Locked unless the sentinel signed that a human tapped this exact command; the flag is the ticket's
        # signed claim, never a field of this request.
        status, exit_code, raw = run_shell(command, cwd=cwd, env=env, timeout_s=timeout_s, locked=not verified.approved,
                                           trace_id=trace_id, on_output=_progress(send) if send and payload.get("stream") is True else None)
    except OSError as exc:
        # `reason` carries the same text as `output`: the gateway's audit reads it to tell "never started"
        # from "ran".
        reason = f"{type(exc).__name__}: {exc}"
        return {"exit": None, "output": _b64(reason), "status": "exception",
                "nonce": verified.nonce, "reason": reason}
    return {"exit": exit_code, "output": _b64(capped(raw)), "status": status,
            "nonce": verified.nonce}


def _progress(send) -> Snapshots:
    return Snapshots(lambda tail, total, lines: send({"progress": base64.b64encode(tail).decode("ascii"), "bytes": total, "lines": lines}))


def _sender(conn: socket.socket):
    """One JSON line down `conn` per call; once the caller is gone, nothing more is tried, and the command runs on to its own end."""
    gone = False

    def send(line: dict) -> None:
        nonlocal gone
        if gone:
            return
        try:
            conn.sendall((json.dumps(line) + "\n").encode())
        except OSError:
            gone = True
    return send


def _read_request(conn: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        chunk = conn.recv(65536)
        if not chunk:
            break
        chunks.append(chunk)
        if b"\n" in chunk:
            break
    return b"".join(chunks).split(b"\n", 1)[0]


def _handle_connection(conn: socket.socket) -> None:
    with conn:
        raw = _read_request(conn)
        if not raw:
            # A bare health check: connect, read nothing, close. Nothing to answer or log.
            return
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            payload = None
        if isinstance(payload, dict) and payload.get("boot") is True:
            # The boot id request: not a command, so no ticket, no slot; a public value. `client.boot_id` asks
            # it.
            reply = {"boot_id": ticket_mod.BOOT_ID}
        elif isinstance(payload, dict) and payload.get("put") is True:
            reply = handle_put(payload)
        elif isinstance(payload, dict) and payload.get("unpack") is True:
            with _SLOTS:                                                  # it is a long write, so it takes a command's slot
                reply = handle_unpack(payload)
        elif isinstance(payload, dict) and payload.get("cancel") is True:
            # A Stop, on its own connection: kills that run's command groups only and runs nothing, so no
            # ticket or slot; the peer is the agent (`hops.check_peer`).
            reply = {"cancelled": cancel(str(payload.get("trace_id") or ""))}
        elif isinstance(payload, dict):
            with _SLOTS:
                reply = handle_request(payload, _sender(conn))
        else:
            reply = {"exit": None, "output": _b64("not one JSON line"), "status": "exception"}
        try:
            conn.sendall((json.dumps(reply) + "\n").encode())
        except OSError:
            pass  # the caller is gone; there is nobody left to tell


def _sweep_forever() -> None:
    while True:
        time.sleep(SWEEP_EVERY_S)
        try:
            sweep()
        except Exception as exc:                                           # noqa: BLE001
            print(f"  runner sweep failed: {type(exc).__name__}: {exc}", flush=True)


def serve(socket_path: str, allowed: dict | None = None) -> None:
    """Listen forever: one thread per connection, one command per connection.

    `allowed` is the hop table's callers (name -> uid): another uid is closed before a byte is read; None is
    the host lane. The socket file is bound under a temporary name and renamed over the path
    (`hops.bind_over`, mode 0660), so a stale file never blocks the bind and the path is never free to take.
    """
    reap_wait_s()  # an unusable OPENASSIST_RUNNER_REAP_SECONDS refuses here, naming itself
    if become_reaper():
        # NOTHING A COMMAND STARTED OUTLIVES IT: every orphan is this process's child, and is killed and reaped.
        threading.Thread(target=_sweep_forever, daemon=True).start()
    else:
        print("  runner does not sweep (not PID 1 on Linux): a process a command detaches outlives it", flush=True)
    path = Path(socket_path)
    shape.ensure_folder(path.parent)
    if allowed is not None:
        # In the stack this is the runner's own volume; a directory another uid can write is refused.
        identity = hops.own_the_directory(str(path.parent), "runner")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        hops.bind_over(server, str(path))
        if allowed is not None:
            hops.same_directory(str(path.parent), identity)
        server.listen(BACKLOG)
        print(f"  runner the agent's shell: listening on {socket_path}", flush=True)
        while True:
            conn, _addr = server.accept()
            if allowed is not None:
                try:
                    hops.check_peer(conn, allowed)
                except Exception as exc:                                   # noqa: BLE001
                    # ANY failure to name the peer refuses it: this gate never fails open.
                    print(f"  runner refused a peer: {exc}", flush=True)
                    conn.close()
                    continue
            threading.Thread(target=_handle_connection, args=(conn,), daemon=True).start()
    finally:
        server.close()
