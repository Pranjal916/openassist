"""`GET /api/v1/vault/audit` relays hostd's access log with the chain's verdict and the external anchor's state."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import vault as vault_api
from core.clients import hostd as hostd_mod
from tests.doubles import fresh_db
from core.security import audit as audit_mod
from core.security import ledger_anchor, vault_anchor, vault_audit

TOKEN = "vault-audit-api-test-token"
KEY = "sk-A-VALUE-THAT-MUST-NEVER-REACH-THE-PAGE"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def _auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def _log(client, query: str = "") -> dict:
    answer = client.get(f"/api/v1/vault/audit{query}", headers=_auth())
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_screen_gets_rows_and_a_verified_chain_and_no_value(client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    hostd_mod.vault_entries()
    answer = client.get("/api/v1/vault/audit", headers=_auth())

    assert answer.status_code == 200, answer.text
    assert KEY not in answer.text
    got = answer.json()
    assert got["chain"]["state"] == "verified" and got["chain"]["break_at"] is None
    assert got["chain"]["rows"] == len(got["rows"]) >= 2
    assert {r["action"] for r in got["rows"]} >= {"put", "list"}
    assert all(r["linked"] and r["actor"] and r["why"] for r in got["rows"])


def test_a_credentials_own_rows_are_what_its_audit_button_asks_for(client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    hostd_mod.provider_key_put("other", KEY)
    mine = _log(client, "?name=custom&kind=api_key")
    assert mine["name"] == "custom" and mine["rows"]
    assert {r["path"] for r in mine["rows"]} == {"providers/custom"}
    assert _log(client, "?name=never-used")["rows"] == [], "a credential never used has no rows, not an error"


def test_the_row_count_is_the_policy_bound_not_a_number_in_the_route(client, credentials_process, monkeypatch):
    for n in range(5):
        hostd_mod.provider_key_put(f"k{n}", KEY)
    monkeypatch.setattr(vault_api, "AUDIT_ROWS", 3)
    got = _log(client)
    assert len(got["rows"]) == 3 and got["chain"]["rows"] >= 5


def test_a_doctored_log_reads_broken_and_names_the_line_and_the_untouched_one_does_not(client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    hostd_mod.vault_entries()
    assert _log(client)["chain"]["state"] == "verified", "control"

    path = vault_audit.audit_path()
    lines = path.read_text().splitlines()
    edited = json.loads(lines[1])
    edited["path"] = "somewhere-else"
    lines[1] = json.dumps(edited)
    path.write_text("\n".join(lines) + "\n")

    got = _log(client)
    assert got["chain"]["state"] == "broken" and got["chain"]["break_at"] == 3
    oldest_first = got["rows"][::-1]
    assert oldest_first[0]["linked"], "control: the row before the edited one still reads linked"
    assert not oldest_first[1]["linked"], "the edited row is not confirmed by its successor"
    assert not any(r["linked"] for r in oldest_first[1:]), "nothing at or after the edit can be vouched for"


def test_an_anchor_nobody_filed_is_unanchored_not_broken_and_a_filed_one_is_anchored(
        client, credentials_process, tmp_path):
    hostd_mod.provider_key_put("custom", KEY)
    first = _log(client)["chain"]
    assert (first["state"], first["anchor"]) == ("verified", "unanchored")

    anchors: dict = {}
    vault_anchor.fold(anchors, fetch=lambda at, *, timeout: hostd_mod.vault_trail(at))
    ledger_anchor.write_anchors(audit_mod.audit_dir(), anchors)
    filed = _log(client)["chain"]
    assert (filed["state"], filed["anchor"], filed["findings"]) == ("verified", "anchored", [])


def test_an_anchor_that_caught_a_cut_tail_makes_the_chain_broken_in_words(client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    anchors: dict = {}
    vault_anchor.fold(anchors, fetch=lambda at, *, timeout: hostd_mod.vault_trail(at))
    ledger_anchor.stamp(anchors, Path(vault_anchor.KEY), 1, "h", break_at=1, break_kind="truncated")
    ledger_anchor.write_anchors(audit_mod.audit_dir(), anchors)

    chain = _log(client)["chain"]
    assert chain["state"] == "broken" and chain["anchor"] == "broken"
    assert any("truncated" in f for f in chain["findings"])


def test_a_log_that_cannot_be_read_reaches_the_page_as_a_503_not_an_empty_verified_log(
        client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    path = vault_audit.audit_path()
    assert _log(client)["chain"]["rows"] >= 1, "control: the same log, readable"
    path.chmod(0)
    if os.geteuid() == 0:
        path.chmod(0o600)
        pytest.skip("root reads a chmod 000 file")
    try:
        refused = client.get("/api/v1/vault/audit", headers=_auth())
        assert refused.status_code == 503 and "vault-audit-unavailable" in refused.text, refused.text
    finally:
        path.chmod(0o600)


def test_a_vault_that_cannot_be_reached_is_an_error_not_an_empty_log(client, monkeypatch):
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "a-bearer-for-a-hostd-nobody-runs")
    refused = client.get("/api/v1/vault/audit", headers=_auth())
    assert refused.status_code == 503 and "hostd_unreachable" in refused.text


@pytest.mark.anonymous
def test_it_wants_the_owners_bearer(client, credentials_process):
    assert client.get("/api/v1/vault/audit", headers=_auth()).status_code == 200, "control"
    assert client.get("/api/v1/vault/audit").status_code == 401, "the autouse bearer must not mask this"


def test_a_blank_line_after_the_edited_row_still_reads_unlinked_and_a_blank_in_a_clean_log_reads_linked(
    client, credentials_process,
):
    hostd_mod.provider_key_put("custom", KEY)
    hostd_mod.vault_entries()
    path = vault_audit.audit_path()
    clean = path.read_text().splitlines()
    path.write_text("\n".join([clean[0], "", *clean[1:]]) + "\n")
    got = _log(client)
    assert got["chain"]["state"] == "verified" and all(r["linked"] for r in got["rows"]), "control"

    lines = clean[:]
    edited = json.loads(lines[1])
    edited["path"] = "somewhere-else"
    lines[1] = json.dumps(edited)
    lines.insert(2, "")
    path.write_text("\n".join(lines) + "\n")
    got = _log(client)
    assert got["chain"]["state"] == "broken" and got["chain"]["break_at"] == 4
    oldest_first = got["rows"][::-1]
    assert oldest_first[0]["linked"], "control: the row before the edited one reads linked"
    assert not any(r["linked"] for r in oldest_first[1:])


def _fold_and_file():
    anchors: dict = {}
    vault_anchor.fold(anchors, fetch=lambda at, *, timeout: hostd_mod.vault_trail(at))
    ledger_anchor.write_anchors(audit_mod.audit_dir(), anchors)


def _cut_to(lines: int):
    path = vault_audit.audit_path()
    path.write_text("\n".join(path.read_text().splitlines()[:lines]) + "\n")


def test_a_trail_cut_below_the_anchored_length_reads_broken_before_any_fold_and_one_that_grew_reads_verified(
        client, credentials_process):
    hostd_mod.provider_key_put("custom", KEY)
    hostd_mod.vault_entries()
    _fold_and_file()
    anchored = vault_anchor.state(audit_mod.audit_dir())["lines"]
    hostd_mod.vault_entries()
    grown = _log(client)["chain"]
    assert (grown["state"], grown["anchor"], grown["findings"]) == ("verified", "anchored", []), "control"

    _cut_to(anchored - 1)
    cut = _log(client)["chain"]
    assert (cut["state"], cut["anchor"]) == ("broken", "broken")
    assert cut["break_at"] == anchored
    assert "custody trail was cut after the anchor's last fold" in cut["findings"][0]


def test_a_hostd_without_the_trail_field_leaves_the_verdict_to_the_anchor(client, credentials_process, monkeypatch):
    hostd_mod.provider_key_put("custom", KEY)
    hostd_mod.vault_entries()
    _fold_and_file()
    _cut_to(1)
    monkeypatch.setattr(hostd_mod, "vault_trail", lambda *a, **k: None)
    chain = _log(client)["chain"]
    assert (chain["state"], chain["anchor"]) == ("verified", "anchored")
