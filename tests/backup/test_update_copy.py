"""`./install.sh update`'s database steps (`core.db.update`): what is running, the copy at 0600 in a closed directory, and a restore
that refuses a changed copy and keeps every approval spent since the copy spent."""

from __future__ import annotations

import contextlib
import os
import stat

import pytest

from core.db import migrate as migrations
from core.db import update as update_mod
from tests.doubles import fresh_db


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "data" / "openassist.db"
    fresh_db(path).close()
    return path


def _card(conn, trace_id: str, *, spent: int | None = None) -> int:
    with conn:
        cursor = conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, decided_at, decision, spent_at, spent_by) "
                              "VALUES (?, 's', 'work', 'mcp_install', 'r', 'why', 1, 2, 'approved', ?, ?)",
                              (trace_id, spent, "owner" if spent else None))
    return int(cursor.lastrowid)


def test_busy_counts_the_turns_and_tasks_still_going(db):
    with contextlib.closing(migrations.connect(db)) as conn:
        with conn:
            for trace, status in (("a", "running"), ("b", "queued"), ("c", "ok"), ("d", "needs_approval")):
                conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?, '', 'work', 'auto', '', 1, ?)",
                             (trace, status))
        assert update_mod.busy(conn) == 2


def test_the_copy_is_0600_in_a_0700_directory_and_whole(db):
    with contextlib.closing(migrations.connect(db)) as conn:
        card = _card(conn, "t1")
    held, digest = update_mod.copy(db, db.parent / "update")
    assert stat.S_IMODE(os.stat(held).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(held.parent).st_mode) == 0o700
    assert len(digest) == 64
    with contextlib.closing(migrations.connect(held)) as copy:
        assert copy.execute("SELECT id FROM approvals").fetchone()[0] == card


def test_a_restore_puts_the_copy_back_and_keeps_an_approval_spent_since_spent(db):
    with contextlib.closing(migrations.connect(db)) as conn:
        card = _card(conn, "t1")
    _, digest = update_mod.copy(db, db.parent / "update")
    # The new version runs: it spends the card, and writes a row the old version never had.
    with contextlib.closing(migrations.connect(db)) as conn:
        with conn:
            conn.execute("UPDATE approvals SET spent_at = 99, spent_by = 'install' WHERE id = ?", (card,))
        later = _card(conn, "t2", spent=100)
    assert update_mod.restore(db, db.parent / "update", digest) == 1
    with contextlib.closing(migrations.connect(db)) as conn:
        rows = {row["id"]: (row["spent_at"], row["spent_by"]) for row in conn.execute("SELECT id, spent_at, spent_by FROM approvals")}
    assert rows == {card: (99, "install")}, f"spent stays spent, and nothing after the copy came back: {rows} (later {later})"


def test_a_copy_changed_while_the_new_version_ran_is_refused(db):
    held, digest = update_mod.copy(db, db.parent / "update")
    with contextlib.closing(migrations.connect(held)) as forged:
        _card(forged, "forged")
    with pytest.raises(update_mod.UpdateRefused, match="sha256 differs"):
        update_mod.restore(db, db.parent / "update", digest)


def test_a_copy_directory_another_could_replace_is_refused(db, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (db.parent / "update").symlink_to(elsewhere)
    with pytest.raises(update_mod.UpdateRefused):
        update_mod.copy(db, db.parent / "update")
