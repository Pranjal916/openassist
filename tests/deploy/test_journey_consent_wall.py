"""The journey's consent wall, run unchanged in-process against the shipped consent, the real console, hostd and vault, and
the fake Google (`deploy/stub_provider.py`); only the HTTP hops, the container exec and the container search are doubled."""

from __future__ import annotations

import contextlib
import io
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd as hostd_client
from core.security import vault
from hostd.routes import connectors as connectors_mod
from hostd.server import create_app as create_hostd
from tests.doubles import fresh_db
from tests.deploy import journey_view
from tests.deploy.test_stub_cite import _stub

CONSOLE_TOKEN = "console-wall-token"
HOSTD_TOKEN = "hostd-wall-bearer"


@pytest.fixture()
def wall(tmp_path, monkeypatch):
    journey, stub = journey_view.load(), _stub()
    origin = f"http://127.0.0.1:{journey.PORT}"
    for name, value in {"OPENASSIST_DATA_DIR": str(tmp_path), "OPENASSIST_AUDIT_DIR": str(tmp_path / "audit"),
                        "OPENASSIST_API_TOKEN": CONSOLE_TOKEN, connectors_mod.JOURNEY_GOOGLE_ENV: "http://stub:9000/google"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    connectors_mod._PENDING.clear()
    fresh_db(tmp_path / "openassist.db").close()
    console = TestClient(create_app(tmp_path / "openassist.db"), base_url=origin)
    hostd = TestClient(create_hostd(token=HOSTD_TOKEN))
    def token(url, fields, *, opener=None):
        status, body, _ = stub.google_answer("POST", urlsplit(url).path.removeprefix(stub.GOOGLE), {}, dict(fields), "")
        if status != 200:
            raise connectors_mod.CredentialError(f"{url} answered {status}: {json.dumps(body)}")
        return body
    monkeypatch.setattr(connectors_mod, "_post_form", token)
    monkeypatch.setattr(connectors_mod, "api_get", lambda slug, path, *, token: stub.google_answer("GET", path, {}, {}, f"Bearer {token}")[1])
    def fetch_json(path, *, method="GET", body=None, timeout=30.0, opener=None):
        answer = hostd.request(method, path, headers={"Authorization": f"Bearer {HOSTD_TOKEN}"}, json=body)
        if answer.status_code >= 400:
            raise hostd_client.HostdRefused(f"hostd answered {answer.status_code}", status=answer.status_code,
                                            detail=answer.json().get("detail"))
        return answer.json()
    def callback(*, code, state, error, redirect_uri):
        wanted = {"code": code, "state": state, "error": error, "redirect_uri": redirect_uri}
        answer = hostd.get("/v1/connect/callback", params={k: v for k, v in wanted.items() if v})
        return answer.status_code, (answer.text if answer.headers["content-type"].startswith("text/html") else None)
    monkeypatch.setattr(hostd_client, "fetch_json", fetch_json)
    monkeypatch.setattr(hostd_client, "connector_callback", callback)
    checks: list[tuple[str, bool, str]] = []
    def as_console(method, url, bearer="", body=None):
        a = console.request(method, url, headers={"Authorization": f"Bearer {bearer}"} if bearer else {}, json=body)
        return a.status_code, a.text, a.headers
    def at_google(consent_url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(consent_url).query).items()}
        status, _, location = stub.google_answer("GET", urlsplit(consent_url).path.removeprefix(stub.GOOGLE), query, {}, "")
        return status, location or ""
    def in_vault(python, timeout=60):
        with contextlib.redirect_stdout(out := io.StringIO()):
            exec(python, {})                                                        # noqa: S102
        return out.getvalue()
    for name, fake in {
        "say": lambda label, ok, detail="": checks.append((label, bool(ok), detail)),
        "post": lambda url, body, *, bearer="", timeout=30: as_console("POST", url, bearer, body)[:2],
        "get": lambda url, *, bearer="", timeout=10: as_console("GET", url, bearer)[:2],
        "call": lambda url, **kw: as_console(kw.get("method", "GET"), url, kw.get("bearer", ""), kw.get("body")),
        "stub_says": lambda path, body=None: stub.google_answer("GET", path.removeprefix(stub.GOOGLE), {}, {}, "")[1],
        "_browser_at_google": at_google, "in_vault": in_vault, "_where_the_strings_are": lambda strings: [],
    }.items():
        monkeypatch.setattr(journey, name, fake)
    yield journey, stub, checks
    connectors_mod._PENDING.clear()
    vault.named("", "", "")


def test_the_wall_passes_against_the_shipped_consent(wall):
    journey, _stub, checks = wall
    journey.assert_the_consent_flow_completes_through_the_consoles_callback(CONSOLE_TOKEN)
    failed = [(label, detail) for label, ok, detail in checks if not ok]
    assert failed == [], f"the consent wall fails: {failed}"
    assert len(checks) >= 9, f"the wall stopped early: {[label for label, *_ in checks]}"


def test_a_status_without_the_account_fails_the_wall_with_what_the_door_said(wall, monkeypatch):
    """The red names the door's answer for the consent, so it says which half was wrong."""
    journey, _stub, checks = wall
    monkeypatch.setattr(connectors_mod, "api_get", lambda *a, **k: (_ for _ in ()).throw(OSError("the profile read timed out")))

    journey.assert_the_consent_flow_completes_through_the_consoles_callback(CONSOLE_TOKEN)

    failed = {label: detail for label, ok, detail in checks if not ok}
    detail = failed.pop("the door reports it connected, as the account Google named")
    assert failed == {} and detail.startswith("200 ") and "'connected': True" in detail and "'account': None" in detail, detail
