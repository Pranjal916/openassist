"""The consent flow completes through the console: Google's redirect lands on the door, the door relays it to hostd."""

from __future__ import annotations

import http.server
import logging
import threading
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd as hostd_client
from core.security import vault_audit
from hostd.routes import connectors as connectors_mod
from hostd.server import create_app as create_hostd
from tests.doubles import fresh_db

#: The origin the owner's browser reaches the console on; hostd refuses a callback anywhere else.
ORIGIN = "http://127.0.0.1:8080"
CONSOLE = f"{ORIGIN}/api/v1/connect/callback"
HOSTD_OWN = "http://testserver/v1/connect/callback"
HOSTD_TOKEN = "hostd-test-bearer"
CODE = "4/0AX4XfWh-CODE-SENTINEL-must-not-be-logged"


@pytest.fixture()
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "callback-test-token")
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return TestClient(create_app(path), base_url=ORIGIN)


@pytest.fixture()
def vault(monkeypatch):
    """hostd with a Google client, and the console's two calls to it routed in-process."""
    connectors_mod._PENDING.clear()
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    seen: dict = {"exchanged": [], "stored": {}}

    def _exchange(*, code, client_id, client_secret, redirect_uri, code_verifier, opener=None):
        seen["exchanged"].append({"code": code, "redirect_uri": redirect_uri})
        return {"refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599,
                "scope": "https://www.googleapis.com/auth/gmail.readonly"}

    monkeypatch.setattr(connectors_mod, "exchange_code", _exchange)
    monkeypatch.setattr(connectors_mod, "store_token",
                        lambda slug, payload: seen["stored"].update({slug: payload}))
    monkeypatch.setattr(connectors_mod, "api_get",
                        lambda slug, path, *, token: {"emailAddress": "owner@example.test"})

    with TestClient(create_hostd(token=HOSTD_TOKEN)) as hostd:
        def _start(slug, *, redirect_uri=""):
            return hostd.post(f"/v1/connect/{slug}/start", headers={
                "Authorization": f"Bearer {HOSTD_TOKEN}"},
                json={"redirect_uri": redirect_uri} if redirect_uri else {}).json()

        def _callback(*, code, state, error, redirect_uri):
            wanted = {"code": code, "state": state, "error": error, "redirect_uri": redirect_uri}
            answer = hostd.get("/v1/connect/callback",
                               params={k: v for k, v in wanted.items() if v})
            html = answer.headers["content-type"].startswith("text/html")
            return answer.status_code, (answer.text if html else None)

        monkeypatch.setattr(hostd_client, "connector_start", _start)
        monkeypatch.setattr(hostd_client, "connector_callback", _callback)
        seen["hostd"] = hostd
        yield seen
    connectors_mod._PENDING.clear()


def _state_of(url: str) -> str:
    return parse_qs(urlparse(url).query)["state"][0]


def test_the_flow_starts_and_completes_on_the_consoles_own_callback(door, vault):
    """The authorize URL names the console's callback, not hostd's port, which the owner's browser cannot reach."""
    started = door.post("/api/v1/connect/google/start").json()
    query = parse_qs(urlparse(started["url"]).query)
    assert query["redirect_uri"] == [CONSOLE]

    # Google's redirect: a top-level navigation with no bearer and no cookie.
    arrived = door.get("/api/v1/connect/callback",
                       params={"code": CODE, "state": _state_of(started["url"]),
                               "scope": "x", "authuser": "0"}, headers={"Authorization": ""})

    assert arrived.status_code == 200 and "google is connected" in arrived.text
    assert vault["exchanged"] == [{"code": CODE, "redirect_uri": CONSOLE}], (
        "the exchange was not made with the redirect URI the authorize URL carried")
    assert vault["stored"]["google"]["refresh_token"] == "1//r"
    assert arrived.headers["cache-control"] == "no-store"
    assert arrived.headers["referrer-policy"] == "no-referrer"


def test_a_cancelled_consent_is_shown_as_googles(door, vault):
    started = door.post("/api/v1/connect/google/start").json()
    arrived = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                       params={"error": "access_denied", "state": _state_of(started["url"])})
    assert arrived.status_code == 200 and "Nothing was stored" in arrived.text
    assert vault["exchanged"] == []


def test_a_forged_state_gets_hostds_refusal_page(door, vault):
    arrived = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                       params={"code": CODE, "state": "never-minted"})
    assert arrived.status_code == 401 and "not one we are waiting for" in arrived.text
    assert CODE not in arrived.text and "never-minted" not in arrived.text
    assert vault["exchanged"] == []


def test_a_callback_that_arrives_by_another_road_is_refused_and_audited(
        door, vault, tmp_path):
    """A flow started on the console's callback, finished at hostd's own: the ticket is spent."""
    started = door.post("/api/v1/connect/google/start").json()

    arrived = vault["hostd"].get("/v1/connect/callback",
                                 params={"code": CODE, "state": _state_of(started["url"])})

    assert arrived.status_code == 401 and "road this connection started on" in arrived.text
    assert vault["exchanged"] == [] and vault["stored"] == {}
    rows = [r for r in vault_audit.audit_trail() if r.get("action") == "consent"]
    assert len(rows) == 1 and rows[0]["path"] == "google" and "refused" in rows[0]["outcome"]
    assert "http" not in rows[0]["outcome"] and CODE not in str(rows)
    # Spent, not retried: the genuine arrival after it is a replay.
    again = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                     params={"code": CODE, "state": _state_of(started["url"])})
    assert again.status_code == 401 and vault["exchanged"] == []


def test_a_terminal_started_flow_cannot_be_finished_through_the_console(door, vault):
    """The reverse: hostd's own callback is on the ticket, and the console says its own."""
    state = _state_of(hostd_start_from_a_terminal(vault["hostd"]))

    arrived = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                       params={"code": CODE, "state": state})

    assert arrived.status_code == 401 and vault["exchanged"] == []


def hostd_start_from_a_terminal(hostd: TestClient) -> str:
    started = hostd.post("/v1/connect/google/start", headers={
        "Authorization": f"Bearer {HOSTD_TOKEN}"}).json()
    assert parse_qs(urlparse(started["url"]).query)["redirect_uri"] == [HOSTD_OWN]
    return started["url"]


def test_a_ticket_with_no_redirect_uri_is_refused_at_the_callback(vault):
    """Fail closed: a ticket minted without one (nothing in the product does) matches nothing."""
    state = connectors_mod.mint_state("google")
    arrived = vault["hostd"].get("/v1/connect/callback", params={"code": CODE, "state": state})
    assert arrived.status_code == 401 and vault["exchanged"] == []


def test_the_ticket_round_trips_the_redirect_uri_it_was_minted_with():
    state = connectors_mod.mint_state("google", redirect_uri=CONSOLE)
    ticket = connectors_mod.consume_state(state)
    assert ticket.redirect_uri == CONSOLE and ticket.slug == "google"


@pytest.mark.parametrize("offered", [
    "http://evil.example.com/api/v1/connect/callback",     # not the owner's machine
    "http://127.0.0.1.evil.example.com:8080/api/v1/connect/callback",   # a lookalike of loopback
    "http://host.docker.internal:8080/api/v1/connect/callback",   # a container's way home, not Google's
    "http://127.0.0.1:8080/somewhere/else",                # not a callback path
    "http://127.0.0.1:8080/api/v1/connect/callback?x=1",   # a query rides into Google's URL
    "http://127.0.0.1:8080/api/v1/connect/callback#frag",
    "javascript:alert(1)",
    "//127.0.0.1:8080/api/v1/connect/callback",
])
def test_start_refuses_a_redirect_uri_that_is_not_ours(vault, offered):
    answer = vault["hostd"].post("/v1/connect/google/start", json={"redirect_uri": offered},
                                 headers={"Authorization": f"Bearer {HOSTD_TOKEN}"})
    assert answer.status_code == 400 and answer.json()["detail"]["error"] == "bad_redirect_uri"
    assert connectors_mod.pending_count() == 0, "a refused start left a live ticket behind"


@pytest.mark.parametrize("offered,kept", [
    ("http://127.0.0.1:8080/api/v1/connect/callback", "http://127.0.0.1:8080/api/v1/connect/callback"),
    (" http://localhost:18080/api/v1/connect/callback ", "http://localhost:18080/api/v1/connect/callback"),
    ("http://127.0.0.1:8787/v1/connect/callback", "http://127.0.0.1:8787/v1/connect/callback"),
])
def test_start_keeps_a_loopback_callback_exactly(vault, offered, kept):
    started = vault["hostd"].post("/v1/connect/google/start", json={"redirect_uri": offered},
                                  headers={"Authorization": f"Bearer {HOSTD_TOKEN}"}).json()
    assert parse_qs(urlparse(started["url"]).query)["redirect_uri"] == [kept]


@pytest.mark.anonymous
def test_the_callback_takes_no_bearer_and_the_room_cannot_use_it(door, vault, monkeypatch):
    """A browser arriving from Google carries neither a bearer nor a `SameSite=Strict` cookie."""
    anonymous = door.get("/api/v1/connect/callback", params={"code": CODE, "state": "x"})
    assert anonymous.status_code == 401 and "not one we are waiting for" in anonymous.text

    monkeypatch.setenv("OPENASSIST_ROOM_HOSTS", "agent")
    monkeypatch.setenv("OPENASSIST_ROOM_ROUTE", "none")
    room = TestClient(door.app, client=("agent", 0)).get(
        "/api/v1/connect/callback", params={"code": CODE, "state": "x"})
    assert room.status_code == 403


@pytest.mark.anonymous
def test_only_the_named_parameters_reach_hostd(monkeypatch):
    """Over a real socket, because the query string is the whole of what is being checked."""
    got: list[str] = []

    class _Hostd(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                                # noqa: N802
            got.append(self.path)
            body = b"<!doctype html><title>ok</title>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Hostd)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        status, page = hostd_client.connector_callback(
            code=CODE, state="S", error=None, redirect_uri=CONSOLE)
    finally:
        server.shutdown()

    assert (status, page) == (200, "<!doctype html><title>ok</title>")
    assert len(got) == 1
    url = urlparse(got[0])
    assert url.path == "/v1/connect/callback"
    assert parse_qs(url.query) == {"code": [CODE], "state": ["S"], "redirect_uri": [CONSOLE]}


@pytest.mark.anonymous
@pytest.mark.parametrize("hostd_says", ["page", "json_refusal", "down", "slow"])
def test_the_code_reaches_no_log_no_error_and_no_row(
        door, vault, monkeypatch, caplog, capsys, tmp_path, hostd_says):
    """The console's whole obligation about the code: pass it on and forget it."""
    if hostd_says == "json_refusal":
        monkeypatch.setattr(hostd_client, "connector_callback",
                            lambda **kw: (503, None))
    elif hostd_says in ("down", "slow"):
        def _fails(**kw):
            raise {"down": hostd_client.HostdUnavailable, "slow": hostd_client.HostdUnanswered}[
                hostd_says]("hostd did not answer the consent callback")
        monkeypatch.setattr(hostd_client, "connector_callback", _fails)
    started = door.post("/api/v1/connect/google/start", headers={
        "Authorization": "Bearer callback-test-token"}).json()

    with caplog.at_level(logging.DEBUG):
        answer = door.get("/api/v1/connect/callback",
                          params={"code": CODE, "state": _state_of(started["url"])})

    said = capsys.readouterr()
    assert answer.status_code == {"page": 200, "json_refusal": 502, "down": 503, "slow": 504}[hostd_says]
    for where, text in (("the response", answer.text), ("the log capture", caplog.text),
                        ("stdout", said.out), ("stderr", said.err)):
        assert CODE not in text, f"the authorization code is in {where}"
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.suffix in {".db", ".log", ".jsonl", ".json", ".sqlite"}:
            assert CODE.encode() not in path.read_bytes(), f"the code was written to {path}"


@pytest.mark.anonymous
def test_an_unreachable_hostd_raises_nothing_that_names_the_url(monkeypatch):
    """`fetch_json` puts its path in every refusal; the callback's path carries the code."""
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", "http://127.0.0.1:1")
    with pytest.raises(hostd_client.HostdUnavailable) as caught:
        hostd_client.connector_callback(code=CODE, state="S", error=None, redirect_uri=CONSOLE)
    assert CODE not in str(caught.value) and "state=" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


@pytest.mark.anonymous
def test_a_refused_connection_says_nothing_was_stored_and_a_timeout_does_not(
        door, monkeypatch):
    """Only a connection hostd never took lets the page promise that nothing was stored."""
    def _raise(exc):
        def call(**kw):
            raise exc
        return call

    monkeypatch.setattr(hostd_client, "connector_callback",
                        _raise(hostd_client.HostdUnavailable("not reachable")))
    refused = door.get("/api/v1/connect/callback", params={"code": CODE, "state": "S"})
    assert refused.status_code == 503 and "nothing was stored" in refused.text

    monkeypatch.setattr(hostd_client, "connector_callback",
                        _raise(hostd_client.HostdUnanswered("no answer")))
    slow = door.get("/api/v1/connect/callback", params={"code": CODE, "state": "S"})
    assert slow.status_code == 504
    assert "did not answer in time" in slow.text and "card shows whether it connected" in slow.text
    assert "nothing was stored" not in slow.text.lower()

    monkeypatch.setattr(hostd_client, "connector_callback", lambda **kw: (500, None))
    refusal = door.get("/api/v1/connect/callback", params={"code": CODE, "state": "S"})
    assert "nothing was stored" not in refusal.text.lower() and "card shows" in refusal.text


@pytest.mark.anonymous
def test_a_timeout_and_a_refused_connection_are_told_apart_at_the_client(monkeypatch):
    """Over real sockets: a server that accepts and never answers is a timeout (`HostdUnanswered`)."""
    import socket

    monkeypatch.setattr(hostd_client, "CALLBACK_TIMEOUT_S", 0.3)
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(1)
    try:
        monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", f"http://127.0.0.1:{silent.getsockname()[1]}")
        with pytest.raises(hostd_client.HostdUnanswered):
            hostd_client.connector_callback(code=CODE, state="S", error=None, redirect_uri=CONSOLE)
    finally:
        silent.close()

    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", "http://127.0.0.1:1")
    with pytest.raises(hostd_client.HostdUnavailable) as refused:
        hostd_client.connector_callback(code=CODE, state="S", error=None, redirect_uri=CONSOLE)
    assert not isinstance(refused.value, hostd_client.HostdUnanswered)


def test_googles_error_word_is_shown_and_a_web_pages_text_is_not(door, vault):
    """`error` is a query parameter any page can set, and hostd prints it on this origin."""
    shown = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                     params={"error": "access_denied"})
    assert "Google said: access_denied" in shown.text

    for text in ("Your account is locked, call 555-0100", "evil.example/login", "Access_Denied",
                 "a" * 65, "<script>x</script>"):
        page = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                        params={"error": text})
        assert page.status_code == 200 and "Google said: unrecognised" in page.text, text
        assert text not in page.text


def _refused_callbacks(hostd: TestClient) -> int:
    return hostd.get("/v1/connect/status", headers={
        "Authorization": f"Bearer {HOSTD_TOKEN}"}).json()["refused_callbacks"]


def test_the_refused_callback_count_shows_a_scan_and_a_small_non_zero_count_is_normal(
        door, vault, monkeypatch):
    """The callback is public, so a probe earns no custody row; the count is how a scan shows."""
    monkeypatch.setattr(connectors_mod, "read_token", lambda slug: None)
    hostd = vault["hostd"]
    before = _refused_callbacks(hostd)

    for params in ({"code": CODE, "state": "never-minted"},          # a forged ticket
                   {"code": CODE},                                   # no ticket at all
                   {"state": "never-minted"},                        # no code
                   {},                                               # a bare hit
                   {"error": "access_denied", "state": "never-minted"}):   # a Cancel nobody started
        door.get("/api/v1/connect/callback", params=params, headers={"Authorization": ""})
    assert _refused_callbacks(hostd) == before + 5

    cancelled = door.post("/api/v1/connect/google/start").json()
    door.get("/api/v1/connect/callback", headers={"Authorization": ""},
             params={"error": "access_denied", "state": _state_of(cancelled["url"])})
    assert _refused_callbacks(hostd) == before + 5
    # A Cancel SPENDS the ticket: the same state again is refused and counted (a reload of that tab).
    again = door.get("/api/v1/connect/callback", headers={"Authorization": ""},
                     params={"code": CODE, "state": _state_of(cancelled["url"])})
    assert again.status_code == 401 and vault["exchanged"] == []
    assert _refused_callbacks(hostd) == before + 6
    finished = door.post("/api/v1/connect/google/start").json()
    door.get("/api/v1/connect/callback", headers={"Authorization": ""},
             params={"code": CODE, "state": _state_of(finished["url"])})
    assert vault["stored"]["google"] and _refused_callbacks(hostd) == before + 6

    door.get("/api/v1/connect/callback", headers={"Authorization": ""},
             params={"code": CODE, "state": _state_of(finished["url"])})     # the replay is a probe
    assert _refused_callbacks(hostd) == before + 7
    assert CODE not in str(hostd.get("/v1/connect/status", headers={
        "Authorization": f"Bearer {HOSTD_TOKEN}"}).json())


@pytest.mark.anonymous
@pytest.mark.parametrize("hostd_says,status,title", [
    ("down", 503, "hostd did not answer"),
    ("slow", 504, "hostd did not answer in time"),
    ("json_refusal", 502, "hostd refused the callback"),
])
def test_when_hostd_does_not_answer_the_browser_gets_a_page_not_json(
        door, monkeypatch, hostd_says, status, title):
    """The owner's browser is looking at this response."""
    if hostd_says == "json_refusal":
        monkeypatch.setattr(hostd_client, "connector_callback", lambda **kw: (503, None))
    else:
        def _fails(**kw):
            raise {"down": hostd_client.HostdUnavailable,
                   "slow": hostd_client.HostdUnanswered}[hostd_says]("no answer")
        monkeypatch.setattr(hostd_client, "connector_callback", _fails)

    answer = door.get("/api/v1/connect/callback", params={"code": CODE, "state": "S"})

    assert answer.status_code == status
    assert answer.headers["content-type"].startswith("text/html")
    assert answer.headers["cache-control"] == "no-store"
    assert answer.headers["referrer-policy"] == "no-referrer"
    assert answer.text.startswith("<!doctype html>") and f"<h1>{title}</h1>" in answer.text
    assert "/app/static/tokens.css" in answer.text and 'href="/app/chat"' in answer.text
    assert not answer.text.lstrip().startswith("{") and '"error"' not in answer.text
    assert CODE not in answer.text and "state=" not in answer.text
