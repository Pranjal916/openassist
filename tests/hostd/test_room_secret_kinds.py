"""A room is handed a secret of one of two kinds, and of neither does it get the refresh token or the OAuth client.

`token`: a value the owner typed into the room mount of the vault, handed as typed. `oauth`: a consent hostd holds a refresh token
for, of which the room gets an access token that hostd minted at its start (a JSON document with the token, its scopes, the account
and when it expires), by the vendor the consent names. The kind of a name is the vault's answer and not the spec's or the caller's:
a name that is a consent's slug is `oauth` whatever else shares it, and any other is `token`.

WHAT IS A STAND-IN HERE. Google's token endpoint, as `connectors._post_form`: each refresh answers a new token and records what it
was asked. Everything else is the product's own, over the plugin store of `tests/plugins/store_room.py`.
"""

from __future__ import annotations

import dataclasses
import json
import time
from datetime import UTC, datetime

import pytest

from core.plugins.connectors import clients
from core.plugins.connectors import manifest as manifest_mod
from core.security import vault as vault_mod
from core.plugins.domain.secret import Secret, SecretKind
from hostd.routes import connectors, roomsecrets
from hostd.secrets import ROOM_SECRET_MOUNT
from tests.plugins.store_room import VALUES, held, world  # noqa: F401 - fixtures
from tests.rooms.test_room_secrets_route import body, client, gateway, mint, post, rows  # noqa: F401 - harness
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

READONLY = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
SCOPES = [READONLY, COMPOSE, SEND, CALENDAR]
ACCOUNT = "owner@example.test"
REFRESH = "1//refresh-token-that-must-never-reach-a-room"
CACHED = "ya29.cached-token-that-must-not-be-handed"
CLIENT_ID, CLIENT_SECRET = "client-id-that-must-never-reach-a-room", "client-secret-that-must-never-reach-a-room"
LONG_LIVED = (REFRESH, CACHED, CLIENT_ID, CLIENT_SECRET)


class Google:
    """The token endpoint: each refresh answers `ya29.minted-<n>` and keeps what it was asked; `refuses` makes it say no as Google does."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.refuses = ""

    def __call__(self, url, fields, *, opener=None):
        self.calls.append((url, dict(fields)))
        if self.refuses:
            raise connectors.CredentialError(self.refuses)
        return {"access_token": f"ya29.minted-{len(self.calls)}", "expires_in": 3600}


@pytest.fixture
def google(world, monkeypatch, tmp_path):  # noqa: F811
    """Google stood in for, and one OAuth client for hostd to refresh with."""
    for var in ("OPENASSIST_GMAIL_CLIENT_ID", "OPENASSIST_GMAIL_CLIENT_SECRET", "OPENASSIST_GOOGLE_CLIENT_ID",
                "OPENASSIST_GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(clients, "_config_dir", lambda: tmp_path / "no-shipped-clients")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    fake = Google()
    monkeypatch.setattr(connectors, "_post_form", fake)
    return fake


def connect(slug: str = "google", scopes=tuple(SCOPES)) -> None:
    """The owner's grant: a refresh token, and an access token the cache would still serve for most of an hour."""
    connectors.store_token(slug, {"refresh_token": REFRESH, "access_token": CACHED, "expires_at": time.time() + 3000,
                                  "scopes": list(scopes), "account": ACCOUNT, "connected_ms": 1787000000000})


def ask(gateway, room, n: int):
    names = room.spec.secret_names
    return post(client(), body(mint(gateway, room.spec.spec_digest, names, f"t{n}"), room.spec.spec_digest, names, "widgets"),
                room=f"{n:016x}")


def no_long_lived_value(*texts: str) -> bool:
    return not any(value in text for text in texts for value in LONG_LIVED)


def trail() -> str:
    return vault_mod.audit_path().read_text()


# ------------------------------------------------------------------------------------------------ kind oauth ----

@attack("rt-43")
def test_an_oauth_secret_is_a_token_minted_for_this_start_with_its_expiry_and_nothing_longer_lived(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"])
    connect()

    first, second = ask(gateway, room, 1), ask(gateway, room, 2)

    assert (first.status_code, second.status_code) == (200, 200)
    handed = [json.loads(r.json()["secrets"]["google"]) for r in (first, second)]
    stops = [one.pop("expiry") for one in handed]
    assert handed == [{"access_token": f"ya29.minted-{n}", "scopes": SCOPES, "account": ACCOUNT} for n in (1, 2)], (
        "a room start must mint, and exactly these four things leave: the cached token and the refresh token are not among them")
    for stop in stops:       # RFC 3339, UTC to the second and ending in Z, a minute inside the hour
        left = datetime.strptime(stop, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() - time.time()
        assert 3400 < left <= 3600, stop
    assert no_long_lived_value(first.text, second.text), "a room saw a long-lived value"
    # hostd alone spent the refresh token and the client, once per start, at Google's token endpoint.
    assert [(url, f["grant_type"], f["refresh_token"], f["client_id"], f["client_secret"]) for url, f in google.calls] == [
        (connectors.TOKEN_ENDPOINT, "refresh_token", REFRESH, CLIENT_ID, CLIENT_SECRET)] * 2
    assert no_long_lived_value(trail()) and "ya29.minted" not in trail()
    outcomes = [r["outcome"].split(" (room")[0] for r in rows() if r["action"] == "room_secret"]
    assert outcomes == ["handed [google: a fresh access token, minted with env:OPENASSIST_GOOGLE_CLIENT_ID]"] * 2


@attack("rt-43")
@pytest.mark.parametrize("name", ["oauth-client.google", "oauth-client.", "oauth-client.anything-at-all"])
def test_a_spec_that_names_an_oauth_client_is_refused_before_a_ticket_is_spent_or_the_vault_opened(gateway, world, held, google, name):  # noqa: F811
    room = world.install(secret_names=[name])
    connect()
    connectors.put_client("google", client_id=CLIENT_ID, client_secret=CLIENT_SECRET)
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, name, {"value": CLIENT_SECRET})
    before = list(held)         # the writes above read their entries back

    reply = ask(gateway, room, 1)

    assert reply.status_code == 403 and "OAuth client" in reply.text and no_long_lived_value(reply.text)
    assert gateway.redeems == [] and held == before and google.calls == [], "a refused name spent the ticket, read the vault or reached Google"
    assert no_long_lived_value(trail())


@attack("rt-43")
def test_a_typed_secret_is_handed_as_typed_and_mints_nothing(gateway, world, held, google):  # noqa: F811
    room = world.install()
    connect()
    held.clear()            # the store reads a credential back when it writes it

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200 and reply.json()["secrets"] == {"widgets-token": VALUES["widgets-token"]}
    assert google.calls == [], "a typed secret reached the vendor"
    assert held == [(ROOM_SECRET_MOUNT, "widgets-token")], "a typed secret read something other than the room mount"
    assert no_long_lived_value(reply.text)


@attack("rt-43")
def test_a_typed_entry_with_a_consents_name_does_not_stand_in_for_the_consent(gateway, world, held, google):  # noqa: F811
    """The kind is the vault's answer to one question: is this name a consent's slug. An entry the owner typed under such a
    name is not what a room is handed, and a name that is not a consent never reads a connector's credential."""
    room = world.install(secret_names=["google"])
    connect()
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, "google", {"value": "typed-under-the-consents-name"})

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200 and "typed-under-the-consents-name" not in reply.text
    assert set(json.loads(reply.json()["secrets"]["google"])) == {"access_token", "scopes", "account", "expiry"}
    assert (ROOM_SECRET_MOUNT, "google") not in held, "the typed entry was read for a name that is a consent's"

    # A name that is not a consent reads the room mount alone: a connector's credential is not reachable by guessing its path.
    guessed = world.install(secret_names=["gmail-refresh"])
    connectors.store_token("gmail-refresh", {"refresh_token": REFRESH})
    other = ask(gateway, guessed, 2)
    assert other.status_code == 404 and no_long_lived_value(other.text)


def test_a_name_nothing_holds_is_not_held_and_says_nothing_else(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["nothing-typed"])
    connect()

    reply = ask(gateway, room, 1)

    assert reply.status_code == 404 and "is not held" in reply.text and no_long_lived_value(reply.text) and google.calls == []


def test_an_optional_token_nobody_typed_is_handed_empty_and_the_room_starts(gateway, world, held, google):  # noqa: F811
    """A site login only some tasks need: the plugin starts without it, and the audit row says it was handed empty."""
    room = world.install(secret_names=["nothing-typed"], secrets=[{"name": "nothing-typed", "kind": "token", "optional": True}])

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200 and reply.json()["secrets"] == {"nothing-typed": ""}
    assert [r["outcome"].split(" (room")[0] for r in rows() if r["action"] == "room_secret"] == [
        "handed [nothing-typed: optional and not held, handed empty]"]


def test_an_optional_token_the_owner_typed_is_handed_as_typed(gateway, world, held, google):  # noqa: F811
    room = world.install(secrets=[{"name": "widgets-token", "kind": "token", "optional": True}])

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200 and reply.json()["secrets"] == {"widgets-token": VALUES["widgets-token"]}


@attack("rt-43")
def test_a_consent_nobody_connected_is_not_held_and_the_vendor_is_not_asked(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"])

    reply = ask(gateway, room, 1)

    assert reply.status_code == 404 and google.calls == []


@attack("rt-43")
def test_a_grant_below_the_floor_is_refused_with_a_reconnect_sentence_and_nothing_is_refreshed(gateway, world, held, google):  # noqa: F811
    """`gmail.readonly` is the consent's floor: a grant without it has nothing for the plugin to read, so the owner is asked again."""
    room = world.install(secret_names=["google"])
    connect(scopes=(COMPOSE, SEND, CALENDAR))

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409
    said = reply.json()["detail"]["error"]
    assert said.startswith("Reconnect google") and "`gmail.readonly`" in said and "calendar.readonly" not in said
    assert google.calls == [] and no_long_lived_value(reply.text, trail())


@attack("rt-43")
def test_a_partial_grant_at_the_floor_starts_the_room_with_the_scopes_it_holds_and_no_others(gateway, world, held, google):  # noqa: F811
    """The owner unticked draft and send on Google's screen. The room is handed a token with what was granted, and its creds file lists exactly that."""
    room = world.install(secret_names=["google"], tool_scopes={"get_me": [READONLY], "create_issue": [READONLY, SEND]})
    connect(scopes=(READONLY, CALENDAR))

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200
    handed = json.loads(reply.json()["secrets"]["google"])
    assert handed["scopes"] == [READONLY, CALENDAR] and handed["access_token"] == "ya29.minted-1"
    assert [("scope" in fields) for _, fields in google.calls] == [False], "the refresh asks for no scope, so Google answers the grant's own"
    assert no_long_lived_value(reply.text, trail())


@attack("rt-43")
def test_a_spec_that_seals_no_tool_scopes_narrows_nothing_so_a_partial_grant_is_refused_for_it_as_it_always_was(gateway, world, held, google):  # noqa: F811
    """The plugin installed before the entry sealed the scopes each tool needs offers every tool whatever is granted: a grant short of its card would leave `send_gmail_message`
    offered on a compose token, which Gmail accepts. So it is a reconnect for that spec, naming the update, and nothing is refreshed or handed."""
    room = world.install(secret_names=["google"])
    connect(scopes=(READONLY, COMPOSE, CALENDAR))

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409
    said = reply.json()["detail"]["error"]
    assert said.startswith("Reconnect google") and "`gmail.send`" in said and "update it to use a limited grant" in said
    assert google.calls == [] and no_long_lived_value(reply.text, trail())
    connect()                                                        # the whole card is the owner's again: the same room starts, every tool offered
    assert ask(gateway, room, 2).status_code == 200


@attack("rt-43")
def test_the_tools_a_partial_grant_cannot_serve_are_not_handed_to_the_room(gateway, world, held, google):  # noqa: F811
    """The room is named the tools its spec offers that the grant covers: `create_issue` needs `gmail.send`, which the owner did not grant, so the broker is told
    `get_me` alone and a call to the other is refused there. With the full grant the same room is offered both, at the owner's postures."""
    needs = {"get_me": [READONLY], "create_issue": [READONLY, SEND]}
    room = world.install(secret_names=["google"], tool_scopes=needs)
    connect(scopes=(READONLY, CALENDAR))

    partial = ask(gateway, room, 1)

    assert partial.status_code == 200 and partial.json()["tools"] == ["get_me"]
    assert json.loads(partial.json()["secrets"]["google"])["scopes"] == [READONLY, CALENDAR]
    assert "1 tool left out: create_issue" in [r["outcome"] for r in rows() if r["action"] == "room_secret"][-1]
    connect()
    assert ask(gateway, room, 2).json()["tools"] == ["get_me", "create_issue"]


@attack("rt-43")
def test_a_grant_that_covers_none_of_the_tools_the_owner_has_on_starts_nothing(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"], tool_scopes={"get_me": [SEND], "create_issue": [SEND]})
    connect(scopes=(READONLY, CALENDAR))

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409 and "none of its tools" in reply.json()["detail"]["error"]
    assert no_long_lived_value(reply.text, trail())
    # Not handed, so the pair is given back: the same start asked again is the same answer and not "already used".
    assert ask(gateway, room, 2).status_code == 409


DRIVE = "https://www.googleapis.com/auth/drive.readonly"
GOOGLE_ROW = {"name": "google", "kind": "oauth", "service": "google", "scopes": SCOPES}


@attack("rt-43")
def test_a_grant_wider_than_the_card_is_refused_with_a_reconnect_sentence_and_no_token_is_minted(gateway, world, held, google):  # noqa: F811
    """A grant made while Google carried the owner's earlier grants along holds scopes the card never showed. A room's token carries
    the card's scopes and no others, so such a grant buys the room nothing: the owner reconnects, and the new grant is the card's."""
    room = world.install(secret_names=["google"], secrets=[GOOGLE_ROW])
    connect(scopes=(*SCOPES, DRIVE))

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409
    said = reply.json()["detail"]["error"]
    assert said.startswith("Reconnect google") and "`drive.readonly`" in said and "gmail.readonly" not in said
    assert google.calls == [] and no_long_lived_value(reply.text, trail()), "a wider grant was refreshed, or a value left"
    assert [r["outcome"] for r in rows() if r["action"] == "room_secret"][-1].startswith("refused: Reconnect google")
    # Control: the owner reconnects and the grant is the card's; the same room starts, and its token holds those scopes and no others.
    connect()
    ok = ask(gateway, room, 1)
    assert ok.status_code == 200 and json.loads(ok.json()["secrets"]["google"])["scopes"] == SCOPES


@attack("rt-43")
def test_a_grant_wider_than_the_consent_is_refused_for_a_spec_that_records_no_row(gateway, world, held, google):  # noqa: F811
    """A spec with no secret rows has no card scopes to compare with; the consent's are what it was accepted against."""
    room = world.install(secret_names=["google"])
    connect(scopes=(*SCOPES, DRIVE))

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409 and "`drive.readonly`" in reply.json()["detail"]["error"] and google.calls == []


@attack("rt-43")
def test_a_row_that_names_no_scope_is_a_card_that_shows_nothing_and_its_room_is_handed_no_token(gateway, world, held, google, monkeypatch):  # noqa: F811
    """The parser refuses such a row, so this is the second wall: were one ever to reach hostd, falling back to the consent's scopes for
    it would hand the room a grant another plugin connected, all of it. Only a name with no row at all is compared with the consent."""
    room = world.install(secret_names=["google"])
    empty = dataclasses.replace(room, secrets=(Secret("google", SecretKind.OAUTH, service="google", scopes=()),))
    real = roomsecrets._derived
    monkeypatch.setattr(roomsecrets, "_derived", lambda ask: (empty, ""))
    connect()                                       # the grant another plugin's card showed: all three scopes of the consent

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409 and reply.json()["detail"]["error"].startswith("Reconnect google")
    assert google.calls == [] and no_long_lived_value(reply.text, trail()), "a grant was refreshed, or a value left, for a card that showed no scope"
    # Control: the same room with no row is compared with the consent and started.
    monkeypatch.setattr(roomsecrets, "_derived", real)
    assert ask(gateway, room, 2).status_code == 200


@attack("rt-43")
def test_the_card_and_not_the_consent_decides_what_the_rooms_token_may_carry(gateway, world, held, google):  # noqa: F811
    """A consent that grew since the card was accepted does not widen the room: its grant, equal to the card, is handed as it is."""
    room = world.install(secret_names=["google"], secrets=[{**GOOGLE_ROW, "scopes": SCOPES[:2]}])
    connect(scopes=SCOPES[:2])

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200 and json.loads(reply.json()["secrets"]["google"])["scopes"] == SCOPES[:2]


@attack("rt-43")
def test_a_grant_google_no_longer_honours_is_a_reconnect_sentence_and_not_google_words(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"])
    connect()
    google.refuses = "https://oauth2.googleapis.com/token answered 400: invalid_grant " + REFRESH

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409 and reply.json()["detail"]["error"].startswith("Reconnect google")
    assert no_long_lived_value(reply.text, trail())


# ------------------------------------------------------------------------------------------- minted by vendor ----

def test_a_consent_of_a_vendor_hostd_has_no_mint_for_is_refused_and_nothing_is_sent_to_googles_endpoint(gateway, world, held, google, tmp_path, monkeypatch):  # noqa: F811
    """The mint is the vendor's: the consent names it. Another vendor's consent is not sent to Google's token endpoint."""
    shipped = tmp_path / "shipped-consents"
    shipped.mkdir()
    (shipped / "acme.json").write_text(json.dumps({"vendor": "Acme", "name": "Acme", "scopes": ["acme.read"]}))
    monkeypatch.setattr(manifest_mod, "manifest_dir", lambda: shipped)
    monkeypatch.setattr(clients, "manifest_dir", lambda: shipped)
    room = world.install(secret_names=["acme"])
    connectors.store_token("acme", {"refresh_token": REFRESH, "scopes": ["acme.read"], "expires_at": time.time() + 3000})

    reply = ask(gateway, room, 1)

    assert reply.status_code == 501 and "Acme" in reply.text
    assert google.calls == [] and no_long_lived_value(reply.text, trail())
