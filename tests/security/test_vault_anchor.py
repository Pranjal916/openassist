"""The vault's custody trail has an external anchor: cutting its tail is reported, an intact trail
verifies.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.clients import hostd as hostd_client
from core.security import audit as audit_mod
from core.security import ledger_anchor, vault_anchor, vault_audit
from hostd import server
from tests.doubles import fresh_db

TOKEN = "vault-anchor-test-token-not-a-real-secret"
pytestmark = pytest.mark.anonymous


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A console database and anchor beside a vault trail, with hostd's real healthz between them."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_AUDIT_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPENASSIST_ANCHOR_DIR", str(tmp_path / "anchor"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "t.db")
    hostd = TestClient(server.create_app(token=TOKEN), raise_server_exceptions=False)

    def vault_trail(at=0, *, timeout):
        got = hostd.get(f"/v1/vault/trail?at={at}", headers={"Authorization": f"Bearer {TOKEN}"})
        return got.json().get("vault_trail")

    monkeypatch.setattr(hostd_client, "vault_trail", vault_trail)
    yield conn, tmp_path / "secrets" / "vault.jsonl"
    conn.close()


def _access(n: int) -> None:
    for i in range(n):
        vault_audit.audit("get", "providers", f"name{i}", by="test", who="svc:test", because="test")


def _verify(conn) -> list[str]:
    return [f for f in audit_mod.verify_chain(conn) if "vault" in f]


def _anchor(world_dir) -> dict:
    return json.loads((world_dir / "anchor" / "anchor.json").read_text())


def test_an_intact_trail_verifies_across_folds_that_grow_it(world, tmp_path):
    """The control: the trail grows between folds and nothing is reported."""
    conn, trail = world
    _access(3)
    audit_mod.ingest(conn)
    assert _anchor(tmp_path)[vault_anchor.KEY]["lines_read"] == 3
    _access(2)
    audit_mod.ingest(conn)
    assert _anchor(tmp_path)[vault_anchor.KEY]["lines_read"] == 5
    assert _verify(conn) == [], "an intact, growing trail must not be reported"


def test_cutting_the_tail_is_reported_by_the_next_check_and_stays_reported(world, tmp_path):
    """Measured: the verify_chain findings after the last two lines are deleted."""
    conn, trail = world
    _access(5)
    audit_mod.ingest(conn)
    kept = trail.read_text().splitlines()[:3]
    trail.write_text("\n".join(kept) + "\n")
    assert not [r for r in vault_audit.audit_trail() if "break_at" in r], "the file alone shows nothing"

    audit_mod.ingest(conn)
    found = _verify(conn)
    assert len(found) == 1 and "truncated at line 4" in found[0], found

    _access(4)                      # the trail regrows past the anchored five lines
    audit_mod.ingest(conn)
    assert len(_verify(conn)) == 1, "a later fold must not bless a caught truncation"


def test_cutting_the_tail_and_appending_past_the_anchor_is_a_rewrite(world, tmp_path):
    """Truncate to two lines and write five more: longer than the anchored three, so the length alone says nothing, but the line the console anchored is no longer the same line."""
    conn, trail = world
    _access(3)
    audit_mod.ingest(conn)
    kept = trail.read_text().splitlines()[:2]
    trail.write_text("\n".join(kept) + "\n")
    _access(5)
    audit_mod.ingest(conn)
    found = _verify(conn)
    assert len(found) == 1 and "rewritten at line 3" in found[0], found


def test_a_vault_that_does_not_answer_is_not_a_finding_and_leaves_the_anchor_alone(world, tmp_path, monkeypatch):
    conn, trail = world
    _access(3)
    audit_mod.ingest(conn)
    before = _anchor(tmp_path)[vault_anchor.KEY]

    def down(at=0, *, timeout):
        raise hostd_client.HostdUnavailable("hostd is not reachable")

    monkeypatch.setattr(hostd_client, "vault_trail", down)
    audit_mod.ingest(conn)
    assert _anchor(tmp_path)[vault_anchor.KEY] == before and _verify(conn) == []


def test_fold_files_nothing_without_the_policy_bound_or_from_a_hostd_with_no_field(world, monkeypatch):
    anchors: dict = {}
    vault_anchor.fold(anchors, lambda at, *, timeout: None)            # a hostd that predates the field
    assert anchors == {}
    monkeypatch.setattr(vault_anchor.rails_mod, "agent_optional_positive_int", lambda key: None)
    vault_anchor.fold(anchors, lambda at, *, timeout: {"lines": 1, "head": "h", "at_hash": None})
    assert anchors == {}, "no bound in the policy file, no ask"


def test_the_timeout_of_the_ask_is_the_policy_bound(world):
    asked = []
    vault_anchor.fold({}, lambda at, *, timeout: asked.append(timeout) or {"lines": 0, "head": "genesis"})
    policy = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
    assert asked == [float(policy["agent"][vault_anchor.TIMEOUT_BOUND])]


def test_a_finding_survives_a_restart_of_the_check(world, tmp_path):
    """The break is in `anchor.json`, so a fresh process (a fresh `verify_chain`) still names it."""
    conn, trail = world
    _access(4)
    audit_mod.ingest(conn)
    trail.write_text("\n".join(trail.read_text().splitlines()[:1]) + "\n")
    audit_mod.ingest(conn)
    assert ledger_anchor.carried_findings(_anchor(tmp_path))[0].startswith(
        "vault.jsonl: the custody trail was truncated")


def test_vault_audit_prints_the_length_and_head_the_console_anchors(world, capsys, monkeypatch):
    """The CLI runs where the store is, which has no mount on the anchor, so it cannot compare."""
    import argparse

    from core.cli import vault as vault_cli
    from core.security import vault as vault_mod

    monkeypatch.setattr(vault_mod, "mounted_here", lambda: True)
    _access(3)
    assert vault_cli._cmd_vault(argparse.Namespace(action="audit", limit=50)) == 0
    said = capsys.readouterr().out
    head = vault_audit.trail_head()
    assert f"{head['lines']} rows, head {head['head'][:12]}" in said and "the console anchors this" in said


def test_the_trail_route_the_fold_asks_needs_a_full_bearer():
    assert server.ROUTE_SCOPES[("GET", "/v1/vault/trail")] == "full"
