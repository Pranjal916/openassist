"""A scope has one spelling: the consent manifest's (`config/connectors/<name>.json`, a URL for Google)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from core.plugins.connectors import manifest
from core.plugins.adapters import checked
from core.plugins.domain.block import Listed
from core.plugins.domain.block import CheckedEntry, parse_entry
from core.plugins.domain.secret import SecretKind
from tests.plugins import widgets
from tests.plugins.catalog import lay

CONFIG = Path(__file__).resolve().parents[2] / "config" / "connectors"
API = "https://www.googleapis.com/auth/"


def consent_scopes(name: str) -> list[str]:
    """What the manifest says, read from the file here and not by the code under test."""
    try:
        return json.loads((CONFIG / f"{name}.json").read_text(encoding="utf-8"))["scopes"]
    except (OSError, ValueError, KeyError):
        return []


def apart_from_their_consents(entry: CheckedEntry) -> list[str]:
    """One line for each `oauth` secret of the entry whose scopes are not exactly its consent's, saying which differ."""
    found = []
    for server in entry.block.servers:
        for secret in server.secrets:
            if secret.kind is not SecretKind.OAUTH:
                continue
            consent = consent_scopes(secret.name)
            assert tuple(consent) == manifest.consent_scopes(secret.name), "the product and this test read one manifest"
            if not consent:
                found.append(f"{entry.name}/{secret.name}: no consent manifest of that name")
            elif sorted(secret.scopes) != sorted(consent):
                only_row, only_consent = sorted(set(secret.scopes) - set(consent)), sorted(set(consent) - set(secret.scopes))
                found.append(f"{entry.name}/{secret.name}: not in the consent {only_row}, not in the entry {only_consent}")
    return found


def apart(listed: Mapping[str, Listed]) -> list[str]:
    return [line for item in listed.values() for line in apart_from_their_consents(item.entry)]


def workspace(*scopes: str, name: str = "google") -> CheckedEntry:
    """An entry shaped as `docs/specs/plugins.md` describes google-workspace: one server, the two API hosts, one `oauth` secret."""
    raw = widgets.entry_dict("google-workspace")
    server = raw["block"]["servers"]["widgets"]
    server["hosts"] = ["gmail.googleapis.com", "www.googleapis.com"]
    server["secrets"] = [{"name": name, "kind": "oauth", "service": "google", "scopes": list(scopes)}]
    return parse_entry(raw)


def test_every_checked_entry_spells_its_oauth_scopes_exactly_as_its_consent_does():
    assert apart(checked.load()) == []


def test_google_workspace_asks_for_gmail_send_because_its_send_tool_fails_without_it():
    """An approved `send_gmail_message` runs with the grant's scopes."""
    send = API + "gmail.send"
    entry = checked.load()["google-workspace"].entry
    row = [scope for server in entry.block.servers for secret in server.secrets for scope in secret.scopes]
    assert send in row and send in consent_scopes("google")


def test_the_check_bites_on_a_planted_mismatch(tmp_path):
    shown = [API + "gmail.readonly", API + "gmail.compose", API + "gmail.send", API + "calendar.readonly"]
    assert consent_scopes("google") == shown, "the four the owner is shown"
    assert apart_from_their_consents(workspace(*shown)) == []
    assert apart_from_their_consents(workspace(*shown[::-1])) == [], "order is not spelling"
    assert apart_from_their_consents(workspace(*(s.rsplit("/", 1)[-1] for s in shown))), "the short spelling is another scope"
    assert apart_from_their_consents(workspace(*shown, API + "drive.readonly")), "a scope the card never showed"
    assert apart_from_their_consents(workspace(*shown[:2])), "a card that promises less than the grant"
    assert apart_from_their_consents(workspace(*shown, name="no-such-consent")), "an oauth secret with no consent"
    # and through the loader the product reads the list with
    raw = widgets.entry_dict("google-workspace")
    raw["block"]["servers"]["widgets"]["secrets"] = [{"name": "google", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly"]}]
    assert apart(checked.load(lay(tmp_path / "checked", raw)))
