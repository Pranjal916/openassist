"""What a service writes in a container stays usable by the other services' uids (one shared gid, `deploy/uids.table`): group-readable or group-writable at birth."""

from __future__ import annotations

import os
import stat

import pytest

from core import runtime
from core.cli import entry
from core.tools import overlay
from core.util import shared_file


@pytest.fixture
def in_container(monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: True)


@pytest.fixture
def umask_007():
    old = os.umask(0o007)
    yield
    os.umask(old)


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize("folder, dir_mode, name, want", [
    ("policy", 0o2750, "policy-overlay.json", 0o640),    # the console writes, the group reads
    ("state", 0o2770, "schedules.json", 0o660),          # both writers' uids replace what the other wrote
    ("secrets", 0o700, "chosen-models.json", 0o600),     # no group bit: the initializer finds nothing to change
])
def test_a_file_takes_the_mode_its_volume_gives_it(tmp_path, in_container, umask_007, folder, dir_mode, name, want):
    shared = tmp_path / folder
    shared.mkdir()
    shared.chmod(dir_mode)
    overlay.atomic_write(shared / name, {"k": 1})
    assert _mode(shared / name) == want, oct(_mode(shared / name))


def test_the_overlay_lock_takes_the_policy_volumes_file_mode(tmp_path, monkeypatch, umask_007):
    from core.security import rails
    folder = tmp_path / "policy"
    folder.mkdir()
    folder.chmod(0o2750)
    monkeypatch.setattr(rails, "overlay_path", lambda: folder / "policy-overlay.json")
    with rails.overlay_lock():
        pass
    assert _mode(folder / "policy-writes.lock") == 0o640, oct(_mode(folder / "policy-writes.lock"))


def test_negative_control_outside_a_container_the_temp_file_stays_private(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    target = tmp_path / "policy-overlay.json"
    overlay.atomic_write(target, {"k": 1})
    assert _mode(target) == 0o600, "the host keeps the stricter mode the temp file is born with"


def test_a_new_database_is_born_group_writable_and_its_wal_follows(tmp_path, in_container, umask_007):
    import sqlite3

    db = tmp_path / "x.db"
    shared_file.create_group_writable(db)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("create table t(v)")
    conn.execute("insert into t values (1)")
    conn.commit()
    assert _mode(db) == 0o660
    assert _mode(tmp_path / "x.db-wal") == 0o660
    conn.close()


def test_negative_control_without_the_helper_umask_007_leaves_a_database_group_read_only(
        tmp_path, umask_007):
    """The reason the helper exists: SQLite asks for 0644 and the umask only removes bits."""
    import sqlite3

    db = tmp_path / "y.db"
    sqlite3.connect(db).execute("create table t(v)")
    assert _mode(db) == 0o640


def test_an_existing_database_is_left_exactly_as_it_is(tmp_path, in_container, umask_007):
    db = tmp_path / "z.db"
    db.write_bytes(b"")
    db.chmod(0o600)
    shared_file.create_group_writable(db)
    assert _mode(db) == 0o600


@pytest.mark.parametrize("role", ["vault", "rooms"])
def test_a_service_that_shares_its_volume_with_no_one_keeps_no_group_bit_on_what_it_writes(monkeypatch, role):
    old = os.umask(0o022)
    try:
        monkeypatch.setattr(runtime, "in_container", lambda: True)
        monkeypatch.setenv(runtime.ROLE_ENV, role)
        entry._share_files_with_the_group()
        assert os.umask(0o022) == 0o077
    finally:
        os.umask(old)


def test_the_cli_sets_umask_007_in_a_container_and_leaves_the_operators_umask_outside(monkeypatch):
    old = os.umask(0o022)
    try:
        monkeypatch.setattr(runtime, "in_container", lambda: False)
        entry._share_files_with_the_group()
        assert os.umask(0o022) == 0o022
        monkeypatch.setattr(runtime, "in_container", lambda: True)
        entry._share_files_with_the_group()
        assert os.umask(0o022) == 0o007
    finally:
        os.umask(old)


def test_sqlite_special_names_are_not_created_as_files(tmp_path, in_container, umask_007, monkeypatch):
    """`migrate.connect(":memory:")` in a container must not create a file named `:memory:` on the read-only root."""
    from core.db import migrate

    monkeypatch.chdir(tmp_path)
    conn = migrate.connect(":memory:")
    conn.close()
    shared_file.create_group_writable("")
    shared_file.create_group_writable("file:x?mode=memory&cache=shared")
    assert list(tmp_path.iterdir()) == []


def test_a_note_written_in_a_container_takes_the_memory_volumes_file_mode(
        tmp_path, in_container, umask_007):
    """Pinned to the table: a note written after init is already what the next init would make it."""
    from pathlib import Path

    from core.memory.adapters import safe_write as sw

    table = Path(__file__).resolve().parents[2] / "deploy" / "uids.table"
    want = next(int(line.split()[4], 8) for line in table.read_text().splitlines()
                if line.startswith("volume memory "))
    note = tmp_path / "n.md"
    sw._swap_in(tmp_path, "n.md", b"x", sha_before=sw.NEW_FILE)
    assert _mode(note) == want


def test_negative_control_on_a_host_a_note_stays_world_readable(tmp_path, monkeypatch):
    from core.memory.adapters import safe_write as sw

    monkeypatch.setattr(runtime, "in_container", lambda: False)
    note = tmp_path / "n.md"
    sw._swap_in(tmp_path, "n.md", b"x", sha_before=sw.NEW_FILE)
    assert _mode(note) == 0o644
