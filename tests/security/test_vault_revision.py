"""`revision` lets a surface that polls ask "is this the entry I already opened" without a custody
row, and without ever being a way to a value.
"""

from __future__ import annotations

import json
import os
import re
import time

import pytest

from core.security import vault

SECRET = "1//0gRefreshTokenThatMustNeverAppearInARevision-ZZZ"
BUNDLE = {"refresh_token": SECRET, "scopes": ["gmail.readonly"], "account": "someone@example.test"}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    return vault.LocalEncryptedStore()


def _lines() -> int:
    return vault.trail_head()["lines"]


def _entry(tmp_path, mount="connectors", path="gmail"):
    return tmp_path / "vault" / mount / f"{path}.json"


def test_it_leaves_no_row_where_a_read_of_the_same_entry_leaves_one(store):
    store.put("connectors", "gmail", BUNDLE)
    before = _lines()

    for _ in range(50):
        assert store.revision("connectors", "gmail")
        assert store.revision("connectors", "nothing-here") is None
    assert _lines() == before, "a revision is a question about change, not a hand-over"

    assert store.get("connectors", "gmail") == BUNDLE           # CONTROL
    assert _lines() == before + 1
    assert vault.audit_trail()[-1]["action"] == "get"


def test_it_is_a_digest_and_carries_no_part_of_the_value(store):
    store.put("connectors", "gmail", BUNDLE)
    revision = store.revision("connectors", "gmail")
    assert re.fullmatch(r"[0-9a-f]{64}", revision), "an opaque digest, not a field somebody can read a value from"
    assert SECRET not in revision and "someone@example.test" not in revision


def test_it_is_the_same_until_the_entry_changes_and_reading_is_not_a_change(store):
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    store.get("connectors", "gmail")
    store.status("connectors", "gmail")
    store.list("connectors")
    assert store.revision("connectors", "gmail") == first


def test_writing_the_same_value_again_is_a_change(store):
    """A fresh nonce seals every write, so a rewrite is never mistaken for the entry already opened."""
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    store.put("connectors", "gmail", BUNDLE)
    assert store.revision("connectors", "gmail") != first


def test_nothing_held_is_none_whether_never_written_or_revoked(store):
    assert store.revision("connectors", "gmail") is None
    store.put("connectors", "gmail", BUNDLE)
    assert store.revision("connectors", "gmail")
    assert store.delete("connectors", "gmail") is True
    assert store.revision("connectors", "gmail") is None, "a revoked entry holds nothing to open"
    store.put("connectors", "gmail", BUNDLE)
    assert store.revision("connectors", "gmail"), "and a reconnect is held again"


def test_an_edit_in_place_is_a_change_so_a_poll_cannot_vouch_for_a_tampered_entry(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    record = json.loads(_entry(tmp_path).read_text(encoding="utf-8"))
    record["data"]["ct"] = record["data"]["ct"][::-1]
    _entry(tmp_path).write_text(json.dumps(record), encoding="utf-8")
    assert store.revision("connectors", "gmail") != first
    with pytest.raises(vault.VaultError):
        store.get("connectors", "gmail")
    assert vault.audit_trail()[-1]["outcome"] == "refused"


def test_replacing_the_key_under_an_entry_is_a_change(store, tmp_path):
    """An entry that opened yesterday can stop opening when its key is replaced."""
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    (tmp_path / ".vault-key").write_bytes(b"\x01" * 33)
    assert store.revision("connectors", "gmail") != first


def _swap_in(path, content: bytes, like) -> None:
    """Replace `path` with a new file holding `content` that has `like`'s size and mtime, as a copy that preserves times (`cp -p`, `rsync -t`, a restore from backup) would leave it."""
    fresh = path.with_name(path.name + ".new")
    fresh.write_bytes(content)
    os.utime(fresh, ns=(like.st_atime_ns, like.st_mtime_ns))
    os.replace(fresh, path)


def test_a_different_key_of_the_same_size_with_the_old_mtime_is_a_change(store, tmp_path):
    """The key file is 32 bytes whatever it holds, so size and mtime alone cannot tell two keys apart."""
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    key = tmp_path / ".vault-key"
    was = key.stat()
    assert was.st_size == 32

    _swap_in(key, b"\x01" * 32, was)
    now = key.stat()
    assert (now.st_size, now.st_mtime_ns) == (was.st_size, was.st_mtime_ns), "control: size and mtime agree"
    assert store.revision("connectors", "gmail") != first
    with pytest.raises(vault.VaultError):
        store.get("connectors", "gmail")      # the entry really did stop opening, which is what a poll must say


def test_a_key_overwritten_in_place_with_the_old_size_and_mtime_is_a_change(store, tmp_path):
    """No new inode this time: only the ctime moves, and nothing a caller does can put it back."""
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    key = tmp_path / ".vault-key"
    was = key.stat()

    time.sleep(0.05)       # a filesystem whose clock is coarse must tick, or the rewrite shares the ctime
    with key.open("r+b") as handle:
        handle.write(b"\x02" * 32)
    os.utime(key, ns=(was.st_atime_ns, was.st_mtime_ns))
    now = key.stat()
    assert (now.st_ino, now.st_size, now.st_mtime_ns) == (was.st_ino, was.st_size, was.st_mtime_ns), "control"
    assert store.revision("connectors", "gmail") != first


def test_in_passphrase_mode_the_salt_file_is_the_key_so_replacing_it_is_a_change(tmp_path, monkeypatch):
    """No key file is written in passphrase mode; the salt is what the key is derived from."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_PASSPHRASE", "a passphrase for this test only")
    store = vault.LocalEncryptedStore()
    store.put("connectors", "gmail", BUNDLE)
    first = store.revision("connectors", "gmail")
    salt = tmp_path / ".vault-salt"
    was = salt.stat()
    assert not (tmp_path / ".vault-key").exists(), "control: this is passphrase custody"
    assert store.get("connectors", "gmail") == BUNDLE

    _swap_in(salt, b"\x07" * was.st_size, was)
    now = salt.stat()
    assert (now.st_size, now.st_mtime_ns) == (was.st_size, was.st_mtime_ns), "control: size and mtime agree"
    assert store.revision("connectors", "gmail") != first
    with pytest.raises(vault.VaultError):
        store.get("connectors", "gmail")


def test_revisions_names_every_entry_of_a_mount_and_leaves_no_row(store, tmp_path):
    """The Vault screen asks what a mount holds on every load."""
    store.put("connectors", "gmail", BUNDLE)
    store.put("connectors", "gcal", BUNDLE)
    store.put("connectors", "old", BUNDLE)
    store.delete("connectors", "old")
    _entry(tmp_path, path="broken").write_text("{not json", encoding="utf-8")

    before = _lines()
    got = store.revisions("connectors")
    assert _lines() == before, "a revision is a question about change, not a hand-over"
    assert set(got) == {"gmail", "gcal", "old", "broken"}, "revoked and damaged entries are still held, and shown"
    assert all(re.fullmatch(r"[0-9a-f]{64}", d) for d in got.values())
    assert got["gmail"] == store.revision("connectors", "gmail")
    assert store.revision("connectors", "old") is None and got["old"], (
        "a revoked entry holds nothing to open, but its metadata is shown and can change")
    assert store.revisions("nothing-here") == {}
    with pytest.raises(vault.VaultError):
        store.revisions("../escape")
    assert _lines() == before


def test_revisions_moves_for_the_entry_that_changed_and_for_no_other(store):
    store.put("connectors", "gmail", BUNDLE)
    store.put("connectors", "gcal", BUNDLE)
    store.put("connectors", "slack", BUNDLE)
    first = store.revisions("connectors")
    store.get("connectors", "gmail")
    store.status("connectors", "gmail")
    store.list("connectors")
    assert store.revisions("connectors") == first, "reading is not a change"

    store.put("connectors", "gmail", BUNDLE)
    assert store.delete("connectors", "slack") is True
    second = store.revisions("connectors")
    assert second["gmail"] != first["gmail"] and second["slack"] != first["slack"], "a rewrite and a revocation"
    assert second["gcal"] == first["gcal"]


def test_a_damaged_entry_still_has_a_revision_and_get_is_what_refuses_it(store, tmp_path):
    store.put("connectors", "gmail", BUNDLE)
    _entry(tmp_path).write_text("{not json", encoding="utf-8")
    assert store.revision("connectors", "gmail")
    before = _lines()
    with pytest.raises(vault.VaultError):
        store.get("connectors", "gmail")
    assert _lines() == before + 1 and vault.audit_trail()[-1]["outcome"] == "refused"


def test_a_name_that_could_become_a_path_is_refused_here_too(store):
    with pytest.raises(vault.VaultError):
        store.revision("connectors", "../escape")
