"""The note-write trail keeps 90 days: older day files and their retained diffs go."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

import pytest

from core.memory.adapters import write_audit as write_prune

NOW = datetime(2026, 11, 14, 9, 30, tzinfo=timezone.utc)
TODAY = NOW.date()


@pytest.fixture
def trail(tmp_path, monkeypatch):
    folder = tmp_path / "memwrite"
    (folder / "memwrite").mkdir(parents=True)
    (folder / "locks").mkdir()
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(folder))
    return folder


def day(folder, days_ago: int):
    path = folder / f"memwrite-{TODAY - timedelta(days=days_ago):%Y-%m-%d}.jsonl"
    path.write_text('{"phase":"commit"}\n', encoding="utf-8")
    return path


def diff(folder, name: str, days_ago: float):
    path = folder / "memwrite" / f"{name}.diff"
    path.write_text("--- a\n+++ b\n", encoding="utf-8")
    stamp = (NOW - timedelta(days=days_ago)).timestamp()
    os.utime(path, (stamp, stamp))
    return path


def test_a_day_file_before_the_window_goes_and_the_first_day_of_it_stays(trail):
    old, edge, young, today = day(trail, 91), day(trail, 90), day(trail, 10), day(trail, 0)
    older = day(trail, 400)

    done = write_prune.prune(now=NOW)

    assert [name for name in done.days] == [older.name, old.name], "oldest first"
    assert not old.exists() and not older.exists()
    assert edge.exists() and young.exists() and today.exists()


def test_today_is_never_a_candidate_whatever_the_clock_says(trail):
    today, future = day(trail, 0), day(trail, -3)
    write_prune.prune(now=NOW)
    assert today.exists() and future.exists()


def test_a_diff_written_before_the_window_goes_and_a_younger_one_stays(trail):
    old, young = diff(trail, "t-old", 95), diff(trail, "t-young", 5)
    done = write_prune.prune(now=NOW)
    assert done.diffs == 1 and not old.exists() and young.exists()


def test_the_lock_files_and_what_is_not_the_trail_stay(trail):
    lock = trail / "locks" / "memory.lock"
    lock.write_text("", encoding="utf-8")
    stray = trail / "notes.txt"
    stray.write_text("keep", encoding="utf-8")
    os.utime(stray, (0, 0))
    odd = trail / "memwrite-2020-13-45.jsonl"        # looks like a day file, is not a date
    odd.write_text("", encoding="utf-8")

    write_prune.prune(now=NOW)

    assert lock.exists() and stray.exists() and odd.exists()


def test_a_link_at_a_day_file_name_is_not_followed_or_removed(trail, tmp_path):
    outside = tmp_path / "rail.json"
    outside.write_text("{}", encoding="utf-8")
    link = trail / "memwrite-2020-01-01.jsonl"
    link.symlink_to(outside)
    (trail / "memwrite" / "t-link.diff").symlink_to(outside)
    os.utime(trail / "memwrite" / "t-link.diff", (0, 0), follow_symlinks=False)

    done = write_prune.prune(now=NOW)

    assert done == write_prune.Pruned()
    assert outside.read_text(encoding="utf-8") == "{}"
    assert link.is_symlink() and (trail / "memwrite" / "t-link.diff").is_symlink()


def test_a_diff_folder_that_is_a_link_deletes_nothing_outside(trail, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    keep = elsewhere / "t-old.diff"
    keep.write_text("x", encoding="utf-8")
    os.utime(keep, (0, 0))
    (trail / "memwrite").rmdir()
    (trail / "memwrite").symlink_to(elsewhere, target_is_directory=True)

    write_prune.prune(now=NOW)

    assert keep.exists()


def test_a_folder_that_is_missing_or_a_link_prunes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(tmp_path / "nowhere"))
    assert write_prune.prune(now=NOW) == write_prune.Pruned()

    real = tmp_path / "real"
    real.mkdir()
    old = real / "memwrite-2020-01-01.jsonl"
    old.write_text("", encoding="utf-8")
    (tmp_path / "linked").symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(tmp_path / "linked"))
    assert write_prune.prune(now=NOW) == write_prune.Pruned() and old.exists()


def test_what_was_removed_is_logged(trail, caplog):
    day(trail, 120), day(trail, 100), diff(trail, "t-old", 100)
    with caplog.at_level(logging.INFO, logger=write_prune.__name__):
        write_prune.prune(now=NOW)
    assert "removed 2 day file(s)" in caplog.text and "1 diff(s)" in caplog.text and "older than 90 days" in caplog.text


def test_the_second_prune_finds_nothing(trail):
    day(trail, 120)
    write_prune.prune(now=NOW)
    assert write_prune.prune(now=NOW) == write_prune.Pruned()


def test_the_fold_cursor_of_a_removed_day_file_goes_with_it_and_a_kept_one_stays(trail, tmp_path):
    from core.memory.factory import service as memory_service
    from tests.doubles import fresh_db

    old, kept = day(trail, 120), day(trail, 5)
    conn = fresh_db(tmp_path / "m.db")
    for path in (old, kept):
        conn.execute("INSERT INTO audit_cursor (file, lines_read, updated_at) VALUES (?, 1, 0)", (str(path),))
    conn.commit()

    done = memory_service(conn).prune_write_trail(now=NOW)

    assert done == {"days": 1, "diffs": 0}
    assert [row[0] for row in conn.execute("SELECT file FROM audit_cursor")] == [str(kept)]
