"""Proof of possession on a client whose secret ships with the build.

**THE TREE HAD NO PKCE AT ALL.** Grepped before this was written: zero matches anywhere for
`code_verifier`, `code_challenge`, `pkce` or `S256`. That was defensible for as long as the
OAuth client was registered per install — the secret was at least a value only the owner had.
It stops being defensible the moment a client ships inside every copy of the application,
because possession of a secret everyone has proves nothing about who is redeeming a code.

What PKCE moves the proof to is a value that never left this process. A code intercepted on
its way back through the browser — a malicious local listener, a shoulder-surfed address bar,
a redirect that lands somewhere unexpected — cannot be redeemed by anyone who does not also
hold the verifier.

**The verifier rides the existing ticket** rather than getting a store of its own, because
the ticket already has every property PKCE asks for and is already tested for them: minted
only by a bearer-guarded route, in memory only, single use, popped rather than read, swept
after ten minutes.
"""

from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import parse_qs, urlparse

import pytest

from hostd.routes import connectors as mod


@pytest.fixture(autouse=True)
def _clean():
    """No ticket survives a test. `_PENDING` is process-global by design."""
    mod._PENDING.clear()
    yield
    mod._PENDING.clear()


# --------------------------------------------------------------------- the transform ----

def test_the_challenge_is_the_sha256_of_the_verifier_and_not_the_verifier():
    """S256, never `plain`. RFC 7636 defines both, and `plain` puts the verifier itself into
    a URL that travels through a browser, an address bar and history — which is the entire
    set of places PKCE exists to keep it out of."""
    state = mod.mint_state("google")
    verifier = mod._PENDING[state][0].verifier
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")

    assert mod.challenge_for(state) == expected
    assert verifier not in mod.challenge_for(state), (
        "the challenge contains the verifier, which means the transform is not one")


def test_the_verifier_is_long_enough_and_shaped_the_way_the_rfc_asks():
    """43-128 unreserved characters. A verifier that a server rejects for its shape fails the
    whole flow at redemption, which is the last moment anyone wants to discover it."""
    state = mod.mint_state("google")
    verifier = mod._PENDING[state][0].verifier
    assert 43 <= len(verifier) <= 128, len(verifier)
    assert re.fullmatch(r"[A-Za-z0-9._~-]+", verifier), verifier


def test_every_flow_gets_its_own_verifier():
    """Two connects at once are two independent proofs, or the second one's code could be
    redeemed with the first one's secret."""
    seen = {mod._PENDING[mod.mint_state("google")][0].verifier for _ in range(50)}
    assert len(seen) == 50


# ------------------------------------------------------------------- the two halves ----

def test_the_authorize_url_carries_the_challenge_and_names_the_method():
    state = mod.mint_state("google")
    url = mod.authorize_url(
        client_id="cid", redirect_uri="http://127.0.0.1:8787/v1/connect/callback",
        scopes=("https://www.googleapis.com/auth/gmail.readonly",), state=state,
        code_challenge=mod.challenge_for(state))

    query = parse_qs(urlparse(url).query)
    assert query["code_challenge"] == [mod.challenge_for(state)]
    assert query["code_challenge_method"] == ["S256"]
    assert mod._PENDING[state][0].verifier not in url, (
        "the verifier is in the URL the browser will carry, which is the one place it must "
        "never be — that is `plain` wearing S256's name")


def test_the_exchange_presents_the_verifier():
    sent: dict = {}

    class _Response:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            import json
            return json.dumps({"refresh_token": "1//r", "access_token": "a",
                               "expires_in": 3599}).encode()

    def _opener(request, timeout=None):
        sent.update(parse_qs(request.data.decode()))
        return _Response()

    mod.exchange_code(code="c", client_id="i", client_secret="s",
                      redirect_uri="http://127.0.0.1:8787/v1/connect/callback",
                      code_verifier="the-verifier", opener=_opener)
    assert sent["code_verifier"] == ["the-verifier"], (
        "the token request went out without the verifier, so the challenge sent at the "
        "start committed to nothing")


# ------------------------------------------------------- refusing to degrade quietly ----

def test_a_url_cannot_be_built_without_a_challenge():
    """A DEFAULT WOULD HAVE BEEN THE BUG. `code_challenge: str = ""` lets a caller forget the
    keyword; the flow then works perfectly and the only difference is that a security
    property is gone, with nothing on any screen saying so."""
    with pytest.raises(TypeError):
        mod.authorize_url(client_id="c", redirect_uri="http://127.0.0.1:1/x",
                          scopes=(), state="s")          # type: ignore[call-arg]
    with pytest.raises(mod.CredentialError, match="no code challenge"):
        mod.authorize_url(client_id="c", redirect_uri="http://127.0.0.1:1/x",
                          scopes=(), state="s", code_challenge="")


def test_an_exchange_cannot_be_made_without_a_verifier():
    with pytest.raises(TypeError):
        mod.exchange_code(code="c", client_id="i", client_secret="s",
                          redirect_uri="http://127.0.0.1:1/x")   # type: ignore[call-arg]
    with pytest.raises(mod.CredentialError, match="no verifier"):
        mod.exchange_code(code="c", client_id="i", client_secret="s",
                          redirect_uri="http://127.0.0.1:1/x", code_verifier="")


def test_a_challenge_for_a_ticket_nobody_minted_raises_rather_than_returning_nothing():
    """The same refusal from the other direction. An empty string here would build a URL
    with no challenge at all, and the flow would succeed."""
    with pytest.raises(mod.StateError):
        mod.challenge_for("never-minted")


def test_spending_the_ticket_spends_the_verifier_with_it():
    """One flow, one proof. The verifier cannot outlive the ticket, because a verifier that
    survives its state is a value a replayed code could still be redeemed with."""
    state = mod.mint_state("google")
    assert mod.consume_state(state).verifier

    with pytest.raises(mod.StateError):
        mod.challenge_for(state)
    with pytest.raises(mod.StateError):
        mod.consume_state(state)


def test_the_challenge_is_readable_twice_before_the_flow_starts_and_that_is_deliberate():
    """`challenge_for` READS where `consume_state` pops, and the asymmetry is not an
    oversight: the challenge is needed to BUILD the authorize URL, before the browser has
    been anywhere, while the ticket is spent at the other end of the flow. The challenge is
    also public by construction — it is in the URL — so reading it twice reveals nothing."""
    state = mod.mint_state("google")
    assert mod.challenge_for(state) == mod.challenge_for(state)
    assert mod.pending_count() == 1, "reading the challenge spent the ticket"


# ------------------------------------------------------------------------ the wire ----

def test_the_whole_flow_carries_it_end_to_end(monkeypatch):
    """**THROUGH THE ROUTES**, because everything above proves the pieces agree with
    themselves. What has to be true is that the process signing people in sends a challenge
    it can later match — the same shape three CH1 pins got wrong by testing the callee.
    """
    from fastapi.testclient import TestClient

    from hostd.server import create_app

    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")

    seen: dict = {}

    def _fake_exchange(*, code, client_id, client_secret, redirect_uri, code_verifier,
                       opener=None):
        seen["verifier"] = code_verifier
        return {"refresh_token": "1//r", "access_token": "a", "expires_in": 3599}

    monkeypatch.setattr(mod, "exchange_code", _fake_exchange)
    monkeypatch.setattr(mod, "store_token", lambda slug, payload: None)
    # The callback probes the account after a successful exchange — stubbed so this PKCE
    # check never reaches the real Google API.
    monkeypatch.setattr(mod, "api_get",
                        lambda slug, path, *, token: {"emailAddress": "owner@example.test"})

    with TestClient(create_app(token="t")) as client:
        started = client.post("/v1/connect/google/start",
                              headers={"Authorization": "Bearer t"}).json()
        query = parse_qs(urlparse(started["url"]).query)
        challenge, state = query["code_challenge"][0], query["state"][0]
        client.get("/v1/connect/callback", params={"code": "c", "state": state})
    assert seen.get("verifier"), "the callback redeemed the code with no verifier at all"
    matched = base64.urlsafe_b64encode(
        hashlib.sha256(seen["verifier"].encode("ascii")).digest()).decode().rstrip("=")
    assert matched == challenge, (
        "the verifier the callback presented does not hash to the challenge the start route "
        "sent — Google would refuse this exchange, and the two halves are not one flow")
