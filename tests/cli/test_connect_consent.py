"""The consent card is the manifest, and the conservation runs in both directions."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pytest

from core.plugins import connectors as connectors_mod
from core.cli.connect import _render_card

REPO = Path(__file__).resolve().parent.parent.parent
# EVERY CONSENT, which is what asks the owner to agree to something: `config/connectors/` holds the consent manifests and nothing
# else (`tests/repo/test_no_plugin_manifests.py`). The Google Workspace consent's own tests are `tests/connectors/test_google_consent.py`.
SLUGS = [p.stem for p in sorted((REPO / "config" / "connectors").glob("*.json"))]


@pytest.mark.parametrize("slug", SLUGS)
def test_every_scope_the_manifest_asks_for_is_on_the_card(slug):
    manifest = connectors_mod.load(slug)
    card = _render_card(manifest)
    for scope in manifest.scopes:
        assert scope in card, f'{slug} asks for {scope} and the consent card does not say so.'


@pytest.mark.parametrize("slug", SLUGS)
def test_every_host_it_talks_to_is_on_the_card(slug):
    manifest = connectors_mod.load(slug)
    card = _render_card(manifest)
    for host in manifest.egress_hosts:
        assert host in card, f"{slug} reaches {host} without saying so on the card"


@pytest.mark.parametrize("slug", SLUGS)
def test_every_prose_field_reaches_the_card_whole(slug):
    """A manifest gains a widening trigger; the card is not touched."""
    raw = connectors_mod.load(slug).raw
    card = _render_card(connectors_mod.load(slug))
    fields = ["scope_means", "disconnect"]
    for field in fields:
        assert str(raw[field]) in card, f"{slug}: `{field}` never reaches the card"
    for line in raw["widening_triggers"]:
        assert line in card, f'{slug}: a widening trigger is on disk and not on the card.'
    for line in raw["custody"]:
        assert line in card, f"{slug}: a custody claim is on disk and not on the card"


@pytest.mark.parametrize("slug", SLUGS)
def test_the_card_invents_nothing(slug):
    """Every non-label line of the card has to appear in the manifest's own text."""
    raw = connectors_mod.load(slug).raw
    # `ensure_ascii=False`, or every em dash in the manifest becomes `\u2014` and the
    # comparison fails on punctuation while reporting an invented sentence.
    blob = json.dumps(raw, ensure_ascii=False)
    labels = {
        "what it may do", "where it talks to",
        "who holds the credential", "what would need asking again", "disconnecting",
    }
    for line in _render_card(connectors_mod.load(slug)).splitlines():
        text = line.strip()
        if not text or text in labels:
            continue
        if text.startswith("CONNECT "):
            continue        # composed from manifest values, checked by the tests above
        assert text in blob, f'the {slug} card says {text!r}, which appears nowhere in the manifest.'


def test_a_manifest_missing_a_field_refuses_rather_than_rendering_a_blank(tmp_path,
                                                                          monkeypatch):
    """A card with an empty space where the scopes go reads as 'nothing to worry about'."""
    directory = tmp_path / "connectors"
    directory.mkdir()
    (directory / "half.json").write_text(json.dumps({"vendor": "X", "name": "Half"}))
    monkeypatch.setattr(connectors_mod.manifest, "manifest_dir", lambda: directory)
    with pytest.raises(connectors_mod.ManifestError, match="missing"):
        connectors_mod.load("half")


def test_a_manifest_with_no_sync_fields_is_a_whole_consent(tmp_path, monkeypatch):
    """The sync's fields (a landing namespace, a cloud posture, a cadence) are not required of a consent: the card has no place for them."""
    directory = tmp_path / "connectors"
    directory.mkdir()
    real = json.loads((REPO / "config" / "connectors" / "google.json").read_text())
    for gone in ("landing_namespace", "cloud", "cadence"):
        assert gone not in real
    (directory / "whole.json").write_text(json.dumps(real))
    monkeypatch.setattr(connectors_mod.manifest, "manifest_dir", lambda: directory)
    assert connectors_mod.load("whole").name == real["name"]


@pytest.mark.parametrize("slug", SLUGS)
def test_the_scopes_hostd_requests_are_the_scopes_the_card_shows(slug, monkeypatch):
    """TWO READERS, ONE FILE — asserted rather than assumed."""
    monkeypatch.setenv(f"OPENASSIST_{slug.upper()}_CLIENT_ID", "cid")
    monkeypatch.setenv(f"OPENASSIST_{slug.upper()}_CLIENT_SECRET", "sec")
    from hostd import server as hostd_server

    requested = tuple(hostd_server._oauth_client(slug)["scopes"])
    assert requested == connectors_mod.load(slug).scopes, (
        f"hostd asks Google for {requested} and the {slug} card shows "
        f"{connectors_mod.load(slug).scopes}.")


def test_hostd_being_down_and_hostd_saying_no_are_different_answers(monkeypatch):
    """The connect flow gives different advice for each, so the client has to tell them apart."""
    import urllib.error

    from core.clients import hostd as hostd_client

    monkeypatch.setattr(hostd_client, "_token", lambda: "t-not-a-real-secret")

    def _unreachable(*a, **k):
        raise urllib.error.URLError("connection refused")

    def _refused(*a, **k):
        raise urllib.error.HTTPError("u", 503, "no client", {},   # type: ignore[arg-type]
                                     __import__("io").BytesIO(b'{"error":"no_oauth_client"}'))

    with pytest.raises(hostd_client.HostdUnavailable, match="vault service"):
        hostd_client.fetch_json("/v1/connect/status", opener=_unreachable)
    with pytest.raises(hostd_client.HostdRefused, match="no_oauth_client"):
        hostd_client.fetch_json("/v1/connect/status", opener=_refused)


def test_the_manifest_directory_is_the_one_the_rest_of_the_tree_uses():
    """A loader that resolved to its own repo root would find no connectors and say so calmly."""
    from core import datadir
    from core.plugins.connectors import manifest as manifest_mod

    assert manifest_mod.manifest_dir() == datadir.checkout_root() / "config" / "connectors"
    assert (manifest_mod.manifest_dir() / "google.json").is_file()


# Driven end to end, everything short of the Google console itself.


def test_the_setup_card_names_the_uri_this_machine_will_actually_send(monkeypatch):
    """A registered redirect URI has to match byte for byte."""
    from core.cli import connect as connect_mod

    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", "http://127.0.0.1:9999")
    # THROUGH `setup_card()`, never `SETUP.format(...)` here.
    card = connect_mod.setup_card()
    assert "http://127.0.0.1:9999/v1/connect/callback" in card, 'the card is still printing a hardcoded address'
    assert "8787" not in card, "a literal default survived into the computed card"


def test_the_setup_card_tells_the_truth_about_where_the_values_go():
    """Step 6 used to say "its launchd plist, or the shell you start it from"."""
    from core.cli import connect as connect_mod

    card = connect_mod.setup_card()
    assert "shell you start it from" not in card, (
        "the card is back to instructing an export that a launchd daemon will never see")
    assert "export " not in card
    assert connect_mod._env_file() in card, 'the card should print the actual .env path'
    assert "openassist hostd" in card, 'putting the values in .env is not enough'


#: One `openassist ...` command per LINE, unlike `test_finding_hints_are_runnable.py`'s hints — those are one-
#: liner strings with trailing prose on the same line, so that pin's regex stops at the first
#: comma/paren/full-stop.
_COMMAND_LINE = re.compile(r"\bopenassist\s+(.+)$")


def test_every_command_the_setup_card_tells_the_owner_to_type_actually_parses():
    """The class of bug this pins: a setup card naming a command that does not parse."""
    from core.cli import connect as connect_mod
    from core.cli.parser import build_parser

    card = connect_mod.setup_card()
    commands = [m.group(1).rstrip(".,;:")
               for line in card.splitlines()
               for m in (_COMMAND_LINE.search(line.strip()),) if m]
    assert len(commands) >= 2, 'expected at least the install and the connect command'

    parser = build_parser()
    for argv_str in commands:
        argv = argv_str.split()
        try:
            parser.parse_args(argv)
        except SystemExit:
            raise AssertionError(
                f"the setup card tells the owner to run `openassist {' '.join(argv)}`, which "
                f"argparse rejects — the card is instructing an impossible command at the "
                f"exact moment a failure is least welcome") from None


def test_no_terminal_means_nobody_agreed(monkeypatch, capsys):
    """The one prompt in this product where a person agrees on a third party's behalf-of."""
    import builtins

    from core.cli import connect as connect_mod

    monkeypatch.setattr(builtins, "input",
                        lambda *a: (_ for _ in ()).throw(EOFError("no tty")))
    code = connect_mod._cmd_connect(argparse.Namespace(
        slug="google", setup=False, disconnect=False, json=False, yes=False))
    assert code == 1, "a prompt nobody could answer must not read as consent"
    assert "Nothing was connected" in capsys.readouterr().out


def test_the_flow_says_the_link_is_good_for_minutes_and_works_once(monkeypatch, capsys):
    """The terminal prints the authorisation link and how long it lives. It says nothing of a first sync: there is none to run."""
    from core.cli import connect as connect_mod
    from core.plugins.connectors import consent

    monkeypatch.setattr(consent, "begin", lambda slug, **kw: consent.Began("https://accounts.example/consent?x=1", 600))
    code = connect_mod._cmd_connect(argparse.Namespace(
        slug="google", setup=False, disconnect=False, json=False, yes=True))
    said = capsys.readouterr().out
    assert code == 0 and "https://accounts.example/consent?x=1" in said and "10 minutes" in said
    assert "--sync" not in said


@pytest.mark.parametrize("slug", SLUGS)
def test_the_host_its_data_comes_from_is_one_it_declared(slug):
    """`api_host` names where the reads go, and the card shows `egress_hosts`."""
    manifest = connectors_mod.load(slug)
    assert manifest.api_host in manifest.egress_hosts, (
        f"{slug} reads its data from {manifest.api_host}, which is not one of the hosts "
        f"the consent card shows: {manifest.egress_hosts}")


@pytest.mark.parametrize("slug", SLUGS)
def test_hostd_reads_from_the_host_the_manifest_names(slug):
    """THE PAIR THAT MUST NOT DRIFT, and it spans the credential boundary."""
    from hostd.routes import connectors as hostd_connectors

    manifest = connectors_mod.load(slug)
    declared = f"https://{manifest.api_host}"
    assert hostd_connectors.API_HOSTS[slug] == declared, f'{slug}'


@pytest.mark.parametrize("slug", SLUGS)
def test_every_host_a_connector_reaches_is_on_the_machines_allowlist(slug):
    """`egress_allowlist` is meant to be the COMPLETE statement of what leaves this box."""
    policy = json.loads((REPO / "config" / "policy.json").read_text(encoding="utf-8"))
    allowlist = policy["egress_allowlist"]
    may_receive = policy["model_provider_hosts"]

    manifest = connectors_mod.load(slug)
    for host in manifest.egress_hosts:
        assert host in allowlist, f"{slug} reaches {host} and the machine's allowlist does not admit it."
        assert host not in may_receive, f'{host} is on the SEND list. A connector reads'
