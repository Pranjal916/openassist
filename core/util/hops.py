"""The hop table, and the two ends of a unix-socket hop that checks its peer's uid.

A hop between two services on one host is a unix socket. The callee reads the peer's uid
(SO_PEERCRED) and refuses any uid the table does not name as its caller, before reading a byte;
the caller checks the callee's uid the same way. `deploy/uids.table` is the one source (`hop`,
`service` and `host` rows), mounted into each service at `OPENASSIST_UID_TABLE`;
`tests/deploy/test_hops.py` holds compose against it.

`OPENASSIST_HOP_DIR` turns hops on: a call to a `unix` callee goes down `<dir>/<callee>/<callee>.sock`
and never falls back to TCP. Each callee's directory is owned by it alone (`deploy/volume-init.py`),
so no other uid can squat a name there.
"""

from __future__ import annotations

import errno
import http.client
import os
import secrets
import socket
import struct
import sys
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from core.util import shape

__all__ = ["HOP_DIR_ENV", "TABLE_ENV", "Hop", "HopError", "Table", "parse", "load", "peer",
           "allowed_callers", "route", "install", "install_from_env", "listen", "callee_endpoint",
           "gated", "run", "server_for", "own_the_directory", "same_directory", "require_hop_dir", "HOPS_OFF_ENV", "attach", "httpx_mounts", "httpx2_mounts", "verify_callee", "check_peer", "PeerRefused", "dial"]

HOP_DIR_ENV = "OPENASSIST_HOP_DIR"
TABLE_ENV = "OPENASSIST_UID_TABLE"
DEFAULT_TABLE = "/etc/openassist/uids.table"
ROLE_ENV = "OPENASSIST_ROLE"
HOPS_OFF_ENV = "OPENASSIST_HOPS_OFF"


class HopError(ValueError):
    """The table or the environment cannot be trusted; the message names the key at fault."""


class PeerRefused(PermissionError):
    """The uid on the other end of a socket is not one the table lets call here."""


@dataclass(frozen=True)
class Hop:
    caller: str
    callee: str
    transport: str
    reason: str = ""


@dataclass(frozen=True)
class Table:
    group: int
    services: dict
    hops: tuple
    #: The `host` rows' names (parties outside compose); their uids are in `services` too.
    hosts: frozenset = frozenset()

    def callers_of(self, callee: str) -> dict:
        """Caller name -> uid, for the `unix` rows that name `callee`."""
        return {h.caller: self.services[h.caller] for h in self.hops
                if h.callee == callee and h.transport == "unix" and h.caller in self.services}

    def is_unix_callee(self, name: str) -> bool:
        return any(h.callee == name and h.transport == "unix" for h in self.hops)


def parse(text: str, *, source: str = "the uid table") -> Table:
    group, services, hops, hosts = None, {}, [], set()
    for number, raw in enumerate(text.splitlines(), 1):
        words = raw.split("#")[0].split()
        if not words:
            continue
        try:
            if words[0] == "group":
                group = int(words[1])
            elif words[0] == "service":
                services[words[1]] = int(words[2])
            elif words[0] == "host":
                if words[1] in services:
                    raise HopError(f"{source}:{number}: {words[1]!r} is already a party in the table")
                services[words[1]] = int(words[2])
                hosts.add(words[1])
            elif words[0] == "hop":
                caller, callee, transport = words[1:4]
                if transport not in ("unix", "tcp"):
                    raise HopError(f"{source}:{number}: hop transport {transport!r} is not unix or tcp")
                hops.append(Hop(caller, callee, transport, " ".join(words[4:])))
        except (IndexError, ValueError) as exc:
            if isinstance(exc, HopError):
                raise
            raise HopError(f"{source}:{number}: unreadable row {raw!r}") from exc
    if group is None:
        raise HopError(f"{source}: no `group` row")
    for h in hops:
        if h.transport == "unix" and (h.callee not in services or h.caller not in services):
            raise HopError(f"{source}: unix hop {h.caller} -> {h.callee} names a party with no "
                           f"`service` row, so it has no uid to check")
    return Table(group, services, tuple(hops), frozenset(hosts))


_CACHE: dict = {}


def load(path: str | None = None) -> Table:
    """The table at `path`, or at `OPENASSIST_UID_TABLE`, or at the default compose mounts it."""
    where = path or os.environ.get(TABLE_ENV) or DEFAULT_TABLE
    if where not in _CACHE:
        try:
            text = Path(where).read_text(encoding="utf-8")
        except OSError as exc:
            raise HopError(f"{TABLE_ENV}={where!r} cannot be read ({exc.strerror}); every hop "
                           f"checks its peer against that file") from exc
        _CACHE[where] = parse(text, source=where)
    return _CACHE[where]


def hop_dir() -> str | None:
    return (os.environ.get(HOP_DIR_ENV) or "").strip() or None


def require_hop_dir(table: Table | None = None) -> None:
    """Refuse to start as a service uid that has socket hops but no hop directory, which would come
    up on TCP with no uid check. `OPENASSIST_HOPS_OFF=1` is the explicit opt-out; the runner serves
    its own socket (`OPENASSIST_RUNNER_SOCKET`)."""
    if hop_dir() is not None or os.environ.get(HOPS_OFF_ENV) == "1":
        return
    from core import runtime
    if not runtime.in_container():
        return
    try:
        table = table or load()
    except HopError:
        # A service container (compose sets OPENASSIST_ROLE) with an unreadable table must not fall
        # back to ungated TCP; no role and no table is a plain process, never gated.
        if os.environ.get(ROLE_ENV):
            raise
        return
    for name, uid in table.services.items():
        if uid == os.getuid() and name != "runner" and any(
                h.transport == "unix" and name in (h.caller, h.callee) and h.callee != "runner"
                for h in table.hops):
            raise HopError(f"this process is {name} (uid {uid}) and {HOP_DIR_ENV} is not set, so "
                           f"its hops would run on TCP with no uid check; set {HOP_DIR_ENV} "
                           f"or {HOPS_OFF_ENV}=1 to say that is intended")


def socket_path(directory: str, callee: str) -> str:
    return os.path.join(directory, callee, f"{callee}.sock")


def own_the_directory(directory: str, callee: str) -> tuple[int, int]:
    """The callee's directory must exist, belong to this uid, and be writable by no one else; else
    refuse, naming it (another uid could plant the socket name). Made 0750 only when absent (the host
    lane). Returns its (device, inode) from a no-follow descriptor, which `same_directory` compares
    after the bind, so a swapped-in directory is caught."""
    try:
        os.mkdir(directory, 0o750)
    except FileExistsError:
        pass
    except OSError as exc:
        raise HopError(f"the {callee} socket directory {directory} cannot be made "
                       f"({exc.strerror}); deploy/volume-init.py makes it") from exc
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise HopError(f"{directory} is not a directory we can open without following a link "
                       f"({exc.strerror}); another uid could squat the {callee} socket name there"
                       ) from exc
    try:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    if st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise HopError(f"{directory} is not a directory owned by uid {os.getuid()} and closed "
                       f"to every other writer (owner {st.st_uid}, mode {oct(st.st_mode & 0o7777)}); "
                       f"another uid could squat the {callee} socket name there")
    return st.st_dev, st.st_ino


def same_directory(directory: str, identity: tuple[int, int]) -> None:
    """HopError unless `directory` is still the one `own_the_directory` checked."""
    st = os.lstat(directory)
    if (st.st_dev, st.st_ino) != identity:
        raise HopError(f"{directory} was replaced while the socket was being bound")


def peer(sock: socket.socket) -> tuple[int, int, int]:
    """(pid, uid, gid) of the peer of a connected unix socket: SO_PEERCRED on Linux, LOCAL_PEERCRED
    (uid, no pid) on macOS. Anything else raises: a platform that cannot name its peer admits none."""
    if hasattr(socket, "SO_PEERCRED"):
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", raw)
    if sys.platform == "darwin":
        raw = sock.getsockopt(0, 1, 76)         # SOL_LOCAL, LOCAL_PEERCRED, sizeof(struct xucred)
        _version, uid = struct.unpack_from("II", raw)
        return -1, uid, -1
    raise OSError(f"no way to read a unix peer's uid on {sys.platform}")


def allowed_callers(callee: str, table: Table | None = None) -> dict:
    return (table or load()).callers_of(callee)


def check_peer(sock: socket.socket, allowed: dict) -> str:
    """The caller's name, or PeerRefused. Reads nothing from the socket."""
    _pid, uid, _gid = peer(sock)
    for name, want in allowed.items():
        if uid == want:
            return name
    raise PeerRefused(f"uid {uid} is not one of the callers the hop table lists: "
                      f"{sorted(allowed.values())}")


# ------------------------------------------------------------------ the callee's end ----

def _refuse_a_live_socket(path: str, callee: str) -> None:
    """Refuse when something listens on `path`: another live callee, which replacing would orphan.
    A dead socket file is left for `listen`'s rename to replace."""
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.connect(path)
    except (FileNotFoundError, ConnectionRefusedError):
        pass
    else:
        raise HopError(f"another {callee} is already listening on {path}")
    finally:
        probe.close()


def bind_over(sock: socket.socket, path: str) -> None:
    """Bind `sock` at a temporary name beside `path`, chmod it 0660, and rename(2) it over `path`.

    Unlinking first leaves a gap another uid could bind. The temporary name has a 64-bit random
    suffix; if it is taken anyway that is a squatter, and this fails closed at once. A name this
    process did not just create is never removed."""
    tmp = f"{path}.{secrets.token_hex(8)}.tmp"
    limit = 104 if sys.platform == "darwin" else 108          # sizeof(sockaddr_un.sun_path)
    if len(tmp.encode()) >= limit:
        raise HopError(f"the temporary socket path {tmp} is {len(tmp.encode())} bytes; a unix "
                       f"socket path must be under {limit}: use a shorter {HOP_DIR_ENV}")
    try:
        sock.bind(tmp)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise HopError(f"the temporary socket name {tmp} is already taken: another process "
                           f"is squatting beside {path}") from exc
        raise
    try:
        os.chmod(tmp, 0o660)
        os.rename(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)                      # ours: this call just created it
        except FileNotFoundError:
            pass
        raise


def listen(callee: str, directory: str, *, table: Table | None = None) -> socket.socket:
    """Bind `<directory>/<callee>/<callee>.sock`, mode 0660, and return it; a stale socket is
    replaced by rename, never unlinked first."""
    table = table or load()
    if not table.callers_of(callee):
        raise HopError(f"{HOP_DIR_ENV} is set but the hop table lists no unix caller of {callee}")
    me = table.services.get(callee)
    if me is not None and os.getuid() != me:
        raise HopError(f"this process is uid {os.getuid()} and the table says {callee} is {me}; "
                       f"its callers would be checking the wrong service")
    path = socket_path(directory, callee)
    shape.ensure_folder(Path(directory))
    identity = own_the_directory(os.path.dirname(path), callee)
    _refuse_a_live_socket(path, callee)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        bind_over(sock, path)
        same_directory(os.path.dirname(path), identity)
    except BaseException:
        sock.close()
        raise
        # Listening now, so a second callee's probe sees a live socket; the server re-listens.
    sock.listen(socket.SOMAXCONN)
    sock.setblocking(False)
    return sock


def gated(callee: str, table: Table | None = None, *, check=check_peer):
    """uvicorn's HTTP protocol, refusing a unix peer whose uid the table does not list before any
    data is read, and naming the caller as the request's client. `check` exists so a test can
    remove it and watch the wall fail."""
    from uvicorn.protocols.http.auto import AutoHTTPProtocol as Base
    allowed = allowed_callers(callee, table)

    class Gated(Base):
        refused = False

        def connection_made(self, transport):
            raw = transport.get_extra_info("socket")
            if raw is not None and raw.family == socket.AF_UNIX:
                try:
                    caller = check(raw, allowed)
                except Exception as exc:                                   # noqa: BLE001
                    # ANY failure to name the peer refuses it: this gate never fails open.
                    print(f"  hop    {callee}: refused a peer: {exc}", file=sys.stderr, flush=True)
                    self.refused = True
                    transport.abort()
                    return
                super().connection_made(transport)
                # A unix peer has no address; the app's source-address rules need one, and the
                # service the uid names is the honest answer.
                self.client = (caller, 0)
                return
            super().connection_made(transport)

        def connection_lost(self, exc):
            if not self.refused:
                super().connection_lost(exc)

    return Gated


def run(app, callee: str, *, host: str, port: int, tcp: bool, graceful_s: float | None = None,
        on_signal: Callable[[], Any] | None = None) -> None:
    """Serve `app` on the callee's gated socket, plus `host:port` when `tcp`. Only with
    OPENASSIST_HOP_DIR set. `graceful_s` caps how long SIGTERM lets in-flight requests finish (uvicorn
    would wait without limit until the engine kills it); None keeps uvicorn's behaviour. `on_signal` is
    `server_for`'s."""
    import uvicorn
    # proxy_headers=False: the peer name the gate gives is the caller, and X-Forwarded-For must not rewrite it.
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=graceful_s)
    sockets = attach(config, callee, tcp=tcp)
    if sockets is None:
        raise HopError(f"{HOP_DIR_ENV} is not set; {callee} has no socket to serve")
    server_for(config, on_signal).run(sockets=sockets)


def server_for(config, on_signal: Callable[[], Any] | None = None):
    """A `uvicorn.Server` for `config`. With `on_signal`, the first stop signal runs it on a thread while the server keeps serving, and
    only then begins uvicorn's shutdown; a second signal shuts down at once.

    THE WORK HAPPENS BEFORE THE SHUTDOWN, NOT IN THE LIFESPAN'S: uvicorn closes the listening socket, waits `timeout_graceful_shutdown`
    for open connections and only then runs the lifespan's shutdown, so work done there could neither answer a new request with a
    reason nor keep a stream open (the console's `_DrainsItsStreams` meets the same order)."""
    import uvicorn
    if on_signal is None:
        return uvicorn.Server(config)

    class _WorkFirst(uvicorn.Server):
        signalled = False

        def handle_exit(self, sig, frame):
            if self.signalled:
                super().handle_exit(sig, frame)
                return
            self.signalled = True

            def _then() -> None:
                try:
                    on_signal()
                except Exception as exc:                                      # noqa: BLE001
                    print(f"  stop   the work before shutdown failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                finally:
                    uvicorn.Server.handle_exit(self, sig, None)

            threading.Thread(target=_then, name="before-shutdown", daemon=True).start()

    return _WorkFirst(config)


def attach(config, callee: str, *, tcp: bool):
    """Gate `config` (a `uvicorn.Config`) and return `sockets=` for `Server.run`: None without a hop
    directory, else the gated socket, plus the config's port when `tcp`."""
    sock, http = callee_endpoint(callee)
    if sock is None:
        return None
    config.http = http
    return [config.bind_socket(), sock] if tcp else [sock]


def callee_endpoint(callee: str):
    """(unix socket or None, uvicorn `http=` value) for a service that is a callee. With no
    hop directory both are the defaults, and the service listens as it always did."""
    directory = hop_dir()
    if directory is None:
        return None, "auto"
    return listen(callee, directory), gated(callee)


# ------------------------------------------------------------------ the caller's end ----

def verify_callee(sock: socket.socket, callee: str, table: Table | None = None) -> None:
    """A connected socket must be held by the uid the table gives `callee`, or PeerRefused:
    a socket another uid bound is not the service it is named for."""
    want = (table or load()).services[callee]
    _pid, uid, _gid = peer(sock)
    if uid != want:
        raise PeerRefused(f"the {callee} socket is held by uid {uid}, not the {want} the table gives it")


def route(host: str) -> tuple[str, int] | None:
    """(socket path, callee uid) when a call to `host` goes down a socket here, else None."""
    directory = hop_dir()
    if directory is None:
        return None
    table = load()
    name = host.rsplit("@", 1)[-1].split(":", 1)[0].lower()
    if not table.is_unix_callee(name):
        return None
    return socket_path(directory, name), table.services[name]


def dial(host: str, timeout: float | None = None) -> socket.socket | None:
    """A connected socket to the callee `host` names, held by the uid the table gives it; None when `host` is no unix callee
    here (the caller then dials as it always did)."""
    target = route(host)
    if target is None:
        return None
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(target[0])
        verify_callee(sock, host.rsplit("@", 1)[-1].split(":", 1)[0].lower())
    except BaseException:
        sock.close()
        raise
    return sock


class HopConnection(http.client.HTTPConnection):
    """HTTP over the callee's socket, after checking the callee is the uid the table names."""

    def connect(self):
        sock = dial(self.host, None if self.timeout is socket._GLOBAL_DEFAULT_TIMEOUT else self.timeout)
        if sock is None:
            return super().connect()
        self.sock = sock


class HopHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(HopConnection, req)


def install() -> None:
    """Make `urllib.request.urlopen` honour the table for this process."""
    load()
    urllib.request.install_opener(urllib.request.build_opener(HopHandler))


def install_from_env() -> None:
    if hop_dir() is not None:
        install()


def _verifying_backend(callee: str, table: Table):
    """An httpcore backend whose unix connect checks the callee's uid and closes and raises on a
    mismatch, so no HTTP byte (no bearer) reaches a socket another uid holds."""
    from httpcore import AnyIOBackend, ConnectError

    class Verifying(AnyIOBackend):
        async def connect_unix_socket(self, path, timeout=None, socket_options=None):
            stream = await super().connect_unix_socket(path, timeout, socket_options)
            try:
                raw = stream.get_extra_info("socket")
                if raw is None:
                    raise PeerRefused(f"the {callee} socket cannot be named: no raw socket")
                verify_callee(raw, callee, table)
            except BaseException as exc:
                await stream.aclose()
                if isinstance(exc, PeerRefused):
                    raise ConnectError(str(exc)) from exc
                raise
            return stream

    return Verifying()


def httpx_mounts() -> dict:
    """`mounts=` for an httpx client: one unix transport per callee this process reaches, each
    checking the callee's uid on the connected socket before any request is written."""
    directory = hop_dir()
    if directory is None:
        return {}
    import httpcore
    import httpx
    table = load()
    mounts = {}
    for name in sorted({h.callee for h in table.hops if h.transport == "unix"}):
        transport = httpx.AsyncHTTPTransport(uds=socket_path(directory, name))
        # httpx keeps its pool in a private attribute; swapping it is the only way in. If a release
        # renames it, fail loudly here rather than send on an unverified transport.
        if not hasattr(transport, "_pool"):
            raise HopError("httpx no longer keeps its pool at AsyncHTTPTransport._pool; "
                           "refusing to send requests on an unverified transport")
        transport._pool = httpcore.AsyncConnectionPool(
            uds=socket_path(directory, name), network_backend=_verifying_backend(name, table))
        mounts[f"http://{name}"] = transport
    return mounts


def httpx2_mounts() -> dict:
    """`httpx_mounts` for the blocking `httpx2` client the provider SDKs require (they refuse an `httpx` one): the
    callee's uid is read off the connected socket before a request is written."""
    directory = hop_dir()
    if directory is None:
        return {}
    import httpcore2
    import httpx2
    table = load()
    mounts = {}
    for name in sorted({h.callee for h in table.hops if h.transport == "unix"}):
        path = socket_path(directory, name)
        transport = httpx2.HTTPTransport(uds=path)
        if not hasattr(transport, "_pool"):
            raise HopError("httpx2 no longer keeps its pool at HTTPTransport._pool; "
                           "refusing to send requests on an unverified transport")
        transport._pool = httpcore2.ConnectionPool(uds=path, network_backend=_verifying_sync_backend(name, table))
        mounts[f"http://{name}"] = transport
    return mounts


def _verifying_sync_backend(callee: str, table: Table):
    """`_verifying_backend`'s blocking twin: no byte is written to a socket another uid holds."""
    from httpcore2 import ConnectError, SyncBackend

    class Verifying(SyncBackend):
        def connect_unix_socket(self, path, timeout=None, socket_options=None):
            stream = super().connect_unix_socket(path, timeout, socket_options)
            try:
                raw = stream.get_extra_info("socket")
                if raw is None:
                    raise PeerRefused(f"the {callee} socket cannot be named: no raw socket")
                verify_callee(raw, callee, table)
            except BaseException as exc:
                stream.close()
                if isinstance(exc, PeerRefused):
                    raise ConnectError(str(exc)) from exc
                raise
            return stream

    return Verifying()
