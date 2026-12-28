"""Google's hosts are fixed in hostd's code; only the journey can point them at its fake."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import pytest

from hostd.routes import connectors as mod
from tests.deploy.test_compose import _override

REPO = Path(__file__).resolve().parents[2]
SWITCH = mod.JOURNEY_GOOGLE_ENV
FAKE = "http://stub:9000/google"

REAL = (mod.AUTH_ENDPOINT, mod.TOKEN_ENDPOINT, mod.REVOKE_ENDPOINT,
        "https://gmail.googleapis.com/gmail/v1/users/me/profile")


@pytest.mark.parametrize("url", REAL)
def test_with_no_switch_every_endpoint_is_googles(monkeypatch, url):
    monkeypatch.delenv(SWITCH, raising=False)
    assert mod.google_url(url) == url


@pytest.mark.parametrize("url,moved", [
    (mod.AUTH_ENDPOINT, "http://stub:9000/google/o/oauth2/v2/auth"),
    (mod.TOKEN_ENDPOINT, "http://stub:9000/google/token"),
    (mod.REVOKE_ENDPOINT, "http://stub:9000/google/revoke"),
    ("https://gmail.googleapis.com/gmail/v1/users/me/messages?q=a&maxResults=1",
     "http://stub:9000/google/gmail/v1/users/me/messages?q=a&maxResults=1"),
])
def test_the_journeys_switch_moves_the_path_onto_its_fake(monkeypatch, url, moved):
    monkeypatch.setenv(SWITCH, FAKE)
    assert mod.google_url(url) == moved


@pytest.mark.parametrize("offered", [
    "http://evil.example.com/google",         # any other host
    "http://localhost:9000/google",           # even this machine
    "https://stub:9000/google",               # the fake speaks plain http inside the project
    "http://stub.evil.example.com/google",    # a lookalike
    "http://user@evil.example.com:80/",       # userinfo smuggling
    "http://evil.example.com@stub:9000/g",    # the same, with the real host behind it
    "http://[stub",                           # does not parse
    "stub",
    "",
])
def test_the_switch_cannot_name_any_other_host(monkeypatch, offered):
    monkeypatch.setenv(SWITCH, offered)
    for url in REAL:
        assert mod.google_url(url) == url, f"{offered!r} moved {url}"


def test_the_authorize_url_and_the_token_request_follow_the_switch(monkeypatch):
    monkeypatch.setenv(SWITCH, FAKE)
    url = mod.authorize_url(client_id="c", redirect_uri="http://127.0.0.1:1/api/v1/connect/callback",
                            scopes=("s",), state="st", code_challenge="ch")
    assert url.startswith("http://stub:9000/google/o/oauth2/v2/auth?")

    sent = {}

    class _Answer:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"refresh_token": "r"}'

    def _opener(request, timeout=None):
        sent["url"] = request.full_url
        return _Answer()

    mod.exchange_code(code="c", client_id="i", client_secret="s",
                      redirect_uri="http://127.0.0.1:1/api/v1/connect/callback",
                      code_verifier="v", opener=_opener)
    assert sent["url"] == "http://stub:9000/google/token"


def test_no_product_file_names_the_switch_and_only_the_vault_gets_it_in_the_journey():
    product = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert SWITCH not in product, "the product compose file can point hostd at a fake Google"

    named_in = {name for name, service in _override()["services"].items()
                if SWITCH in (service.get("environment") or {})}
    assert named_in == {"vault"}, f"the journey sets the switch on {sorted(named_in)}"
    value = _override()["services"]["vault"]["environment"][SWITCH]
    assert urlsplit(value).hostname == "stub" and "stub" in _override()["services"]

    for path in (REPO / "hostd").rglob("*.py"):
        assert path.name == "connectors.py" or SWITCH not in path.read_text(encoding="utf-8"), (
            f"{path} reads the switch; `google_url` is its one reader")
