"""Which OAuth client a connector signs in with, and where it came from."""

from __future__ import annotations

import json

import pytest

from core.plugins.connectors import clients as mod
from tests.doubles import google_consents


def test_a_checkout_that_ships_no_client_resolves_to_nothing_rather_than_failing():
    """Empty is the normal state of a build nobody has published."""
    got = mod.resolve("google", {})
    assert not got
    assert got.id == "" and got.secret == "" and got.source == ""


def test_the_per_connector_pair_wins_over_everything(tmp_path, monkeypatch):
    google_consents(tmp_path, monkeypatch, "drive")
    got = mod.resolve("drive", {
        "OPENASSIST_DRIVE_CLIENT_ID": "mine.apps.googleusercontent.com",
        "OPENASSIST_DRIVE_CLIENT_SECRET": "mine-secret",
        "OPENASSIST_GOOGLE_CLIENT_ID": "vendor.apps.googleusercontent.com",
        "OPENASSIST_GOOGLE_CLIENT_SECRET": "vendor-secret",
    })
    assert got.id == "mine.apps.googleusercontent.com"
    assert got.source == "env:OPENASSIST_DRIVE_CLIENT_ID"


def test_the_vendor_pair_serves_a_connector_that_has_no_pair_of_its_own(tmp_path, monkeypatch):
    """CX2's reason, still load-bearing."""
    google_consents(tmp_path, monkeypatch, "drive")
    env = {"OPENASSIST_GOOGLE_CLIENT_ID": "v.apps.googleusercontent.com",
           "OPENASSIST_GOOGLE_CLIENT_SECRET": "v-secret"}
    for slug in ("google", "drive"):
        assert mod.resolve(slug, env).id == "v.apps.googleusercontent.com", slug


def test_a_consent_with_no_vendor_has_no_siblings_and_a_blank_vendor_matches_no_other(tmp_path, monkeypatch):
    """A blank vendor must never match another blank one, or two unrelated manifests would warn about each other."""
    directory = google_consents(tmp_path, monkeypatch, "blank-a", "blank-b")
    for slug in ("blank-a", "blank-b"):
        raw = json.loads((directory / f"{slug}.json").read_text(encoding="utf-8"))
        (directory / f"{slug}.json").write_text(json.dumps({**raw, "vendor": ""}), encoding="utf-8")

    assert mod.siblings_of("blank-a") == () and mod.siblings_of("blank-b") == ()
    assert mod.siblings_of("nope") == ()
    assert mod.siblings_of("google") == ()


@pytest.mark.parametrize("half", ["OPENASSIST_GOOGLE_CLIENT_ID", "OPENASSIST_GOOGLE_CLIENT_SECRET"])
def test_half_a_pair_is_not_a_client_and_does_not_fall_through_wearing_the_other_half(half):
    """Mixing an id from one project with a secret from another fails at Google with a message about neither."""
    assert not mod.resolve("google", {half: "only-one-half"})


def test_the_shipped_tier_answers_when_the_environment_does_not(tmp_path, monkeypatch):
    """The tier itself, driven with a real file rather than asserted about an empty one."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "oauth-clients.json").write_text(json.dumps({
        "clients": {"google": {"client_id": "shipped.apps.googleusercontent.com",
                               "client_secret": "shipped-secret"}}}), encoding="utf-8")
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "config")

    got = mod.resolve("google", {})
    assert got.id == "shipped.apps.googleusercontent.com"
    assert got.source == "shipped:google", 'a machine should be able to say WHICH tier answered'


def test_bring_your_own_still_beats_the_shipped_client(tmp_path, monkeypatch):
    """**THE PROMISE THE THIRD TIER IS ONLY SAFE BECAUSE OF.** A machine that works today because its owner
    registered their own project must keep using that project after this build lands."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "oauth-clients.json").write_text(json.dumps({
        "clients": {"google": {"client_id": "shipped.apps.googleusercontent.com",
                               "client_secret": "shipped-secret"}}}), encoding="utf-8")
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "config")

    got = mod.resolve("google", {"OPENASSIST_GOOGLE_CLIENT_ID": "his.apps.googleusercontent.com",
                                "OPENASSIST_GOOGLE_CLIENT_SECRET": "his-secret"})
    assert got.id == "his.apps.googleusercontent.com"


def test_a_half_filled_shipped_entry_is_not_a_client(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "oauth-clients.json").write_text(json.dumps({
        "clients": {"google": {"client_id": "shipped.apps.googleusercontent.com",
                               "client_secret": ""}}}), encoding="utf-8")
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "config")
    assert not mod.resolve("google", {})


def test_a_missing_or_broken_file_is_a_build_that_ships_no_client(tmp_path, monkeypatch):
    """It degrades to the setup card rather than to a stack trace at the moment a person presses Connect."""
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "nothing-here")
    assert not mod.resolve("google", {})

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "oauth-clients.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "config")
    assert not mod.resolve("google", {})


def test_the_committed_file_holds_a_publisher_identity_and_nothing_that_spends_money():
    """THE LIMIT, pinned in the direction that costs something."""
    from pathlib import Path

    from core import version as version_mod

    raw = json.loads(
        (Path(version_mod.REPO) / "config" / "oauth-clients.json").read_text(encoding="utf-8"))
    for vendor, entry in (raw.get("clients") or {}).items():
        assert set(entry) <= {"client_id", "client_secret", "publisher", "$note"}, f'{vendor} grew a field'


def test_the_card_and_the_refusal_name_the_same_variable(tmp_path, monkeypatch):
    """**THE DRIFT THIS MODULE EXISTS TO END, driven through both real producers.**"""
    from core.plugins.connectors.setup import setup_card

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "no-such-config")

    id_name, secret_name = mod.recommended("google")
    card = setup_card("google")
    assert id_name in card and secret_name in card, (
        f"the card does not name {id_name}, which is what a refusal tells you to set")

    # hostd's own hint, composed by the real function rather than by a stub.
    import hostd.server as server_mod

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as raised:
        server_mod._oauth_client("google")
    hint = raised.value.detail["hint"]
    assert id_name in hint and secret_name in hint, (
        f"hostd's refusal names something other than {id_name}, which the card prints — "
        f"two instructions for one machine, and following either happens to work, which is "
        f"why this drifted for as long as it did")


def test_hostd_actually_reaches_the_shipped_tier(tmp_path, monkeypatch):
    """**THE WIRE, not the callee.** Everything above drives `resolve` directly."""
    import hostd.server as server_mod

    for id_name, secret_name in mod.env_names("google"):
        monkeypatch.delenv(id_name, raising=False)
        monkeypatch.delenv(secret_name, raising=False)

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "oauth-clients.json").write_text(json.dumps({
        "clients": {"google": {"client_id": "shipped.apps.googleusercontent.com",
                               "client_secret": "shipped-secret"}}}), encoding="utf-8")
    monkeypatch.setattr(mod, "_config_dir", lambda: tmp_path / "config")

    got = server_mod._oauth_client("google")
    assert got["client_id"] == "shipped.apps.googleusercontent.com", (
        "hostd refused a connector this build ships a client for — the tier exists and the "
        "process that signs people in does not reach it")
    assert got["scopes"], "the scopes still come from the manifest, never from this file"


def test_the_setup_card_stopped_telling_people_to_do_an_impossible_thing():
    """A Desktop-app client has NO redirect-URI field in the console."""
    from core.plugins.connectors.setup import setup_card

    card = setup_card("google")
    assert "Add this redirect URI exactly" not in card
    assert "Desktop app" in card
    assert "NO redirect-URI field" in card, 'the impossible step was deleted without saying why it was there'


