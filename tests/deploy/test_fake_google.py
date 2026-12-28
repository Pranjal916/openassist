"""The journey's fake Google refuses what Google refuses (the client, a code used once, the `redirect_uri` it was issued for, the PKCE verifier), so the consent journey cannot go green on anything hostd sends."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

REPO = Path(__file__).resolve().parents[2]
CALLBACK = "http://127.0.0.1:18080/api/v1/connect/callback"
VERIFIER = "v" * 64


@pytest.fixture()
def google():
    spec = importlib.util.spec_from_file_location("stub_provider", REPO / "deploy" / "stub_provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def _consent(google, **over) -> dict:
    query = {"client_id": google.GOOGLE_CLIENT_ID, "redirect_uri": CALLBACK, "state": "S",
             "code_challenge": _challenge(VERIFIER), "code_challenge_method": "S256", **over}
    status, _body, location = google.google_answer("GET", "/o/oauth2/v2/auth", query, {}, "")
    assert status == 302
    back = urlsplit(location)
    assert f"{back.scheme}://{back.netloc}{back.path}" == query["redirect_uri"]
    got = parse_qs(back.query)
    assert got["state"] == ["S"]
    return {"code": got["code"][0]}


def _exchange(google, form: dict) -> tuple[int, dict]:
    base = {"client_id": google.GOOGLE_CLIENT_ID, "client_secret": google.GOOGLE_CLIENT_SECRET,
            "grant_type": "authorization_code", "redirect_uri": CALLBACK, "code_verifier": VERIFIER}
    status, body, _ = google.google_answer("POST", "/token", {}, {**base, **form}, "")
    return status, body


def test_a_code_is_redeemed_once_for_the_redirect_uri_it_was_issued_for(google):
    code = _consent(google)["code"]
    status, body = _exchange(google, {"code": code})
    assert status == 200 and body["refresh_token"] == google.ISSUED["refresh_token"]
    assert _exchange(google, {"code": code})[0] == 400, "a spent code was redeemed again"


def test_a_different_redirect_uri_is_redirect_uri_mismatch(google):
    code = _consent(google)["code"]
    status, body = _exchange(google, {"code": code,
                                      "redirect_uri": "http://127.0.0.1:8787/v1/connect/callback"})
    assert (status, body["error"]) == (400, "redirect_uri_mismatch")


def test_a_verifier_that_is_not_the_challenges_is_refused(google):
    code = _consent(google)["code"]
    assert _exchange(google, {"code": code, "code_verifier": "another" * 10})[0] == 400


def test_an_unknown_client_or_a_code_nobody_issued_is_refused(google):
    code = _consent(google)["code"]
    assert _exchange(google, {"code": code, "client_secret": "wrong"})[0] == 401
    assert _exchange(google, {"code": "journey-code-made-up"})[0] == 400
    status, _, _ = google.google_answer("GET", "/o/oauth2/v2/auth", {"client_id": "someone-else",
                                        "redirect_uri": CALLBACK, "code_challenge": "c",
                                        "code_challenge_method": "S256"}, {}, "")
    assert status == 400


def test_the_profile_read_wants_the_access_token_it_issued(google):
    ask = lambda auth: google.google_answer(                                # noqa: E731
        "GET", "/gmail/v1/users/me/profile", {}, {}, auth)[0]
    assert ask("") == 401 and ask("Bearer ya29.something-else") == 401
    assert ask(f"Bearer {google.ISSUED['access_token']}") == 200
