"""`core/jobs/security.py`'s `_osv_query` and the gateway client's calls reach the network with a bare
`urllib.request` call."""

from __future__ import annotations

import socket
import threading
import urllib.request

import pytest

from core.jobs import security as security_mod

#: TEST-NET-1 (RFC 5737) — reserved for documentation, never routed on a real network, so a direct connection
#: attempt to it fails on its own without needing a second process to refuse it.
BLACKHOLE_URL_HTTPS = "https://192.0.2.1/x"
TIMEOUT_S = 1.0


class _CountingListener:
    """A real loopback socket standing in for a proxy nobody declared.

    It only needs to `accept()` — a client that honours `HTTPS_PROXY` connects here before it
    ever sends a byte toward the real target, and that connection is the only fact this test
    needs. Every accepted socket is closed immediately: nothing here needs to speak HTTP, only
    to notice that a TCP handshake was attempted at all.
    """

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.1)
        self.port = self._sock.getsockname()[1]
        self.accepts = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.accepts += 1
            conn.close()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)
        self._sock.close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@pytest.fixture
def listener():
    server = _CountingListener()
    yield server
    server.close()


@pytest.fixture(autouse=True)
def _named_by_the_environment(monkeypatch, listener):
    """Every test in this file runs with the listener named as the proxy for both schemes."""
    monkeypatch.setenv("HTTPS_PROXY", listener.url)
    monkeypatch.setenv("HTTP_PROXY", listener.url)
    monkeypatch.setenv("ALL_PROXY", listener.url)
    # `urlopen` caches the opener it builds on first use, proxies read then: an earlier test's
    # dead listener would refuse the call and pass this one for the wrong reason.
    monkeypatch.setattr(urllib.request, "_opener", None)


def test_the_cve_feed_query_never_reaches_a_proxy_named_by_the_environment(monkeypatch,
                                                                           listener):
    # `_osv_query` has no URL parameter — it always posts to the module's `OSV_URL` — so the
    # blackhole is substituted the same way a caller would swap the feed in a real deploy.
    monkeypatch.setattr(security_mod, "OSV_URL", BLACKHOLE_URL_HTTPS)
    with pytest.raises(Exception):
        security_mod._osv_query([("some-package", "1.0.0", "PyPI")], timeout_s=TIMEOUT_S)
    assert listener.accepts == 0, 'the loopback proxy accepted a connection'


#: The gateway speaks plain http on loopback, so the variable a proxy would ride is
#: `HTTP_PROXY`; the blackhole stands in for the gateway's address.
BLACKHOLE_GATEWAY = "http://192.0.2.1:8788"


def test_a_gateway_post_carrying_the_bearer_never_reaches_a_proxy(monkeypatch, listener):
    from core.security import gateway_client

    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", BLACKHOLE_GATEWAY)
    with pytest.raises(gateway_client._GatewayError):
        gateway_client._post("/authorize", {}, TIMEOUT_S, bearer="a-standing-bearer")
    assert listener.accepts == 0, "gateway_client._post honoured HTTP_PROXY with a bearer on it"


def test_the_live_policy_check_carrying_the_bearer_never_reaches_a_proxy(monkeypatch, listener,
                                                                         tmp_path):
    from core.security import gateway_client
    from core.security import rails

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "policy.json").write_text("{}")
    monkeypatch.setattr(rails, "overlay_path", lambda: tmp_path / "overlay.json")
    monkeypatch.setattr(gateway_client, "bearer_headers",
                        lambda: {"Authorization": "Bearer a-standing-bearer"})
    matches, detail = security_mod.live_policy_matches(tmp_path, url=BLACKHOLE_GATEWAY,
                                                       timeout_s=TIMEOUT_S)
    assert matches is None and "did not answer" in detail
    assert listener.accepts == 0, "live_policy_matches honoured HTTP_PROXY with a bearer on it"


def test_a_gateway_post_goes_down_the_sentinel_socket_when_hops_are_on(monkeypatch, listener):
    """In compose the sentinel has no port, only `<hop dir>/sentinel/sentinel.sock`."""
    import json
    import os
    import re
    import tempfile

    from core.security import gateway_client
    from core.util import hops

    me = os.getuid()
    table = hops.parse(f"group 1\nservice sentinel {me}\nservice agent {me}\n"
                       "hop agent sentinel unix\n")
    directory = tempfile.mkdtemp(prefix="h", dir="/tmp")    # short: a unix path has ~104 bytes
    server = hops.listen("sentinel", directory, table=table)
    server.setblocking(True)
    server.settimeout(5)
    seen = {}

    def answer_once():
        conn, _ = server.accept()
        with conn:
            # The whole request, body included, before answering: http.client sends the body in a
            # second send(), and a close after the headers alone makes that send a broken pipe.
            data = b""
            while b"\r\n\r\n" not in data:
                data += conn.recv(4096)
            head, _, body_in = data.partition(b"\r\n\r\n")
            length = int(re.search(rb"(?i)content-length: (\d+)", head).group(1))
            while len(body_in) < length:
                body_in += conn.recv(4096)
            seen["request"], seen["body"] = data, body_in
            body = json.dumps({"effect": "allow"}).encode()
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                         b"Connection: close\r\n\r\n" + body)

    thread = threading.Thread(target=answer_once, daemon=True)
    thread.start()
    monkeypatch.setenv(hops.HOP_DIR_ENV, directory)
    monkeypatch.setattr(hops, "load", lambda path=None: table)
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", "http://sentinel:8788")
    try:
        answer = gateway_client._post("/authorize", {}, TIMEOUT_S * 5, bearer="a-standing-bearer")
    finally:
        thread.join(5)
        server.close()
    assert answer == {"effect": "allow"}
    assert seen["request"].startswith(b"POST /authorize ")
    assert json.loads(seen["body"]) == {}
    assert listener.accepts == 0, "gateway_client._post honoured HTTP_PROXY with hops on"
