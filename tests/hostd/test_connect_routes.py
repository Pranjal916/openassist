"""The consent flow as HTTP: the bearer-guarded start, and the one route without a bearer.

Driven through the real FastAPI app rather than by calling the functions, because the
property under test is about ROUTING — which route has a guard, and which guard it has. A
unit test of `consume_state` cannot tell you that the callback is wired to it, and wiring
is what a refactor moves.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from urllib.parse import parse_qs, urlparse

from core.plugins.connectors import clients as clients_mod
from core.plugins.connectors import manifest as manifest_mod
from hostd.routes import connectors as connectors_mod
from hostd.server import create_app
from tests.doubles import google_consents
from tests.security.attacks import attack

TOKEN = "test-bearer"


@pytest.fixture
def client(monkeypatch):
    connectors_mod._PENDING.clear()
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    with TestClient(create_app(token=TOKEN)) as c:
        yield c
    connectors_mod._PENDING.clear()


def auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


@attack("rt-43")
@pytest.mark.parametrize("slug", ["google"])
def test_the_consent_link_asks_for_the_manifests_scopes_alone_and_not_for_what_google_already_granted(client, monkeypatch, slug):
    """`include_granted_scopes=true` makes Google answer a grant that also carries every scope the owner gave this client before,
    so a room's token could hold what its card never showed. The link the owner's browser is sent to asks for the manifest's scopes
    and nothing else, and says nothing that would add the earlier grants."""
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    link = client.post(f"/v1/connect/{slug}/start", headers=auth()).json()["url"]
    query = parse_qs(urlparse(link).query)
    assert query["scope"] == [" ".join(manifest_mod.consent_scopes(slug))]
    assert "include_granted_scopes" not in query


# ------------------------------------------------------------------- the guards ----

@pytest.mark.parametrize("method,path", [
    ("post", "/v1/connect/google/start"),
    ("get", "/v1/connect/status"),
    ("post", "/v1/connect/google/disconnect"),
])
def test_every_connector_route_but_the_callback_needs_the_bearer(client, method, path, monkeypatch):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (False, "", "", "", None))   # the sentinel answers, and says no
    assert getattr(client, method)(path).status_code == 401


def test_the_callback_takes_no_bearer_because_a_browser_carries_none(client):
    """Not a hole — a fact about OAuth. What proves it is not a hole is the next four tests:
    the route is reachable without a token and refuses everything that is not a live
    ticket."""
    answer = client.get("/v1/connect/callback")
    assert answer.status_code != 401 or "ticket" in answer.text.lower()


def test_a_forged_ticket_is_refused(client):
    answer = client.get("/v1/connect/callback",
                        params={"code": "c", "state": "not-a-real-ticket"})
    assert answer.status_code == 401
    # And it does not echo what it rejected: a page that reflects the parameter puts the
    # phished value in the browser history of whoever was phished with it.
    assert "not-a-real-ticket" not in answer.text


def test_a_ticket_is_spent_on_first_use(client, monkeypatch):
    """The replay, through the routes. The first call has to SUCCEED for this to mean
    anything, so the token exchange is stubbed — otherwise 'the second call failed' would
    be true of a flow where the first one failed too."""
    exchanged: list[str] = []

    def _fake_exchange(*, code, client_id, client_secret, redirect_uri,
                       code_verifier, opener=None):
        # `code_verifier` is named rather than swallowed by `**kw`, so this stub cannot go
        # on passing while the real call stops sending one. A stub with a permissive
        # signature is a stub that agrees with any caller, including a broken one.
        assert code_verifier, "the callback redeemed a code without the ticket's verifier"
        exchanged.append(code)
        return {"refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599,
                "scope": "https://www.googleapis.com/auth/gmail.readonly"}

    stored: dict = {}
    monkeypatch.setattr(connectors_mod, "exchange_code", _fake_exchange)
    monkeypatch.setattr(connectors_mod, "store_token",
                        lambda slug, payload: stored.update({slug: payload}))
    # The callback now probes the account after a successful exchange — stubbed here so this
    # replay test does not reach the real Google API.
    monkeypatch.setattr(connectors_mod, "api_get",
                        lambda slug, path, *, token: {"emailAddress": "owner@example.test"})

    state = client.post("/v1/connect/google/start", headers=auth()).json()
    from urllib.parse import parse_qs, urlparse

    ticket = parse_qs(urlparse(state["url"]).query)["state"][0]

    first = client.get("/v1/connect/callback", params={"code": "c1", "state": ticket})
    assert first.status_code == 200 and exchanged == ["c1"]
    assert stored["google"]["refresh_token"] == "1//r"

    second = client.get("/v1/connect/callback", params={"code": "c2", "state": ticket})
    assert second.status_code == 401
    assert exchanged == ["c1"], "a replayed ticket exchanged a second code"


def test_the_callback_stores_the_account_the_credential_belongs_to(client, monkeypatch):
    """The credential bundle carried a `connected` boolean and a timestamp and never who it
    belongs to — a connector whose whole promise is "you can see what it reaches" could not
    say which mailbox it reached. The fix needs no scope widening: `users.getProfile` sits
    inside `gmail.readonly`, already on the signing allowlist, so this is one more signed
    read at the moment a working credential already exists."""
    probed: list[str] = []

    def _fake_exchange(*, code, client_id, client_secret, redirect_uri,
                       code_verifier, opener=None):
        assert code_verifier
        return {"refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599,
                "scope": "https://www.googleapis.com/auth/gmail.readonly"}

    def _fake_api_get(slug, path, *, token):
        assert path == "/gmail/v1/users/me/profile", (
            "the account probe read a different endpoint than the one the manifest scope "
            "actually covers")
        probed.append(slug)
        return {"emailAddress": "owner@example.test"}

    stored: dict = {}
    monkeypatch.setattr(connectors_mod, "exchange_code", _fake_exchange)
    monkeypatch.setattr(connectors_mod, "api_get", _fake_api_get)
    monkeypatch.setattr(connectors_mod, "store_token",
                        lambda slug, payload: stored.update({slug: payload}))

    from urllib.parse import parse_qs, urlparse

    state = client.post("/v1/connect/google/start", headers=auth()).json()
    ticket = parse_qs(urlparse(state["url"]).query)["state"][0]

    answer = client.get("/v1/connect/callback", params={"code": "c1", "state": ticket})
    assert answer.status_code == 200
    assert stored["google"]["account"] == "owner@example.test"
    assert probed == ["google"]


def test_the_page_a_person_sees_never_renders_a_credential(client, monkeypatch):
    monkeypatch.setattr(
        connectors_mod, "exchange_code",
        lambda **kw: {"refresh_token": "1//SECRET-REFRESH", "access_token": "ya29.SECRET",
                      "expires_in": 3599, "scope": "s"})
    monkeypatch.setattr(connectors_mod, "store_token", lambda slug, payload: None)
    monkeypatch.setattr(connectors_mod, "api_get",
                        lambda slug, path, *, token: {"emailAddress": "owner@example.test"})

    from urllib.parse import parse_qs, urlparse

    url = client.post("/v1/connect/google/start", headers=auth()).json()["url"]
    ticket = parse_qs(urlparse(url).query)["state"][0]
    page = client.get("/v1/connect/callback", params={"code": "c", "state": ticket})
    assert "SECRET" not in page.text
    # It says where the credential went, and the WHICH-store half of that claim is checked
    # against the other two owner-facing surfaces in tests/repo/test_connector_custody.py — this
    # line only holds that the page says something at all, which is what stops a page that
    # renders nothing from passing the secret check trivially.
    assert "encrypted store" in page.text


def test_googles_own_refusal_is_shown_as_googles(client):
    """`access_denied` means the owner clicked Cancel. Rendering that as our failure sends
    them to debug a connector that is working."""
    page = client.get("/v1/connect/callback", params={"error": "access_denied"})
    assert page.status_code == 200
    assert "Google" in page.text and "Nothing was stored" in page.text


# -------------------------------------------------------------------- the setup ----

def test_a_missing_oauth_client_says_what_to_do(client, monkeypatch):
    """The owner's own click is last-mile by design, so the error a session hits before
    that click has to name the command that explains it.

    NARROWED TO THE HALF THAT IS STILL ITS OWN JOB (2026-08-30), and the other half's
    successor is named below. This case, and
    `test_status_tells_not_connected_apart_from_no_google_project_yet` below, each cleared
    the `OPENASSIST_GOOGLE_*` pair, which this file's own `client` fixture sets, so clearing it is this test saying which of its
    fixture's worlds it wants. Nothing central can know that, and it stays. The pair is also the per-vendor one — one Google Cloud
    project serves every Google consent — and a `.env` file used to publish it too:
    * the per-vendor pair was never set by anything here. It arrived from a `.env` file
      through `core.cli.load_dotenv`, which publishes into `os.environ` for the life of the
      process, so this case reached its refusal branch by luck: green alone, red under
      `-n auto` in whichever worker had already driven `cli.main`.

    THE SUCCESSOR for that second half is
    `tests/conftest.py::_no_dotenv_key_outlives_the_test_that_published_it`, pinned by
    `tests/repo/test_suite_isolation.py::test_a_variable_read_from_a_file_does_not_outlive_the_test`.
    A variable this process read out of a FILE is now per-test, keyed on
    `dotenv.loaded_keys()` rather than on a name prefix — which also catches the two
    non-`OPENASSIST_` keys the same file publishes, and the fourth `cli.main` driver that landed
    after this patch was written. Both docstrings here used to say the real remedy was a
    suite-wide conftest change and that the cause stayed open; it is closed, and only the
    line that was standing in for it has gone.

    What is deliberately NOT covered is an operator who really exported the vendor pair. The
    recorded reproduction `OPENASSIST_GOOGLE_CLIENT_ID=dummy.apps.googleusercontent.com
    OPENASSIST_GOOGLE_CLIENT_SECRET=dummy uv run pytest <this file>` still reddens both cases,
    and has to: a suite that overrode the environment an operator chose would be a worse bug
    than the one being closed.
    """
    id_env, secret_env = clients_mod.env_names("google")[0]
    monkeypatch.delenv(id_env, raising=False)
    monkeypatch.delenv(secret_env, raising=False)
    answer = client.post("/v1/connect/google/start", headers=auth())
    assert answer.status_code == 503
    assert "openassist connect google --setup" in json.dumps(answer.json())


def test_a_connector_with_no_manifest_cannot_be_started(client):
    """There is nothing to consent to, so there is nothing to connect."""
    answer = client.post("/v1/connect/nosuch/start", headers=auth())
    assert answer.status_code in (404, 503)


def test_status_lists_every_manifest_and_no_credential(client, monkeypatch):
    monkeypatch.setattr(connectors_mod, "read_token", lambda slug: None)
    body = client.get("/v1/connect/status", headers=auth()).json()
    assert "google" in body["connectors"]
    assert body["connectors"]["google"] == {"connected": False, "client_configured": True}


def test_status_tells_not_connected_apart_from_no_google_project_yet(client, monkeypatch):
    """Two states that look identical on a card and want opposite next steps: one is a
    button, the other is fifteen minutes in a console. Until the connect surface grew a page
    the two states could not be distinguished at all, because only this process can see those
    variables.

    Its `delenv` is narrowed to the per-connector pair — the one this file's own `client`
    fixture sets — for the reason the case above carries in full. The per-vendor
    `OPENASSIST_GOOGLE_*` half came from the owner's `.env` and its successor is
    `tests/conftest.py::_no_dotenv_key_outlives_the_test_that_published_it`, pinned by
    `tests/repo/test_suite_isolation.py::test_a_variable_read_from_a_file_does_not_outlive_the_test`.
    """
    monkeypatch.setattr(connectors_mod, "read_token", lambda slug: None)
    id_env, secret_env = clients_mod.env_names("google")[0]
    monkeypatch.delenv(id_env, raising=False)
    monkeypatch.delenv(secret_env, raising=False)
    body = client.get("/v1/connect/status", headers=auth()).json()
    assert body["connectors"]["google"]["client_configured"] is False
    assert body["connectors"]["google"]["connected"] is False
    assert "csecret" not in json.dumps(body), "the status answer carried a client secret"


def test_a_ticket_this_process_did_not_mint_never_produces_a_redirect(client):
    """THE FAILURE PATH IS THE ONE THAT MATTERS. A forged link is exactly the case where an
    attacker chooses the parameters, so the arm that handles it must not have a redirect in
    it at all — a ticket this process did not mint carries no `return_to`, and there is
    nothing else on that arm a caller could supply."""
    answer = client.get("/v1/connect/callback",
                        params={"code": "c", "state": "not-a-real-ticket",
                                # Sent deliberately: the attack this asserts against is a
                                # forged link that names its own destination, so the test
                                # supplies one and requires the route to ignore it.
                                "next": "http://evil.example.com",
                                "return_to": "http://evil.example.com"},
                        follow_redirects=False)
    assert answer.status_code == 401
    assert "location" not in {k.lower() for k in answer.headers}
    assert "evil.example.com" not in answer.text


# ------------------------------------------ two connectors, one project, two vendors ----
#
# CX2's generalisation, tested at hostd's edge because that is where all three per-connector
# facts live: which host a read goes to, how that vendor says "your cursor is too old", and
# which environment variables carry the OAuth client. Every one of them was Gmail's, spelled
# as a constant, and a constant named after one connector is correct until the second.

def test_the_account_probe_reads_from_the_host_the_closed_map_names(monkeypatch):
    """A CLOSED MAP, never derived from the path: a consent that could choose its own host is a consent that can be pointed at an
    attacker's. The Google consent reads nothing through hostd but whose account it is, and that goes to Gmail's host."""
    seen = []
    monkeypatch.setattr(connectors_mod.urllib.request, "urlopen",
                        lambda req, timeout=0: seen.append(req.full_url) or _NoBody())

    connectors_mod.api_get("google", "/gmail/v1/users/me/profile", token="t")

    assert seen == ["https://gmail.googleapis.com/gmail/v1/users/me/profile"]
    assert connectors_mod.API_HOSTS == {"google": "https://gmail.googleapis.com"}, "a second host is a decision, made here"


def test_a_connector_with_no_api_host_is_signed_for_nothing():
    """The default for a proxy holding a credential. A slug with no entry cannot be read at
    all, rather than falling back to whichever host happens to be first in the map."""
    with pytest.raises(connectors_mod.CredentialError, match="no API host"):
        connectors_mod.api_get("nosuch", "/v1/anything", token="t")


def test_api_get_forwards_the_vendors_retry_after_as_text(monkeypatch):
    """A 429's `Retry-After` is forwarded in the message, because hostd's error taxonomy toward core is a message, not a structured
    field. Nothing is forwarded when Google sends no header."""
    import urllib.error

    def _raise(req, timeout=0):
        raise urllib.error.HTTPError(
            "https://x/gmail/v1/users/me/messages/abc", 429, "too many requests",
            {"Retry-After": "5"}, None)

    monkeypatch.setattr(connectors_mod.urllib.request, "urlopen", _raise)
    with pytest.raises(connectors_mod.CredentialError, match=r"retry-after: 5s"):
        connectors_mod.api_get("google", "/gmail/v1/users/me/messages/abc", token="t")


def test_api_get_ignores_a_retry_after_it_cannot_read_as_plain_seconds(monkeypatch):
    """An HTTP-date `Retry-After` is dropped rather than misread as a huge number of
    seconds — this function has no clock to interpret it against, and forwarding a garbled
    number would be worse than forwarding nothing."""
    import urllib.error

    def _raise(req, timeout=0):
        raise urllib.error.HTTPError(
            "https://x/gmail/v1/users/me/messages/abc", 429, "too many requests",
            {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, None)

    monkeypatch.setattr(connectors_mod.urllib.request, "urlopen", _raise)
    with pytest.raises(connectors_mod.CredentialError) as excinfo:
        connectors_mod.api_get("google", "/gmail/v1/users/me/messages/abc", token="t")
    assert "retry-after" not in str(excinfo.value)


class _NoBody:
    """The smallest thing `urlopen`'s context manager contract accepts."""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b"{}"


def test_one_google_project_signs_in_every_google_consent(client, tmp_path, monkeypatch):
    """The owner's fifteen console minutes, spent once. One Google Cloud project issues one OAuth client and every Google consent
    signs in through it, so the credentials are named after the VENDOR the manifest declares. A purely per-consent name would have
    meant a second trip to the console for the same project."""
    google_consents(tmp_path, monkeypatch, "drive")
    monkeypatch.delenv("OPENASSIST_DRIVE_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENASSIST_DRIVE_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "shared.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "shared-secret")

    body = client.get("/v1/connect/status", headers=auth()).json()["connectors"]
    assert body["drive"]["client_configured"] is True, (
        "a Google project that works for one Google consent must work for the others")
    assert "shared-secret" not in json.dumps(body)


def test_a_half_set_pair_is_not_a_configured_client(client, tmp_path, monkeypatch):
    """BOTH HALVES OR NEITHER. Falling through to the vendor pair on a half-set per-consent
    pair would silently mix two projects' credentials, which fails at Google with a message
    about neither of them."""
    google_consents(tmp_path, monkeypatch, "drive")
    monkeypatch.setenv("OPENASSIST_DRIVE_CLIENT_ID", "half.apps.googleusercontent.com")
    monkeypatch.delenv("OPENASSIST_DRIVE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("OPENASSIST_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENASSIST_GOOGLE_CLIENT_SECRET", raising=False)

    body = client.get("/v1/connect/status", headers=auth()).json()["connectors"]
    assert body["drive"]["client_configured"] is False


# ------------------------------------------------- what the vault refuses to hold ----

def test_a_vendor_name_the_vault_refuses_is_a_400_not_a_500(client, tmp_path, monkeypatch):
    """A vendor name becomes a path segment inside the credential store.

    `vault._plain_name` refuses anything that could carry a separator — `Google/Calendar`,
    a pasted URL, `..` — because a caller that chooses where a secret is written chooses
    what it overwrites. That refusal is correct and it was arriving in the browser as an
    unexplained 500, with the vault's own sentence discarded into hostd's log: the one
    person who could fix it by retyping the field was the one person not told what was
    wrong.

    A half-filled form was already a 400 (the line above it). This is the same class of
    thing and it took two attempts to make it answer the same way.
    """
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))

    answer = client.post("/v1/connect/client", headers=auth(), json={
        "vendor": "Google/Calendar", "client_id": "cid", "client_secret": "csecret"})

    assert answer.status_code == 400, (
        f"a name the credential store will not hold answered {answer.status_code}; a 500 "
        f"tells the person who could retype the field nothing at all")
    said = answer.json().get("detail", "")
    assert "plain name" in said, (
        f"the vault's own explanation did not reach the person typing: {said!r}")


def test_a_half_filled_client_is_still_a_400(client):
    """The refusal this one was modelled on, kept beside it: both halves or neither, and a
    pair that would fall through to the next tier and mix two projects' credentials is the
    person's next move rather than a fault."""
    answer = client.post("/v1/connect/client", headers=auth(),
                         json={"vendor": "google", "client_id": "cid"})
    assert answer.status_code == 400
    assert "client secret" in answer.json().get("detail", "")


def test_the_disconnect_route_answers_409_naming_what_else_it_would_kill(client, tmp_path, monkeypatch):
    """409 and not 400: nothing about the request is malformed. The state of the world is
    that this credential is shared, and the caller is being told so — with the siblings as
    DATA, so the card can name them rather than substring-match a sentence."""
    google_consents(tmp_path, monkeypatch, "drive")
    monkeypatch.setattr(connectors_mod, "status", lambda slug: {"connected": slug == "drive"})

    answer = client.post("/v1/connect/google/disconnect", headers=auth())

    assert answer.status_code == 409
    said = answer.json()["detail"]
    assert said["error"] == "shared_grant"
    assert [s["slug"] for s in said["siblings"]] == ["drive"]
    assert "Drive" in said["says"]


def test_an_acknowledged_disconnect_goes_through(client, monkeypatch):
    """The refusal must be a speed bump, not a wall — otherwise the only way to withdraw a
    Google grant is Google's own settings page, which is where this whole flow started."""
    monkeypatch.setattr(connectors_mod, "read_token", lambda slug: None)
    monkeypatch.setattr(connectors_mod, "forget_token", lambda slug: True)

    answer = client.post("/v1/connect/google/disconnect?acknowledge=true", headers=auth())
    assert answer.status_code == 200
    assert answer.json()["slug"] == "google"


# --------------------------------------------------- a sign-in for part of the card ----

READONLY = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"


def _asked(client, **body) -> list[str]:
    answer = client.post("/v1/connect/google/start", headers=auth(), json=body)
    assert answer.status_code == 200, answer.text
    query = parse_qs(urlparse(answer.json()["url"]).query)
    assert "include_granted_scopes" not in query
    return query["scope"][0].split()


def test_a_flow_started_for_part_of_the_card_asks_google_for_exactly_that_part(client):
    """The owner picks how far to go before Google's screen, and the link is that and nothing more, in the manifest's order."""
    assert _asked(client, scopes=[CALENDAR, READONLY]) == [READONLY, CALENDAR]
    assert _asked(client, scopes=[READONLY, SEND, CALENDAR]) == [READONLY, SEND, CALENDAR], "send without compose: the grant 'Grant send' asks for"
    assert _asked(client) == list(manifest_mod.consent_scopes("google")), "no list is the whole card, as before"


@pytest.mark.parametrize("scopes", [
    [READONLY, "https://www.googleapis.com/auth/drive.readonly"],       # beyond the card
    [COMPOSE, SEND],                                                     # under the floor: a grant the vault would call a reconnect
    [],                                                                  # nothing
    [READONLY, READONLY],                                                # the same one twice is not a list anyone meant
    [READONLY, 7],
    "gmail.readonly",
])
def test_a_flow_for_scopes_the_card_does_not_hold_or_the_floor_is_refused_before_a_ticket_is_minted(client, scopes):
    answer = client.post("/v1/connect/google/start", headers=auth(), json={"scopes": scopes})
    assert answer.status_code == 400 and answer.json()["detail"]["error"] == "bad_scopes"
    assert connectors_mod._PENDING == {}


def test_what_google_grants_for_a_part_flow_is_stored_as_granted_and_a_silent_answer_is_the_part_not_the_card(client, monkeypatch):
    """The ticket carries the part: a Google answer that names no scope is read as what was asked, and the card is not what was asked."""
    stored: dict = {}
    monkeypatch.setattr(connectors_mod, "exchange_code", lambda **kw: {"refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599})
    monkeypatch.setattr(connectors_mod, "store_token", lambda slug, payload: stored.update({slug: payload}))
    monkeypatch.setattr(connectors_mod, "api_get", lambda slug, path, *, token: {"emailAddress": "owner@example.test"})
    link = client.post("/v1/connect/google/start", headers=auth(), json={"scopes": [READONLY, CALENDAR]}).json()["url"]
    ticket = parse_qs(urlparse(link).query)["state"][0]
    assert client.get("/v1/connect/callback", params={"code": "c", "state": ticket}).status_code == 200
    assert stored["google"]["scopes"] == [READONLY, CALENDAR]


def _signed_in(client, monkeypatch, *, asked: list[str] | None, google_says: str | None = None) -> dict:
    """The bundle the callback stores for a flow that asked for `asked` (none: the whole card) when Google's answer names `google_says`."""
    stored: dict = {}
    answer = {"refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599, **({} if google_says is None else {"scope": google_says})}
    monkeypatch.setattr(connectors_mod, "exchange_code", lambda **kw: answer)
    monkeypatch.setattr(connectors_mod, "store_token", lambda slug, payload: stored.update({slug: payload}))
    monkeypatch.setattr(connectors_mod, "api_get", lambda slug, path, *, token: {"emailAddress": "owner@example.test"})
    link = client.post("/v1/connect/google/start", headers=auth(), json={} if asked is None else {"scopes": asked}).json()["url"]
    ticket = parse_qs(urlparse(link).query)["state"][0]
    assert client.get("/v1/connect/callback", params={"code": "c", "state": ticket}).status_code == 200
    return stored["google"]


def test_the_bundle_records_what_the_flow_asked_for_beside_what_google_granted(client, monkeypatch):
    """`scopes` is Google's answer; `asked` is the flow's. A page tells a level the owner chose from a grant Google cut short only by comparing them."""
    both = _signed_in(client, monkeypatch, asked=[READONLY, CALENDAR], google_says=f"{READONLY} {CALENDAR}")
    assert both["asked"] == [READONLY, CALENDAR] and both["scopes"] == [READONLY, CALENDAR]
    cut = _signed_in(client, monkeypatch, asked=[READONLY, CALENDAR], google_says=READONLY)
    assert cut["asked"] == [READONLY, CALENDAR] and cut["scopes"] == [READONLY]
    whole = _signed_in(client, monkeypatch, asked=None, google_says=READONLY)
    assert whole["asked"] == list(manifest_mod.consent_scopes("google")) and whole["scopes"] == [READONLY]
    silent = _signed_in(client, monkeypatch, asked=[READONLY, CALENDAR])
    assert silent["asked"] == [READONLY, CALENDAR]


# ------------------------------------------------------- a raise that does not land ----

READ_GRANT = {"refresh_token": "1//kept", "access_token": "ya29.kept", "expires_at": 0, "scopes": [READONLY, CALENDAR], "asked": [READONLY, CALENDAR], "account": "owner@example.test"}


def _raising(client, monkeypatch, exchange) -> tuple[dict, str]:
    """A Read grant is stored, and the owner starts a raise to the whole card: the store, and the raise's ticket."""
    stored = {"google": dict(READ_GRANT)}
    monkeypatch.setattr(connectors_mod, "exchange_code", exchange)
    monkeypatch.setattr(connectors_mod, "store_token", lambda slug, payload: stored.update({slug: payload}))
    monkeypatch.setattr(connectors_mod, "read_token", lambda slug: stored.get(slug))
    monkeypatch.setattr(connectors_mod, "api_get", lambda slug, path, *, token: {"emailAddress": "owner@example.test"})
    link = client.post("/v1/connect/google/start", headers=auth(), json={"scopes": [READONLY, COMPOSE, SEND, CALENDAR]}).json()["url"]
    return stored, parse_qs(urlparse(link).query)["state"][0]


def _failed_exchange(**kw):
    raise connectors_mod.CredentialError("Google refused the code.")


@pytest.mark.parametrize("ending", ["never back", "cancel", "exchange fails", "below the floor", "beyond the card"])
def test_a_raise_that_does_not_land_leaves_the_grant_held_before_it_working(client, monkeypatch, ending):
    """A refresh token cannot be widened in place, so a raise is a new consent; until one lands at or above the floor and inside the card, the old grant is the grant."""
    granted = {"below the floor": f"{COMPOSE} {SEND} {CALENDAR}", "beyond the card": f"{READONLY} {CALENDAR} https://www.googleapis.com/auth/drive.readonly"}.get(ending, "")
    stored, ticket = _raising(client, monkeypatch, _failed_exchange if ending == "exchange fails" else
                              lambda **kw: {"refresh_token": "1//new", "access_token": "ya29.new", "expires_in": 3599, "scope": granted})
    if ending == "cancel":
        client.get("/v1/connect/callback", params={"error": "access_denied", "state": ticket})
    elif ending != "never back":
        page = client.get("/v1/connect/callback", params={"code": "c", "state": ticket})
        assert "connected" not in page.text.split("</title>")[0], ending
    assert stored["google"] == READ_GRANT, ending


def test_a_raise_that_lands_replaces_the_grant_with_the_wider_one(client, monkeypatch):
    whole = f"{READONLY} {COMPOSE} {SEND} {CALENDAR}"
    stored, ticket = _raising(client, monkeypatch, lambda **kw: {"refresh_token": "1//new", "access_token": "ya29.new", "expires_in": 3599, "scope": whole})
    assert client.get("/v1/connect/callback", params={"code": "c", "state": ticket}).status_code == 200
    assert stored["google"]["refresh_token"] == "1//new" and stored["google"]["scopes"] == whole.split()


def test_a_raise_google_returns_narrower_than_the_held_grant_keeps_it_and_names_what_google_left_out(client, monkeypatch):
    """Read and draft held, a raise the owner trimmed on Google's screen comes back above the floor but without
    draft. The old grant is kept, and the page says which scopes Google did not return."""
    stored, ticket = _raising(client, monkeypatch, lambda **kw: {"refresh_token": "1//new", "access_token": "ya29.new", "expires_in": 3599,
                                                                 "scope": f"{READONLY} {SEND} {CALENDAR}"})
    held = {**READ_GRANT, "scopes": [READONLY, COMPOSE, CALENDAR]}
    stored["google"] = dict(held)
    page = client.get("/v1/connect/callback", params={"code": "c", "state": ticket})
    assert page.status_code == 200 and "Nothing was changed" in page.text
    assert "Google did not return: gmail.compose" in page.text
    assert stored["google"] == held
