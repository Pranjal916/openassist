"""Every vault access leaves one row naming the secret, the actor, the grant and the outcome, and a
vault whose log cannot write hands nothing out and changes nothing.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from core.cli import vault as vault_cli
from core.security import admission, api_token, vault, vault_audit

SECRET = "1//0gRefreshTokenThatMustNeverAppearInTheLog-ZZZ"
BUNDLE = {"refresh_token": SECRET}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    return vault.LocalEncryptedStore()


@pytest.fixture(autouse=True)
def _nobody_is_named_between_tests():
    """`named()` sets context variables that outlive a test function, so clear them both sides."""
    vault.named("", "", "")
    yield
    vault.named("", "", "")


@contextlib.contextmanager
def _break_the_log(monkeypatch):
    """The log is unwritable inside the block and writable again after it, so a control can follow."""
    with monkeypatch.context() as patch:
        patch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
        yield


def _named():
    return vault.named("console:GET /v1/vault", "console", "services.vault.console>bearer:full")


def test_every_access_row_names_the_secret_the_actor_the_grant_and_the_outcome(store):
    _named()
    store.put("providers", "custom", BUNDLE)
    store.get("providers", "custom")
    store.get("providers", "absent")
    store.status("providers", "custom")
    store.list("providers")
    store.delete("providers", "custom")

    rows = vault.audit_trail()
    assert [r["action"] for r in rows] == ["put", "get", "get", "status", "list", "delete"]
    assert [r["outcome"] for r in rows] == ["version 1", "ok", "missing", "ok", "ok", "ok"]
    for row in rows:
        assert row["mount"] == "providers" and "path" in row
        assert row["actor"] == "console", row
        assert row["grant"] == "services.vault.console>bearer:full", row
    assert [r["path"] for r in rows if r["action"] in ("put", "get", "status", "delete")] == [
        "custom", "custom", "absent", "custom", "custom"]
    assert SECRET not in vault.audit_path().read_text(encoding="utf-8"), "a value reached the log"


def test_a_request_that_names_itself_outranks_the_stores_default(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    own = vault.LocalEncryptedStore(who="core", because="own-api-token")
    own.status("core", "api_token")
    vault.named("turn:t:abcd1234", "agent/t", "capability:turn:abcd1234")
    own.status("core", "api_token")
    first, second = vault.audit_trail()
    assert (first["actor"], first["grant"]) == ("core", "own-api-token")
    assert (second["actor"], second["grant"]) == ("agent/t", "capability:turn:abcd1234")


def test_a_row_nobody_named_says_so_rather_than_going_blank(store):
    store.status("providers", "custom")
    (row,) = vault.audit_trail()
    assert row["actor"] == vault.UNNAMED and row["grant"] == vault.UNNAMED


def test_the_in_tree_callers_outside_hostd_name_themselves(store, tmp_path, monkeypatch, capsys):
    """The core process's own bearer, the admission presence check and the terminal command each write an attributed row, so no in-tree caller leaves an `unnamed` one."""
    import argparse

    vault.LocalEncryptedStore(who="seed", because="seed").put("providers", "custom", BUNDLE)
    api_token.vault_store().get(api_token.CORE_MOUNT, api_token.TOKEN_ENTRY)
    admission._enrolled("custom")
    vault_cli._cmd_vault(argparse.Namespace(action="status"))
    capsys.readouterr()

    rows = vault.audit_trail()
    assert {r["action"] for r in rows} >= {"get", "status", "list"}
    assert not [r for r in rows if vault.UNNAMED in (r["actor"], r["grant"])], rows
    assert {r["actor"].split(":")[0] for r in rows} == {"seed", "core", "cli"}


def test_a_get_whose_row_will_not_write_hands_nothing_out(store, monkeypatch):
    store.put("providers", "custom", BUNDLE)
    assert store.get("providers", "custom") == BUNDLE, "control: the same get with a writable log"

    with _break_the_log(monkeypatch), pytest.raises(vault.VaultAuditUnavailable) as refused:
        store.get("providers", "custom")
    assert SECRET not in str(refused.value)


def test_a_put_whose_row_will_not_write_stores_nothing(store, monkeypatch, tmp_path):
    store.put("providers", "custom", BUNDLE)
    entry = tmp_path / "vault" / "providers" / "custom.json"
    before = entry.read_bytes()
    replacement = {"refresh_token": "1//the-replacement"}

    with _break_the_log(monkeypatch), pytest.raises(vault.VaultAuditUnavailable):
        store.put("providers", "custom", replacement)
    assert entry.read_bytes() == before, "the unlogged put changed the stored entry"
    assert not list(entry.parent.glob("*.tmp")), "the refused put left its temp file behind"

    assert store.get("providers", "custom") == BUNDLE, "the old secret survived the refusal"
    assert store.put("providers", "custom", replacement)["version"] == 2, (
        "control: the same put with a writable log lands")
    assert store.get("providers", "custom") == replacement


def test_a_delete_whose_row_will_not_write_revokes_nothing(store, monkeypatch):
    store.put("providers", "custom", BUNDLE)

    with _break_the_log(monkeypatch), pytest.raises(vault.VaultAuditUnavailable):
        store.delete("providers", "custom")
    assert store.status("providers", "custom")["present"] is True, "an unlogged revoke took effect"
    assert store.delete("providers", "custom") is True, "control: the same delete with a log"
    assert store.status("providers", "custom")["present"] is False


@pytest.mark.parametrize("verb", ["list", "status"])
def test_a_metadata_read_whose_row_will_not_write_answers_nothing(store, monkeypatch, verb):
    store.put("providers", "custom", BUNDLE)
    call = (lambda: store.list("providers")) if verb == "list" else (
        lambda: store.status("providers", "custom"))
    assert call(), "control: the same read with a writable log"

    with _break_the_log(monkeypatch), pytest.raises(vault.VaultAuditUnavailable):
        call()
