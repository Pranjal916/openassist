"""The peer-credential wall: a socket peer at a uid the hop table does not list is refused before it is read."""

from __future__ import annotations

import os
import socket
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import uvicorn

from core.util import hops

ME = os.getuid()


def _table(callee_uid: int, caller_uid: int) -> hops.Table:
    return hops.parse(
        f"group 1\nservice callee {callee_uid}\nservice caller {caller_uid}\n"
        "hop caller callee unix\n")


async def _app(scope, receive, send):
    if scope["type"] == "http":
        who = (scope.get("client") or ["none"])[0].encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-length", str(len(who)).encode())]})
        await send({"type": "http.response.body", "body": who})


class _Serving:
    """A real uvicorn server on a unix socket behind the gate."""

    def __init__(self, table, *, check=hops.check_peer):
        self.dir = tempfile.mkdtemp(prefix="hop")
        self.table = table
        sock = hops.listen("callee", self.dir, table=table)
        config = uvicorn.Config(_app, http=hops.gated("callee", table, check=check),
                                log_level="critical")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [sock]},
                                       daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)
        assert self.server.started

    def get(self) -> tuple[str, bytes]:
        """('answered', body) or ('closed', b'') — what a peer sees from this socket."""
        sock = socket.socket(socket.AF_UNIX)
        sock.settimeout(5)
        sock.connect(hops.socket_path(self.dir, "callee"))
        try:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: callee\r\nConnection: close\r\n\r\n")
            data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        except (ConnectionResetError, BrokenPipeError):
            # Refused peer: the close lands on recv as RST, or on sendall as EPIPE if it won the race.
            data = b""
        finally:
            sock.close()
        if data.startswith(b"HTTP/1.1 200"):
            return "answered", data.split(b"\r\n\r\n", 1)[1]
        return "closed", data

    def stop(self):
        self.server.should_exit = True
        self.thread.join(5)


def wrong_uid_is_refused(serving: _Serving) -> bool:
    """THE WALL: the peer (this process) is refused, and nothing answered it."""
    verdict, body = serving.get()
    return verdict == "closed" and body == b""


@pytest.fixture
def serving():
    made = []

    def make(table, **kw):
        s = _Serving(table, **kw)
        made.append(s)
        return s
    yield make
    for s in made:
        s.stop()


def test_a_peer_at_a_uid_the_table_does_not_list_is_refused(serving):
    assert wrong_uid_is_refused(serving(_table(callee_uid=ME, caller_uid=ME + 1)))


def test_negative_control_the_listed_uid_is_admitted_and_named(serving):
    s = serving(_table(callee_uid=ME, caller_uid=ME))
    assert s.get() == ("answered", b"caller")


def test_the_wall_fails_when_the_check_is_removed(serving):
    """A mutation: with the check a no-op, the wall must report the wrong uid ADMITTED."""
    mutated = serving(_table(callee_uid=ME, caller_uid=ME + 1), check=lambda sock, allowed: "x")
    assert not wrong_uid_is_refused(mutated)


def test_a_callee_refuses_to_listen_as_a_uid_the_table_does_not_give_it(tmp_path):
    with pytest.raises(hops.HopError, match="callee"):
        hops.listen("callee", str(tmp_path), table=_table(callee_uid=ME + 1, caller_uid=ME))


def test_a_callee_with_no_unix_caller_refuses_to_listen(tmp_path):
    table = hops.parse("group 1\nservice callee 5\nhop browser callee tcp the browser\n")
    with pytest.raises(hops.HopError, match="no unix caller"):
        hops.listen("callee", str(tmp_path), table=table)


def test_a_caller_refuses_a_socket_held_by_a_different_uid(serving, monkeypatch):
    """The callee's end is checked too: a socket another uid bound is not the callee."""
    s = serving(_table(callee_uid=ME, caller_uid=ME))
    wrong = _table(callee_uid=ME + 1, caller_uid=ME)
    monkeypatch.setenv(hops.HOP_DIR_ENV, s.dir)
    monkeypatch.setattr(hops, "load", lambda path=None: wrong)
    conn = hops.HopConnection("callee:1")
    with pytest.raises(hops.PeerRefused, match="not the"):
        conn.connect()


def test_urllib_reaches_the_callee_through_the_socket_and_not_tcp(serving, monkeypatch):
    s = serving(_table(callee_uid=ME, caller_uid=ME))
    monkeypatch.setenv(hops.HOP_DIR_ENV, s.dir)
    monkeypatch.setattr(hops, "load", lambda path=None: s.table)
    opener = urllib.request.build_opener(hops.HopHandler)
    with opener.open("http://callee:8788/x", timeout=5) as answer:
        assert answer.read() == b"caller"
    # A name that is not a unix callee is left to TCP, so a service that stays TCP is untouched.
    assert hops.route("somewhere-else") is None
    assert hops.route("callee:8788") == (hops.socket_path(s.dir, "callee"), ME)


def test_with_no_hop_directory_nothing_is_routed(monkeypatch):
    monkeypatch.delenv(hops.HOP_DIR_ENV, raising=False)
    assert hops.route("callee") is None
    assert hops.callee_endpoint("callee") == (None, "auto")
    assert hops.httpx_mounts() == {} and hops.httpx2_mounts() == {}


def test_a_refused_peer_is_never_read(serving):
    """The gate acts at connect: the request is not parsed, so not even a 400 comes back."""
    s = serving(_table(callee_uid=ME, caller_uid=ME + 1))
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(5)
    sock.connect(hops.socket_path(s.dir, "callee"))
    try:
        try:
            sock.sendall(b"NOT HTTP AT ALL\r\n\r\n")
            assert sock.recv(4096) == b""
        except (ConnectionResetError, BrokenPipeError):
            pass    # refused before reading: the close shows as RST on recv or EPIPE on sendall
    finally:
        sock.close()


def test_the_real_table_parses_and_every_unix_hop_has_two_uids():
    from pathlib import Path
    table = hops.parse(Path(__file__).resolve().parents[2].joinpath("deploy/uids.table").read_text())
    assert table.callers_of("sentinel") == {"agent": 65544, "console": 65541, "vault": 65543,
                                            "sentinel": 65542, "edge": 65547}
    assert table.callers_of("rooms") == {"agent": 65544, "console": 65541, "rooms": 65550}
    assert table.callers_of("channels") == {"console": 65541, "channels": 65553}
    assert {h.callee for h in table.hops if h.transport == "tcp"} == {"console", "smokescreen", "smokescreen-edge",
                                                                       "smokescreen-channels"}


def test_a_bad_table_names_the_row():
    with pytest.raises(hops.HopError, match="hop transport 'udp'"):
        hops.parse("group 1\nservice a 1\nhop a a udp\n")
    with pytest.raises(hops.HopError, match="no `service` row"):
        hops.parse("group 1\nservice a 1\nhop b a unix\n")
    with pytest.raises(hops.HopError, match="no `group` row"):
        hops.parse("service a 1\n")


def test_a_second_callee_does_not_take_a_live_ones_socket_but_replaces_a_dead_ones(tmp_path):
    """A one-off container or a double start must not orphan the live server: its callers dial the path."""
    d = tempfile.mkdtemp(prefix="hop")
    table = _table(callee_uid=ME, caller_uid=ME)
    live = hops.listen("callee", d, table=table)
    with pytest.raises(hops.HopError, match="already listening"):
        hops.listen("callee", d, table=table)
    live.close()                              # the file stays behind, like a crashed run's
    assert os.path.exists(hops.socket_path(d, "callee"))
    hops.listen("callee", d, table=table).close()


def _stream_through_mounts(s, table, monkeypatch):
    import asyncio
    import httpx
    monkeypatch.setenv(hops.HOP_DIR_ENV, s.dir)
    monkeypatch.setattr(hops, "load", lambda path=None: table)

    async def go():
        async with httpx.AsyncClient(mounts=hops.httpx_mounts(), timeout=5) as client:
            async with client.stream("GET", "http://callee/x",
                                     headers={"Authorization": "Bearer SECRET"}) as answer:
                return (await answer.aread()).decode()
    return asyncio.run(go())


def test_httpx_reaches_the_callee_held_by_the_listed_uid(serving, monkeypatch):
    s = serving(_table(callee_uid=ME, caller_uid=ME))
    assert _stream_through_mounts(s, s.table, monkeypatch) == "caller"


@pytest.fixture
def held_by_me(monkeypatch):
    """A callee socket held by ME while the caller's table says the callee is ME+1; yields what it heard."""
    sock_dir = tempfile.mkdtemp(prefix="hop")
    listener = socket.socket(socket.AF_UNIX)
    path = hops.socket_path(sock_dir, "callee")
    os.mkdir(os.path.dirname(path), 0o750)
    listener.bind(path)
    listener.listen(4)
    listener.settimeout(0.5)
    heard = bytearray()

    def accept_and_listen():
        try:
            while True:
                conn, _ = listener.accept()
                conn.settimeout(0.5)
                try:
                    heard.extend(conn.recv(65536))
                except (socket.timeout, OSError):
                    pass
        except (socket.timeout, OSError):
            pass
    t = threading.Thread(target=accept_and_listen, daemon=True)
    t.start()
    monkeypatch.setenv(hops.HOP_DIR_ENV, sock_dir)
    monkeypatch.setattr(hops, "load", lambda path=None: _table(callee_uid=ME + 1, caller_uid=ME))
    yield heard
    t.join(3)
    listener.close()


def test_httpx_never_sends_its_bearer_to_a_socket_another_uid_holds(held_by_me):
    import asyncio

    import httpx

    async def go():
        async with httpx.AsyncClient(mounts=hops.httpx_mounts(), timeout=5) as client:
            await client.get("http://callee/x", headers={"Authorization": "Bearer SECRET"})
    with pytest.raises(httpx.HTTPError, match="not the"):
        asyncio.run(go())
    assert bytes(held_by_me) == b""


def test_httpx2_reaches_the_callee_held_by_the_listed_uid(serving, monkeypatch):
    """The provider SDKs' client (`httpx2`, blocking) takes the same road and the same check."""
    import httpx2
    s = serving(_table(callee_uid=ME, caller_uid=ME))
    monkeypatch.setenv(hops.HOP_DIR_ENV, s.dir)
    monkeypatch.setattr(hops, "load", lambda path=None: s.table)
    with httpx2.Client(mounts=hops.httpx2_mounts(), timeout=5) as client:
        assert client.get("http://callee/x", headers={"Authorization": "Bearer SECRET"}).text == "caller"


def test_httpx2_never_sends_its_bearer_to_a_socket_another_uid_holds(held_by_me):
    import httpx2
    with httpx2.Client(mounts=hops.httpx2_mounts(), timeout=5) as client:
        with pytest.raises(httpx2.HTTPError, match="not the"):
            client.get("http://callee/x", headers={"Authorization": "Bearer SECRET"})
    assert bytes(held_by_me) == b""


_SERVICES = hops.parse("group 1\nservice agent 77\nservice runner 78\nservice other 79\n"
                       "hop agent other unix\nhop other agent unix\nhop agent runner unix\n"
                       "hop runner runner unix\n")


def _as_uid(monkeypatch, uid, container=True):
    monkeypatch.delenv(hops.HOP_DIR_ENV, raising=False)
    monkeypatch.delenv(hops.HOPS_OFF_ENV, raising=False)
    monkeypatch.delenv(hops.ROLE_ENV, raising=False)
    monkeypatch.setattr(os, "getuid", lambda: uid)
    from core import runtime
    monkeypatch.setattr(runtime, "in_container", lambda: container)


def test_a_service_uid_with_no_hop_directory_refuses_to_start(monkeypatch):
    _as_uid(monkeypatch, 77)
    with pytest.raises(hops.HopError, match=hops.HOP_DIR_ENV):
        hops.require_hop_dir(_SERVICES)


def test_the_opt_out_the_runner_and_a_host_are_let_through(monkeypatch):
    _as_uid(monkeypatch, 77)
    monkeypatch.setenv(hops.HOPS_OFF_ENV, "1")
    hops.require_hop_dir(_SERVICES)
    _as_uid(monkeypatch, 78)                     # the runner serves its own socket
    hops.require_hop_dir(_SERVICES)
    _as_uid(monkeypatch, 77, container=False)    # a host has no table to hold it to
    hops.require_hop_dir(_SERVICES)
    _as_uid(monkeypatch, 77)
    monkeypatch.setenv(hops.HOP_DIR_ENV, "/run/hops")
    hops.require_hop_dir(_SERVICES)


def test_an_unreadable_table_in_a_service_container_refuses_but_a_plain_process_passes(
        monkeypatch, tmp_path):
    _as_uid(monkeypatch, 77)
    monkeypatch.setenv(hops.TABLE_ENV, str(tmp_path / "missing.table"))
    hops.require_hop_dir()                                   # no role: not a service container
    monkeypatch.setenv(hops.ROLE_ENV, "agent")
    with pytest.raises(hops.HopError, match="cannot be read"):
        hops.require_hop_dir()


def test_the_httpx_pool_swap_refuses_when_the_private_attribute_it_relies_on_is_gone(monkeypatch, tmp_path):
    import httpx

    class NoPool:                                            # a release that renamed `_pool`
        def __init__(self, uds=None):
            self.connections = None

    table = _table(callee_uid=ME, caller_uid=ME)
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(hops, "load", lambda path=None: table)
    assert "http://callee" in hops.httpx_mounts()            # control: the real transport swaps
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", NoPool)
    with pytest.raises(hops.HopError, match="_pool"):
        hops.httpx_mounts()


def test_a_restart_replaces_a_dead_socket_by_rename_and_never_unlinks_the_path(monkeypatch):
    tmp_path = Path(tempfile.mkdtemp(prefix="hop"))     # short: a unix path has ~104 bytes
    table = _table(callee_uid=ME, caller_uid=ME)
    path = hops.socket_path(str(tmp_path), "callee")
    hops.listen("callee", str(tmp_path), table=table).close()   # a crashed run's dead socket
    first = os.stat(path).st_ino
    seen = {}
    real_rename, real_unlink = os.rename, os.unlink

    def rename(src, dst, *a, **k):
        seen["present_at_rename"] = os.path.exists(dst)
        seen["renamed"] = (src, dst)
        return real_rename(src, dst, *a, **k)

    def unlink(p, *a, **k):
        assert p != path, "the socket path was unlinked before the new socket was in place"
        return real_unlink(p, *a, **k)

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(os, "unlink", unlink)
    sock = hops.listen("callee", str(tmp_path), table=table)
    sock.close()
    assert seen["present_at_rename"] and seen["renamed"][1] == path
    assert os.stat(path).st_ino != first
    assert os.listdir(tmp_path) == ["callee"]
    assert os.listdir(tmp_path / "callee") == ["callee.sock"], "a temporary socket name was left behind"


def test_a_taken_temporary_name_fails_closed_naming_the_path_and_is_never_removed(monkeypatch):
    tmp_path = Path(tempfile.mkdtemp(prefix="hop"))
    table = _table(callee_uid=ME, caller_uid=ME)
    path = hops.socket_path(str(tmp_path), "callee")
    os.mkdir(os.path.dirname(path), 0o750)
    squat = socket.socket(socket.AF_UNIX)
    squat.bind(f"{path}.aa.tmp")
    monkeypatch.setattr(hops.secrets, "token_hex", lambda n=8: "aa")
    with pytest.raises(hops.HopError, match="squatting") as caught:
        hops.listen("callee", str(tmp_path), table=table)
    assert f"{path}.aa.tmp" in str(caught.value)
    assert os.path.exists(f"{path}.aa.tmp"), "the squatter's file was removed"
    monkeypatch.undo()                                   # control: a random name starts
    hops.listen("callee", str(tmp_path), table=table).close()
    squat.close()


def test_a_socket_directory_too_long_for_the_temporary_name_is_named():
    long = "/tmp/" + "d" * 120
    sock = socket.socket(socket.AF_UNIX)
    with pytest.raises(hops.HopError, match="must be under"):
        hops.bind_over(sock, long + "/callee/callee.sock")
    sock.close()


def test_the_runner_binds_by_rename_too(monkeypatch):
    from core.sandbox.runner import server
    tmp_path = Path(tempfile.mkdtemp(prefix="run"))
    path = tmp_path / "runner.sock"
    stale = socket.socket(socket.AF_UNIX)
    stale.bind(str(path))
    stale.close()                                              # a crashed run's dead socket
    seen = {}
    real = hops.bind_over

    def spy(sock, p):
        seen["present"] = os.path.exists(p)
        real(sock, p)
        raise KeyboardInterrupt                                # stop `serve` after the bind

    monkeypatch.setattr(hops, "bind_over", spy)
    with pytest.raises(KeyboardInterrupt):
        server.serve(str(path))
    assert seen["present"], "the runner removed its socket before binding"


def test_a_callee_lives_in_a_directory_of_its_own_named_for_it(tmp_path):
    assert hops.socket_path("/run/hops", "vault") == "/run/hops/vault/vault.sock"
    d = tempfile.mkdtemp(prefix="hop")
    hops.listen("callee", d, table=_table(callee_uid=ME, caller_uid=ME)).close()
    assert os.listdir(d) == ["callee"] and os.listdir(os.path.join(d, "callee")) == ["callee.sock"]


@pytest.mark.parametrize("mode", [0o770, 0o757, 0o722])
def test_a_callee_directory_another_uid_could_create_in_is_refused(mode):
    """Fail closed: serving from a directory the agent can write would let it pre-create the final socket name."""
    d = tempfile.mkdtemp(prefix="hop")
    callee_dir = os.path.join(d, "callee")
    os.mkdir(callee_dir)
    os.chmod(callee_dir, mode)
    table = _table(callee_uid=ME, caller_uid=ME)
    with pytest.raises(hops.HopError, match="squat"):
        hops.listen("callee", d, table=table)
    os.chmod(callee_dir, 0o2750)
    hops.listen("callee", d, table=table).close()


def test_a_callee_directory_that_is_a_symlink_is_refused():
    d = tempfile.mkdtemp(prefix="hop")
    elsewhere = tempfile.mkdtemp(prefix="hop")
    os.symlink(elsewhere, os.path.join(d, "callee"))
    with pytest.raises(hops.HopError):
        hops.listen("callee", d, table=_table(callee_uid=ME, caller_uid=ME))


def test_the_runner_refuses_to_serve_from_a_directory_the_group_can_write(monkeypatch):
    """`serve` in the stack (a table of callers given) checks its own directory."""
    from core.sandbox.runner import server
    d = Path(tempfile.mkdtemp(prefix="run"))
    reached = []

    def spy(sock, p):
        reached.append(p)
        raise KeyboardInterrupt                            # stop `serve` after the bind

    monkeypatch.setattr(hops, "bind_over", spy)
    os.chmod(d, 0o2770)
    with pytest.raises(hops.HopError, match="squat"):
        server.serve(str(d / "runner.sock"), {"agent": ME})
    assert reached == []
    os.chmod(d, 0o2750)
    with pytest.raises(KeyboardInterrupt):
        server.serve(str(d / "runner.sock"), {"agent": ME})
    assert reached == [str(d / "runner.sock")]
    # the host lane (no table) is not held to it
    os.chmod(d, 0o2770)
    with pytest.raises(KeyboardInterrupt):
        server.serve(str(d / "runner.sock"), None)


def test_a_callee_directory_swapped_during_the_bind_is_refused(monkeypatch):
    """`listen` checks the directory, binds, then checks it is still the same directory."""
    d = tempfile.mkdtemp(prefix="hop")
    table = _table(callee_uid=ME, caller_uid=ME)
    hops.listen("callee", d, table=table).close()                          # control: no swap
    real = hops.bind_over

    def bind_then_swap(sock, path):
        real(sock, path)
        callee_dir = os.path.dirname(path)
        os.rename(callee_dir, callee_dir + ".moved")
        os.mkdir(callee_dir, 0o750)

    monkeypatch.setattr(hops, "bind_over", bind_then_swap)
    with pytest.raises(hops.HopError, match="replaced"):
        hops.listen("callee", d, table=table)


def test_every_server_start_ignores_forwarded_headers():
    """A server whose caller check reads the peer address must not let `X-Forwarded-For` rewrite it."""
    import ast
    root = Path(__file__).resolve().parents[2]
    starts = 0
    for base in ("core", "hostd"):
        for path in (root / base).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in ("run", "Config")
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "uvicorn"):
                    starts += 1
                    kw = {k.arg: k.value for k in node.keywords}
                    off = kw.get("proxy_headers")
                    assert isinstance(off, ast.Constant) and off.value is False, f"{path.relative_to(root)}:{node.lineno}"
                    assert "forwarded_allow_ips" not in kw, f"{path.relative_to(root)}:{node.lineno}"
    assert starts >= 4, "the scan found too few server starts; it has gone blind"
