"""Who holds the connector credential, and what a browser redirect is allowed to do."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hostd.routes import connectors as connectors_mod

REPO = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(autouse=True)
def _no_leftover_state():
    connectors_mod._PENDING.clear()
    yield
    connectors_mod._PENDING.clear()


#: EVERY mount hostd owns, not just the first one.
HOSTD_MOUNTS = ("CONNECTOR_MOUNT", "ACCOUNT_MOUNT", "BOX_SECRET_MOUNT")


@pytest.mark.parametrize("name", HOSTD_MOUNTS)
def test_the_mount_is_named_in_hostd_and_nowhere_in_core(name):
    """The whole custody rule, as something a machine can check."""
    from hostd import secrets as secrets_mod

    service = getattr(secrets_mod, name)
    offenders = []
    for path in list(REPO.glob("core/**/*.py")) + list(REPO.glob("gateway/**/*.go")):
        if service in path.read_text(encoding="utf-8", errors="replace"):
            offenders.append(str(path.relative_to(REPO)))
    assert not offenders, f"{offenders} names {service!r}. Custody is hostd's"


def test_nothing_core_asks_hostd_for_can_return_a_credential():
    """The other direction: core's own client has no route that could carry one back."""
    text = (REPO / "core" / "clients" / "hostd.py").read_text(encoding="utf-8")
    for word in ("refresh_token", "client_secret", "access_token"):
        assert word not in text, f'core/clients/hostd.py mentions {word}. The seam is: core asks for data'


def test_a_pasted_client_is_held_and_never_handed_back(tmp_path, monkeypatch):
    """The setup form's whole contract, both halves."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    from hostd.routes import connectors as hostd_connectors

    assert hostd_connectors.stored_client("google") is None
    hostd_connectors.put_client("google", client_id="an-id.apps.googleusercontent.com",
                                client_secret="a-secret")
    assert hostd_connectors.stored_client("google") == (
        "an-id.apps.googleusercontent.com", "a-secret")

    # BOTH HALVES OR NEITHER. A half-set pair falls through to the next tier and silently
    # mixes two projects' credentials, which fails at Google with a message about neither.
    with pytest.raises(ValueError):
        hostd_connectors.put_client("google", client_id="only-an-id", client_secret="   ")

    assert hostd_connectors.forget_client("google") is True
    assert hostd_connectors.stored_client("google") is None


def test_status_says_whether_not_what(tmp_path, monkeypatch):
    """`status()` is what core is allowed to know."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    stored = {"refresh_token": "1//super-secret-value", "access_token": "ya29.secret",
              "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
              "connected_ms": 1787000000000, "account": "someone@example.com"}

    # Drive the real function against the real store rather than a stubbed one: `status` asks the store what
    # it holds before it opens anything, and over an empty vault a stubbed `read_token` is never reached.
    connectors_mod.store_token("google", stored)
    out = connectors_mod.status("google")

    blob = json.dumps(out)
    assert "super-secret" not in blob and "ya29" not in blob
    assert out["connected"] is True
    assert out["account"] == "someone@example.com"


def test_a_ticket_this_process_did_not_mint_is_refused():
    with pytest.raises(connectors_mod.StateError):
        connectors_mod.consume_state("a-state-somebody-else-made-up")


def test_a_ticket_works_once():
    """`consume_state` pops rather than reads."""
    state = connectors_mod.mint_state("google")
    assert connectors_mod.consume_state(state).slug == "google"
    with pytest.raises(connectors_mod.StateError):
        connectors_mod.consume_state(state)


def test_a_ticket_expires():
    """Ten minutes is longer than a consent screen takes and shorter than a laptop lid
    being closed on a half-finished flow."""
    state = connectors_mod.mint_state("google", now=1_000.0)
    with pytest.raises(connectors_mod.StateError):
        connectors_mod.consume_state(state, now=1_000.0 + connectors_mod.STATE_TTL_S + 1)


def test_the_window_is_long_enough_for_a_person_to_finish_consenting():
    """The bound is a bound, not a slogan."""
    state = connectors_mod.mint_state("google", now=1_000.0)
    assert connectors_mod.consume_state(state, now=1_000.0 + 300.0).slug == "google"


def test_tickets_are_not_guessable():
    """`secrets`, not `random`."""
    minted = {connectors_mod.mint_state("google") for _ in range(200)}
    assert len(minted) == 200
    assert all(len(s) >= 32 for s in minted)


def test_pending_flows_live_only_in_memory():
    """A restart invalidates every open flow, and that is correct."""
    connectors_mod.mint_state("google")
    assert connectors_mod.pending_count() == 1
    import re

    source = (REPO / "hostd" / "routes" / "connectors.py").read_text(encoding="utf-8")
    # WORD BOUNDARIES, because `urlopen(` contains `open(`.
    for persistence in (r"\bopen\(", r"\bwrite_text\b", r"\bsqlite3\b", r"\bjson\.dump\("):
        assert not re.search(persistence, source), f'hostd/routes/connectors.py matches {persistence!r}.'


def test_the_consent_url_asks_for_exactly_the_manifest_scopes():
    """The scopes in the URL are the scopes on the card BY CONSTRUCTION."""
    manifest = json.loads(
        (REPO / "config" / "connectors" / "google.json").read_text(encoding="utf-8"))
    url = connectors_mod.authorize_url(
        client_id="cid", redirect_uri="http://127.0.0.1:8787/v1/connect/callback",
        scopes=tuple(manifest["scopes"]), state="s", code_challenge="chal")
    from urllib.parse import parse_qs, urlparse

    query = parse_qs(urlparse(url).query)
    assert query["scope"][0].split() == manifest["scopes"]
    # Offline access with a forced prompt, or Google issues a refresh token on the first
    # consent only and a reconnect silently yields an hour of access and no way to renew.
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]


def test_a_code_exchange_that_returns_no_refresh_token_is_a_failure():
    """The quiet one."""
    class _Response:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"access_token": "ya29.x", "expires_in": 3599}).encode()

    with pytest.raises(connectors_mod.CredentialError, match="no refresh token"):
        connectors_mod.exchange_code(
            code="c", client_id="i", client_secret="s",
            redirect_uri="http://127.0.0.1:8787/v1/connect/callback",
            code_verifier="v", opener=lambda *a, **k: _Response())


def test_a_credential_stored_before_this_shipped_learns_its_account_on_the_next_refresh(
        monkeypatch):
    """The exchange writes `account` now, but it is the ONLY write that ever fills it."""
    stored: dict = {}
    pre_slot_bundle = {"refresh_token": "1//r", "access_token": "stale", "expires_at": 0,
                       "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                       "connected_ms": 1787000000000}
    # No "account" key at all — the exact shape every bundle stored before this slot has.

    monkeypatch.setattr(connectors_mod, "read_token",
                        lambda slug: stored.get(slug, pre_slot_bundle))
    monkeypatch.setattr(connectors_mod, "store_token",
                        lambda slug, payload: stored.update({slug: payload}))
    monkeypatch.setattr(connectors_mod, "_post_form", lambda url, fields, opener=None: {
        "access_token": "ya29.fresh", "expires_in": 3599})
    probed: list[str] = []

    def _fake_api_get(slug, path, *, token):
        assert path == "/gmail/v1/users/me/profile"
        probed.append(token)
        return {"emailAddress": "owner@example.test"}

    monkeypatch.setattr(connectors_mod, "api_get", _fake_api_get)

    first = connectors_mod.access_token("google", client_id="i", client_secret="s")
    assert first == "ya29.fresh"
    assert connectors_mod.read_token("google")["account"] == "owner@example.test"

    # SECOND CALL, on the now-filled and now-fresh bundle `store_token` just wrote: must not
    # probe a second time.
    second = connectors_mod.access_token("google", client_id="i", client_secret="s")
    assert second == "ya29.fresh"
    assert probed == ["ya29.fresh"], "a bundle that already had an account was probed again"


def test_the_credential_never_passes_through_a_shell():
    """SUCCESSOR to `test_the_secret_goes_on_stdin_and_never_into_argv`."""
    for rel in ("routes/connectors.py", "secrets.py"):
        source = (REPO / "hostd" / rel).read_text(encoding="utf-8")
        code = source.split('"""', 2)[-1]        # past the module docstring
        assert "subprocess" not in code, f'hostd/{rel} runs a subprocess in the custody path.'


# Two drove the operating system's own keyring directly — that a 190-byte bundle survives where
# `security(1)`'s prompt truncated at 128, and that a reconnect overwrites rather than refusing — and the
# third proved that importing that backend was not itself a macOS-only act.


def test_a_store_that_did_not_stick_is_a_failure_not_a_success(tmp_path, monkeypatch):
    """The read-back."""
    from core.security import vault as vault_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(vault_mod.LocalEncryptedStore, "put",
                        lambda self, mount, path, data: {"version": 1})
    with pytest.raises(connectors_mod.CredentialError, match="did not keep"):
        connectors_mod.store_token("nowhere-at-all", {"refresh_token": "x"})


# Custody is this product's own encrypted store, so all three surfaces that tell a person where their refresh
# token goes must not name the operating system's keyring: the
# manifest's `custody` and `disconnect` fields, the page hostd shows at the end of the flow, and the setup
# card's closing paragraph.

@pytest.fixture()
def owner_facing_custody(monkeypatch):
    """The three texts, exactly as a person reads them."""
    from fastapi.testclient import TestClient

    from core.cli import connect as connect_mod
    from core.plugins.connectors import manifest as manifest_mod
    from hostd.server import create_app

    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(connectors_mod, "exchange_code", lambda **kw: {
        "refresh_token": "1//r", "access_token": "ya29.a", "expires_in": 3599,
        "scope": "https://www.googleapis.com/auth/gmail.readonly"})
    monkeypatch.setattr(connectors_mod, "store_token", lambda slug, payload: None)
    # The callback probes the account after a successful exchange — stubbed so this prose
    # check never reaches the real Google API.
    monkeypatch.setattr(connectors_mod, "api_get",
                        lambda slug, path, *, token: {"emailAddress": "owner@example.test"})

    with TestClient(create_app(token="custody-prose-bearer")) as client:
        state = connectors_mod.mint_state("google",
                                          redirect_uri="http://testserver/v1/connect/callback")
        page = client.get("/v1/connect/callback", params={"code": "c", "state": state}).text

    raw = manifest_mod.load("google").raw
    custody = raw["custody"]
    return {
        "the consent manifest": "\n".join(
            (custody if isinstance(custody, list) else [custody]) + [raw["disconnect"]]),
        "hostd's consent page": page,
        "the setup card": connect_mod.setup_card(),
    }


#: Phrases that name the operating system's keyring as the CUSTODIAN.
_WRONG_CUSTODIAN = (
    "Keychain",
    "keychain",
    "Credential Manager",
)


@pytest.mark.parametrize("surface", ["the consent manifest", "hostd's consent page",
                                     "the setup card"])
def test_no_owner_facing_surface_says_the_operating_system_holds_the_token(
        owner_facing_custody, surface):
    text = owner_facing_custody[surface]
    for phrase in _WRONG_CUSTODIAN:
        assert phrase not in text, f'{surface} still tells the owner their refresh token is in {phrase!r}.'


@pytest.mark.parametrize("surface", ["the consent manifest", "hostd's consent page",
                                     "the setup card"])
def test_every_owner_facing_surface_names_the_store_that_actually_holds_it(
        owner_facing_custody, surface):
    """The other half, and the reason the test above is not enough on its own."""
    text = owner_facing_custody[surface]
    assert "encrypted store" in text, f'{surface} no longer says where the refresh token goes at all.'


# Connector tokens and provider keys are both behind hostd.


def test_core_never_seals_a_provider_key_itself():
    """THE WRITE, FOUND BY SHAPE RATHER THAN BY REVIEW."""
    import re
    from pathlib import Path

    from core.security.admission import PROVIDER_MOUNT

    root = Path(__file__).resolve().parents[2] / "core"
    # `put(` or `delete(` on a store, anywhere in the same statement as the mount's name.
    offenders = []
    for path in sorted(root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"^.*LocalEncryptedStore\(.*$", text, re.M):
            line = match.group(0)
            # The statement often wraps; take the line and the one after it.
            start = text[:match.start()].count("\n")
            window = "\n".join(text.splitlines()[start:start + 3])
            if ("PROVIDER_MOUNT" in window or f'"{PROVIDER_MOUNT}"' in window) and (
                    ".put(" in window or ".delete(" in window):
                offenders.append(f"{path.relative_to(root.parent)}: {line.strip()}")

    assert not offenders, (
        "core sealed a provider key into the store instead of handing it to the process "
        "that holds the secrets volume — use `hostd_client.provider_key_put`:\n  "
        + "\n  ".join(offenders))


def test_the_courier_carries_the_key_one_way_only():
    """hostd has no route that reads a provider key back out."""
    from fastapi.testclient import TestClient

    from hostd import server as hostd_server

    token = "one-way-test-token"
    client = TestClient(hostd_server.create_app(token))
    auth = {"Authorization": f"Bearer {token}"}

    # Distinctive on purpose: every "did this leak" assertion below greps for THIS string,
    # so a leak shows up as itself rather than as a diff nobody reads.
    secret = "sk-ThisProviderKeyMustNeverComeBackOutAgain-ZZZ"

    stored = client.put("/v1/providers/acme/key", json={"key": secret}, headers=auth)
    assert stored.status_code == 200
    assert stored.json()["stored"] is True
    assert secret not in stored.text, "the store confirmation echoed the key back"

    listed = client.get("/v1/providers", headers=auth)
    assert listed.json()["providers"]["acme"]["enrolled"] is True
    assert secret not in listed.text, "the census carried the value"

    # There is no reading route, and this is the assertion that keeps it that way.
    schema = client.app.openapi()["paths"]
    assert "/v1/providers/{slug}/key" in schema
    for path, methods in schema.items():
        if path.endswith("/key"):
            assert "get" not in methods, f"{path} gained a GET — that is a read of a credential"


def test_the_credentials_process_answers_liveness_without_a_bearer(monkeypatch):
    """The one unauthenticated route, and the reason it exists."""
    from fastapi.testclient import TestClient

    from hostd import server as hostd_server

    # THE SENTINEL ANSWERS AND SAYS NO to a pass it is asked about: one it cannot be asked about is the 503 of `tests/hostd/test_guard_down.py`.
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (False, "", "", "", None))
    client = TestClient(hostd_server.create_app("some-token"))

    alive = client.get("/healthz")
    assert alive.status_code == 200 and alive.json() == {"status": "ok"}

    # Everything else still refuses.
    assert client.get("/v1/providers").status_code == 401
    assert client.put("/v1/providers/acme/key", json={"key": "x"}).status_code == 401
    assert client.request("DELETE", "/v1/providers/acme/key").status_code == 401
