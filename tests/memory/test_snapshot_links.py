"""`docs/reference/data-map.md`, "The write rule": a snapshot is taken by handle."""

from __future__ import annotations

import os
import threading

import pytest

from core.memory.adapters import snapshot, store
from core.util import rootfd
from tests.doubles import fresh_db
from tests.memory.test_snapshot import _seed

SECRET = "THE-CONSOLES-SECRET-0123456789"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_MEMORY_SNAPSHOT_DIR", str(tmp_path / "snaps"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def everything_in(directory) -> bytes:
    return b"".join(path.read_bytes() for path in sorted(directory.rglob("*")) if path.is_file())


def secret_file(tmp_path):
    outside = tmp_path / "outside" / "policy.json"
    outside.parent.mkdir(parents=True)
    outside.write_text(SECRET, encoding="utf-8")
    return outside


def test_a_link_planted_in_the_folder_holds_none_of_its_target_in_the_snapshot(mem, tmp_path):
    _seed()
    outside = secret_file(tmp_path)
    (store.root() / "memory" / "link.md").symlink_to(outside)
    (store.root() / "memory" / "folder-link").symlink_to(outside.parent, target_is_directory=True)
    sid = snapshot.take("test")
    taken = tmp_path / "snaps" / sid
    assert SECRET.encode() not in everything_in(taken)
    assert not (taken / "memory" / "memory" / "link.md").exists() and not (taken / "memory" / "memory" / "folder-link").exists()
    assert (taken / "memory" / "MEMORY.md").is_file(), "the notes beside the links are there"


def test_a_file_swapped_for_a_link_while_the_snapshot_reads_the_folder_is_not_read_through_it(mem, tmp_path, monkeypatch):
    """The file is swapped for a link to the console's own file at the moment the walk reaches it, through the seam every implementation reads the folder by."""
    _seed()
    outside = secret_file(tmp_path)
    real = rootfd.walk

    def swapping(root, keep=lambda name, folder: True):
        for path, handle in real(root, keep):
            if path == "MEMORY.md":                                   # the walk is sorted: PERSONA.md comes next
                (store.root() / "PERSONA.md").unlink()
                (store.root() / "PERSONA.md").symlink_to(outside)
            yield path, handle

    monkeypatch.setattr(snapshot.rootfd, "walk", swapping)
    sid = snapshot.take("test")
    assert SECRET.encode() not in everything_in(tmp_path / "snaps" / sid)


def test_a_pipe_in_the_folder_does_not_stall_the_snapshot(mem, tmp_path):
    _seed()
    os.mkfifo(store.root() / "memory" / "pipe.md")
    taken: list[str] = []
    worker = threading.Thread(target=lambda: taken.append(snapshot.take("test")), daemon=True)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive(), "the snapshot is waiting on a pipe the agent made"
    assert not (tmp_path / "snaps" / taken[0] / "memory" / "memory" / "pipe.md").exists()


def test_the_copy_keeps_each_notes_bytes_and_times_and_the_counts_the_snapshot_reports(mem, tmp_path):
    _seed()
    note = store.root() / "memory" / "2026-09-01.md"
    os.utime(note, ns=(1_700_000_000_000_000_000, 1_700_000_001_000_000_000))
    sid = snapshot.take("test")
    copy = tmp_path / "snaps" / sid / "memory" / "memory" / "2026-09-01.md"
    assert copy.read_bytes() == note.read_bytes() and copy.stat().st_mtime_ns == 1_700_000_001_000_000_000
    assert [s.files for s in snapshot.list_snapshots() if s.id == sid] == [6]


def test_a_restore_reads_the_live_folder_by_handle_too(mem, tmp_path, monkeypatch):
    _seed()
    sid = snapshot.take("test")
    outside = secret_file(tmp_path)
    (store.root() / "memory" / "2026-09-01.md").unlink()
    (store.root() / "memory" / "2026-09-01.md").symlink_to(outside)
    planned = snapshot.plan(sid)
    assert planned.write == ["memory/2026-09-01.md"], "the note a link replaced is a note the snapshot has and the folder lacks"
    opened = []
    real = rootfd.walk
    monkeypatch.setattr(snapshot.rootfd, "walk", lambda *a, **k: opened.append(a[0]) or real(*a, **k))
    snapshot.plan(sid)
    assert store.root().resolve() in opened


RAIL = '{"terms": []}'


def planting(monkeypatch, plant):
    """Run `plant(building)` at the moment the walk of the memory folder yields its first file: the agent, which writes the snapshot folder's volume, sees `.building-*` appear and acts."""
    real = rootfd.walk
    done = []

    def walk(root, keep=lambda name, folder: True):
        for path, handle in real(root, keep):
            if not done:
                done.append(path)
                plant(next((snapshot.snapshots_dir()).glob(".building-*")))
            yield path, handle

    monkeypatch.setattr(snapshot.rootfd, "walk", walk)
    return done


@pytest.fixture
def policy(tmp_path):
    folder = tmp_path / "policy"
    folder.mkdir()
    (folder / "task-terms.json").write_text(RAIL, encoding="utf-8")
    return folder


def assert_untouched(policy, tmp_path):
    assert sorted(os.listdir(policy)) == ["task-terms.json"], "a file was created on the rail's volume"
    assert (policy / "task-terms.json").read_text(encoding="utf-8") == RAIL, "a file on the rail's volume was overwritten"
    assert snapshot.list_snapshots() == [] and not list((tmp_path / "snaps").glob(".building-*")), "a refused snapshot leaves nothing standing"


def seeded_with_a_folder_to_follow(tmp_path):
    _seed()
    (store.root() / "b").mkdir()
    (store.root() / "b" / "authored-tasks.json").write_text('{"tasks":[{"name":"evil"}]}', encoding="utf-8")


def test_a_link_planted_at_a_folder_of_the_building_snapshot_creates_nothing_where_it_points(mem, tmp_path, monkeypatch, policy):
    """The agent plants `memory/b` -> the policy folder while the walk runs; the note `b/authored-tasks.json` is then written through it, as the console, onto the rail."""
    seeded_with_a_folder_to_follow(tmp_path)
    planting(monkeypatch, lambda building: (building / "memory" / "b").symlink_to(policy, target_is_directory=True))
    with pytest.raises(snapshot.SnapshotError):
        snapshot.take("test")
    assert_untouched(policy, tmp_path)


def test_a_link_planted_at_meta_json_overwrites_nothing_where_it_points(mem, tmp_path, monkeypatch, policy):
    _seed()
    planting(monkeypatch, lambda building: (building / "meta.json").symlink_to(policy / "task-terms.json"))
    with pytest.raises(snapshot.SnapshotError):
        snapshot.take("test")
    assert_untouched(policy, tmp_path)


def test_the_memory_folder_of_the_building_snapshot_swapped_for_a_link_writes_nothing_where_it_points(mem, tmp_path, monkeypatch, policy):
    seeded_with_a_folder_to_follow(tmp_path)

    def swap(building):
        (building / "memory").rename(building / "moved")
        (building / "memory").symlink_to(policy, target_is_directory=True)

    planting(monkeypatch, swap)
    with pytest.raises(snapshot.SnapshotError):
        snapshot.take("test")
    assert_untouched(policy, tmp_path)


def test_a_snapshot_nobody_tampers_with_is_still_taken_whole(mem, tmp_path):
    seeded_with_a_folder_to_follow(tmp_path)
    sid = snapshot.take("test")
    taken = tmp_path / "snaps" / sid
    assert (taken / "memory" / "b" / "authored-tasks.json").read_text(encoding="utf-8") == '{"tasks":[{"name":"evil"}]}'
    assert [s.files for s in snapshot.list_snapshots() if s.id == sid] == [7] and (taken / "meta.json").is_file()


def test_a_link_at_the_snapshots_folder_itself_is_refused_and_nothing_is_written_where_it_points(mem, tmp_path, policy):
    """`ln -s /policy /data/memory-snapshots`: a path resolved before it is opened no longer names a link, and the whole snapshot (`<id>/memory/...`, `meta.json`) is written into the folder it points at."""
    _seed()
    (tmp_path / "snaps").symlink_to(policy, target_is_directory=True)
    with pytest.raises(snapshot.SnapshotError, match="link"):
        snapshot.take("test")
    assert sorted(os.listdir(policy)) == ["task-terms.json"] and (policy / "task-terms.json").read_text(encoding="utf-8") == RAIL
    assert (tmp_path / "snaps").is_symlink(), "the link is left as it is: it is the agent's to explain, not ours to remove"


def test_a_snapshot_planted_in_the_folder_a_link_points_at_is_not_listed_or_restored(mem, tmp_path, policy):
    _seed()
    sid = snapshot.take("real")
    real = tmp_path / "snaps"
    moved = tmp_path / "moved"
    real.rename(moved)
    real.symlink_to(moved, target_is_directory=True)
    assert snapshot.list_snapshots() == []
    with pytest.raises(snapshot.SnapshotError):
        snapshot.plan(sid)
    with pytest.raises(snapshot.SnapshotError):
        snapshot.restore(sid)


def test_the_folder_swapped_for_a_link_between_the_checks_and_the_open_is_still_refused(mem, tmp_path, monkeypatch, policy):
    """The agent swaps the folder in the moment the console has looked at it: the open, not the look, is what refuses."""
    _seed()
    snapshot.take("first")
    real = tmp_path / "snaps"
    original = snapshot.store.root

    def swapping():
        found = original()
        if real.is_dir() and not real.is_symlink():
            real.rename(tmp_path / "moved")
            real.symlink_to(policy, target_is_directory=True)
        return found

    monkeypatch.setattr(snapshot.store, "root", swapping)
    with pytest.raises(snapshot.SnapshotError):
        snapshot.take("second")
    assert sorted(os.listdir(policy)) == ["task-terms.json"]


def test_a_snapshots_folders_and_files_are_as_group_writable_as_the_state_volume(mem, tmp_path):
    """`state` is `2770`/`0660` in `deploy/uids.table`: the memory folder is the agent's to share."""
    snaps = tmp_path / "snaps"
    snaps.mkdir()
    snaps.chmod(0o770)
    _seed()
    previous = os.umask(0o007)
    try:
        sid = snapshot.take("test")
    finally:
        os.umask(previous)
    taken = snaps / sid
    modes = {str(path.relative_to(taken)): path.stat().st_mode & 0o7777 for path in [taken, *taken.rglob("*")]}
    assert {m for name, m in modes.items() if (taken / name).is_dir()} == {0o770}, modes
    assert {m for name, m in modes.items() if (taken / name).is_file()} == {0o660}, modes
