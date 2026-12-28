"""`docs/reference/data-map.md`, "The write rule": the write trail is appended by handle."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from core.memory.adapters import safe_write as sw
from core.memory.adapters import write_audit
from tests.memory.test_safe_write import HOSTILE_NOTE, vault  # noqa: F401  (the fixture)

RAIL = '{"approved_hosts": []}\n'


def day_file(vault_) -> str:
    return f"memwrite-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.jsonl"


@pytest.fixture
def rail(vault, tmp_path):  # noqa: F811
    path = tmp_path / "policy" / "provider-endpoints.json"
    path.parent.mkdir()
    path.write_text(RAIL, encoding="utf-8")
    return path


def write_one(vault_):  # noqa: F811
    path = vault_.note("work", "a.md")
    expected, _, _ = sw.read_for_write("work/a.md")
    sw.safe_write("work/a.md", expected_sha256=expected, body="ours", trace_id="t-link")
    return path


def test_a_day_file_that_is_a_link_to_a_rail_takes_no_line_and_the_note_is_not_written(vault, rail):  # noqa: F811
    path = vault.note("work", "a.md")
    before = path.read_bytes()
    expected, _, _ = sw.read_for_write("work/a.md")
    (vault.audit / day_file(vault)).symlink_to(rail)
    with pytest.raises(OSError):
        sw.safe_write("work/a.md", expected_sha256=expected, body="ours", trace_id="t-link")
    assert rail.read_text(encoding="utf-8") == RAIL, "a line of the trail was appended to the rail"
    assert path.read_bytes() == before, "the note changed with no trail to say so"


def test_a_lock_folder_that_is_a_link_creates_no_lock_where_it_points(vault, rail):  # noqa: F811
    path = vault.note("work", "a.md")
    before = path.read_bytes()
    sha, _, _ = sw.read_for_write("work/a.md")
    (vault.audit / "locks").symlink_to(rail.parent, target_is_directory=True)
    with pytest.raises(OSError):
        sw.safe_write("work/a.md", expected_sha256=sha, body="ours", trace_id="t-lock")
    assert sorted(p.name for p in rail.parent.iterdir()) == ["provider-endpoints.json"], "a lock was made in the folder the link points at"
    assert path.read_bytes() == before


def test_a_diff_folder_that_is_a_link_holds_no_diff_where_it_points(vault, rail):  # noqa: F811
    vault.note("work", "a.md")
    (vault.audit / "memwrite").symlink_to(rail.parent, target_is_directory=True)
    sha, _, _ = sw.read_for_write("work/a.md")
    with pytest.raises(OSError):
        sw.safe_write("work/a.md", expected_sha256=sha, body="ours", trace_id="t-diff")
    assert sorted(p.name for p in rail.parent.iterdir()) == ["provider-endpoints.json"]


def test_a_delete_is_held_to_the_same_walls(vault, rail):  # noqa: F811
    path = vault.note("work", "a.md")
    sha, _, _ = sw.read_for_write("work/a.md")
    (vault.audit / day_file(vault)).symlink_to(rail)
    with pytest.raises(OSError):
        sw.safe_delete("work/a.md", expected_sha256=sha, trace_id="t-delete")
    assert rail.read_text(encoding="utf-8") == RAIL and path.is_file()


def test_the_write_that_is_not_attacked_still_leaves_its_trail(vault):  # noqa: F811
    write_one(vault)
    assert vault.phases("t-link") == ["intent", "commit"]
    audit_id = vault.records("t-link")[0]["audit_id"]
    assert [r["phase"] for r in write_audit.audit_records(audit_id)] == ["intent", "commit"]
    assert (vault.audit / "memwrite" / f"{audit_id}.diff").is_file()
    assert sorted(p.name for p in (vault.audit / "locks").iterdir())[0].endswith(".lock")
    mode = (vault.audit / day_file(vault)).stat().st_mode & 0o777
    assert mode & 0o600 == 0o600


def test_two_writes_append_to_one_day_file_in_order(vault):  # noqa: F811
    vault.note("work", "a.md")
    sha, _, _ = sw.read_for_write("work/a.md")
    receipt = sw.safe_write("work/a.md", expected_sha256=sha, body="one", trace_id="t-1")
    sha, _, _ = sw.read_for_write("work/a.md")
    sw.safe_write("work/a.md", expected_sha256=sha, body="two", trace_id="t-2")
    lines = (vault.audit / day_file(vault)).read_text(encoding="utf-8").splitlines()
    assert [(r["trace_id"], r["phase"]) for r in map(__import__("json").loads, lines)] == [("t-1", "intent"), ("t-1", "commit"), ("t-2", "intent"), ("t-2", "commit")]
    assert receipt.audit_path.endswith(day_file(vault))


def test_a_pipe_at_the_day_file_refuses_the_write_and_does_not_wedge_it(vault):  # noqa: F811
    """`mkfifo` at `memwrite-<day>.jsonl`: `safe_write` holds its lock while it appends, so a blocked open would wedge every console write of that note."""
    import os
    import threading

    path = vault.note("work", "a.md")
    before = path.read_bytes()
    sha, _, _ = sw.read_for_write("work/a.md")
    os.mkfifo(vault.audit / day_file(vault))
    outcome: list[str] = []

    def attempt():
        try:
            sw.safe_write("work/a.md", expected_sha256=sha, body="ours", trace_id="t-pipe")
            outcome.append("written")
        except OSError:
            outcome.append("refused")

    worker = threading.Thread(target=attempt, daemon=True)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive(), "the write is waiting on a pipe the agent made"
    assert outcome == ["refused"] and path.read_bytes() == before


def test_a_link_at_the_write_trails_own_folder_is_refused_and_nothing_is_made_where_it_points(vault, rail, tmp_path, monkeypatch):  # noqa: F811
    """`/memwrite` is a mount in compose, but the folder the trail is in is a name the code is told: it is opened as written, never resolved first."""
    path = vault.note("work", "a.md")
    before = path.read_bytes()
    sha, _, _ = sw.read_for_write("work/a.md")
    link = tmp_path / "trail"
    link.symlink_to(rail.parent, target_is_directory=True)
    monkeypatch.setenv("OPENASSIST_MEMWRITE_DIR", str(link))
    with pytest.raises(OSError):
        sw.safe_write("work/a.md", expected_sha256=sha, body="ours", trace_id="t-root")
    assert sorted(p.name for p in rail.parent.iterdir()) == ["provider-endpoints.json"], "a lock, a diff or a day file was made in the folder the link points at"
    assert path.read_bytes() == before
