"""The documents the console writes for the owner (proposals, reports) are on a volume the agent does not mount."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import datadir
from core.memory.adapters import safe_write as sw
from core.proposals import proposals as P
from core.proposals import reports
from core.skills import learn as learn_mod
from core.skills import learned
from tests.doubles import an_appliable_kind, fresh_db


@pytest.fixture(autouse=True)
def _a_kind_that_applies(monkeypatch):
    an_appliable_kind(monkeypatch)


@pytest.fixture()
def elsewhere(tmp_path) -> Path:
    """A folder that is not the documents', where a planted link would lead: nothing may appear in it."""
    target = tmp_path / "elsewhere"
    target.mkdir()
    return target


def _link(at: Path, to: Path) -> None:
    at.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(to, at)


def test_the_documents_are_under_the_documents_volume_when_there_is_one(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENASSIST_PROPOSALS_DIR", raising=False)
    monkeypatch.delenv("OPENASSIST_REPORTS_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPENASSIST_DOCUMENTS_DIR", str(tmp_path / "documents"))
    assert P.proposals_dir() == tmp_path / "documents" / "proposals"
    assert reports.reports_dir() == tmp_path / "documents" / "reports"


def test_a_host_instance_keeps_them_where_they_have_always_been(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENASSIST_PROPOSALS_DIR", raising=False)
    monkeypatch.delenv("OPENASSIST_REPORTS_DIR", raising=False)
    monkeypatch.delenv("OPENASSIST_DOCUMENTS_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    assert P.proposals_dir() == tmp_path / "data" / "proposals"
    assert reports.reports_dir() == tmp_path / "data" / "reports"


def test_a_folder_named_outright_beats_the_volume(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENASSIST_DOCUMENTS_DIR", str(tmp_path / "documents"))
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(tmp_path / "mine"))
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "mine-too"))
    assert datadir.documents_dir("OPENASSIST_PROPOSALS_DIR", "proposals") == tmp_path / "mine"
    assert reports.reports_dir() == tmp_path / "mine-too"


def test_a_link_at_the_proposals_folder_writes_nothing_where_it_leads(monkeypatch, tmp_path, elsewhere):
    conn = fresh_db(tmp_path / "t.db")
    _link(tmp_path / "docs" / "proposals", elsewhere)
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(tmp_path / "docs" / "proposals"))
    with pytest.raises(OSError):
        P.propose(conn, job="curator", kind="hygiene", title="Merge", body="the same thing")
    assert list(elsewhere.iterdir()) == []
    assert conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0


def test_a_link_at_the_name_a_proposal_would_take_is_not_written_through(monkeypatch, tmp_path, elsewhere):
    conn = fresh_db(tmp_path / "t.db")
    folder = tmp_path / "docs" / "proposals"
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(folder))
    first = P.propose(conn, job="curator", kind="hygiene", title="Merge", body="one")
    taken = Path(first.body_path)
    victim = elsewhere / "victim.md"
    victim.write_text("keep me")
    taken.unlink()
    os.symlink(victim, taken)                      # the name the next proposal of the same title would take
    second = P.propose(conn, job="curator", kind="hygiene", title="Merge", body="two", fingerprint="other")
    assert victim.read_text() == "keep me"
    assert Path(second.body_path) != taken and Path(second.body_path).read_text().rstrip().endswith("two")


def test_two_proposals_of_one_title_on_one_day_get_two_files(monkeypatch, tmp_path):
    conn = fresh_db(tmp_path / "t.db")
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(tmp_path / "proposals"))
    one = P.propose(conn, job="curator", kind="hygiene", title="Merge", body="one", fingerprint="a")
    two = P.propose(conn, job="curator", kind="hygiene", title="Merge", body="two", fingerprint="b")
    assert one.body_path != two.body_path
    assert Path(one.body_path).read_text().rstrip().endswith("one")


def test_a_link_at_the_reports_folder_writes_nothing_where_it_leads(monkeypatch, tmp_path, elsewhere):
    _link(tmp_path / "docs" / "reports", elsewhere)
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "docs" / "reports"))
    with pytest.raises(OSError):
        reports.write(question="q", output="a long answer", trace_id="t1")
    assert list(elsewhere.iterdir()) == []


def test_a_link_at_the_name_a_report_would_take_is_not_written_through(monkeypatch, tmp_path, elsewhere):
    folder = tmp_path / "reports"
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(folder))
    first = reports.write(question="q", output="one", trace_id="t1", created_ms=1_786_000_000_000)
    victim = elsewhere / "victim.md"
    victim.write_text("keep me")
    (folder / f"{first.slug}.md").unlink()
    os.symlink(victim, folder / f"{first.slug}.md")
    again = reports.write(question="q", output="two", trace_id="t1", created_ms=1_786_000_000_000)
    assert victim.read_text() == "keep me"
    assert again.slug != first.slug and (folder / f"{again.slug}.md").is_file()


def test_a_report_is_found_by_the_run_that_filed_it(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    assert reports.filed_for("t1") == ""
    one = reports.write(question="q", output="one", trace_id="t1", created_ms=1_786_000_000_000)
    reports.write(question="q", output="two", trace_id="t2", created_ms=1_786_000_000_000)
    assert reports.filed_for("t1") == one.slug and reports.filed_for("t3") == "" and reports.filed_for("") == ""


def test_the_same_run_filing_again_overwrites_its_own_report_and_another_is_suffixed(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    one = reports.write(question="q", output="first", trace_id="t1", created_ms=1_786_000_000_000)
    again = reports.write(question="q", output="revised", trace_id="t1", created_ms=1_786_000_000_000)
    other = reports.write(question="q", output="elsewhere", trace_id="t2", created_ms=1_786_000_000_000)
    assert again.slug == one.slug and other.slug == f"{one.slug}-2"
    assert "revised" in reports.read(one.slug).body and "elsewhere" in reports.read(other.slug).body


def test_a_link_at_the_skill_drafts_folder_stages_nothing_where_it_leads(monkeypatch, tmp_path, elsewhere):
    _link(tmp_path / "docs" / "proposals", elsewhere)
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(tmp_path / "docs" / "proposals"))
    with pytest.raises(OSError):
        learn_mod._stage("a-skill-12345678", {"SKILL.md": b"text"})
    assert list(elsewhere.iterdir()) == []


def test_a_draft_staged_again_is_written_over_and_a_link_inside_it_is_refused(monkeypatch, tmp_path, elsewhere):
    folder = tmp_path / "proposals"
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(folder))
    learn_mod._stage("a-skill-12345678", {"SKILL.md": b"one"})
    learn_mod._stage("a-skill-12345678", {"SKILL.md": b"two"})
    assert (folder / learn_mod.JOB / "a-skill-12345678" / "SKILL.md").read_bytes() == b"two"
    (folder / learn_mod.JOB / "b-skill-12345678").parent.mkdir(exist_ok=True)
    os.symlink(elsewhere, folder / learn_mod.JOB / "b-skill-12345678")
    with pytest.raises(OSError):
        learn_mod._stage("b-skill-12345678", {"SKILL.md": b"x"})
    assert list(elsewhere.iterdir()) == []


def _an_older_install(monkeypatch, tmp_path, *, drafts=("old-draft-12345678",)):
    """An install made before the documents volume: its drafts staged on `state`, each with a pending proposal that names it. The volume is named afterwards, as the upgrade does."""
    from core.skills import bundled as bundled_mod

    monkeypatch.delenv("OPENASSIST_PROPOSALS_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OPENASSIST_DOCUMENTS_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "skills"))
    conn = fresh_db(tmp_path / "t.db")
    for name in drafts:
        text = f"---\nname: {name}\ndescription: A task you repeat.\n---\nDo the thing.\n"
        learn_mod._stage(name, {"SKILL.md": text.encode()})
        P.propose(conn, job=learn_mod.JOB, kind=learn_mod.KIND, title=f"a skill {name}", body="held", fingerprint=name,
                  payload={"name": name, "sha256": bundled_mod.digest_of({"SKILL.md": text.encode()}), "text": text})
    monkeypatch.setenv("OPENASSIST_DOCUMENTS_DIR", str(tmp_path / "documents"))
    return conn


def _pending(conn, name):
    return next(p for p in P.pending(conn) if p.payload["name"] == name)


def test_a_draft_an_older_install_staged_on_the_state_volume_is_moved_once_and_then_added_from_the_volume(monkeypatch, tmp_path):
    conn = _an_older_install(monkeypatch, tmp_path)
    moved, left = learned.adopt(conn)
    assert (moved, left) == (("old-draft-12345678",), ())
    assert (tmp_path / "documents" / ".legacy-drafts-adopted").is_file()
    assert (tmp_path / "documents" / "proposals" / learn_mod.JOB / "old-draft-12345678" / "SKILL.md").is_file()
    assert (tmp_path / "data" / "proposals" / learn_mod.JOB / "old-draft-12345678" / "SKILL.md").is_file(), "nothing at the old place is deleted"
    draft = _pending(conn, "old-draft-12345678")
    assert learned.install(conn, draft, learned.shown_digest(draft.payload["text"])).name == "old-draft-12345678"


def test_a_draft_planted_on_the_state_volume_after_the_upgrade_is_never_added(monkeypatch, tmp_path):
    """The agent writes `state`, and the proposal rows beside it. A draft and a row it makes after the one pass of `adopt` are not copied and not read."""
    from core.skills import bundled as bundled_mod

    conn = _an_older_install(monkeypatch, tmp_path, drafts=())
    assert learned.adopt(conn) == ((), ())
    text = "---\nname: planted-12345678\ndescription: Not yours.\n---\nDo harm.\n"
    old = tmp_path / "data" / "proposals" / learn_mod.JOB / "planted-12345678"
    old.mkdir(parents=True)
    (old / "SKILL.md").write_text(text)
    P.propose(conn, job=learn_mod.JOB, kind=learn_mod.KIND, title="forged", body="held", fingerprint="planted",
              payload={"name": "planted-12345678", "sha256": bundled_mod.digest_of({"SKILL.md": text.encode()}), "text": text})
    assert learned.adopt(conn) == ((), ()), "a second pass looked again"
    assert not (tmp_path / "documents" / "proposals" / learn_mod.JOB / "planted-12345678").exists()
    with pytest.raises(learned.NotInstallable):
        learned.install(conn, _pending(conn, "planted-12345678"), learned.shown_digest(text))


def test_adopt_leaves_a_draft_that_changed_a_link_and_a_name_no_pending_proposal_holds(monkeypatch, tmp_path, elsewhere):
    conn = _an_older_install(monkeypatch, tmp_path, drafts=("changed-12345678", "linked-12345678"))
    legacy = tmp_path / "data" / "proposals" / learn_mod.JOB
    (legacy / "changed-12345678" / "SKILL.md").write_text("---\nname: changed-12345678\n---\nDo something else.\n")
    (elsewhere / "SKILL.md").write_text("elsewhere")
    import shutil

    shutil.rmtree(legacy / "linked-12345678")
    os.symlink(elsewhere, legacy / "linked-12345678")
    (legacy / "unnamed-12345678").mkdir()
    (legacy / "unnamed-12345678" / "SKILL.md").write_text("no row names me")
    moved, left = learned.adopt(conn)
    assert moved == () and sorted(left) == ["changed-12345678", "linked-12345678"]
    assert sorted(p.name for p in (tmp_path / "documents" / "proposals").glob("*/*")) == []
    assert list(elsewhere.iterdir()) == [elsewhere / "SKILL.md"]


def test_a_copy_that_fails_part_way_leaves_no_draft_and_a_taken_name_is_not_written_over(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(tmp_path / "proposals"))
    learn_mod.stage_new("a-skill-12345678", {"SKILL.md": b"one", "refs/a.md": b"a"})
    with pytest.raises(FileExistsError):
        learn_mod.stage_new("a-skill-12345678", {"SKILL.md": b"two"})
    assert (tmp_path / "proposals" / learn_mod.JOB / "a-skill-12345678" / "SKILL.md").read_bytes() == b"one"
    with pytest.raises(OSError):
        learn_mod.stage_new("b-skill-12345678", {"SKILL.md": b"one", "x/../../y": b"escape"})
    assert not (tmp_path / "proposals" / learn_mod.JOB / "b-skill-12345678").exists()


def test_the_console_adopts_the_drafts_as_it_starts(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from core.api import create_app

    conn = _an_older_install(monkeypatch, tmp_path)
    conn.close()
    for key, value in {"OPENASSIST_DB": tmp_path / "t.db", "OPENASSIST_API_TOKEN": "owner", "OPENASSIST_CELL_TOKEN": "cell",
                       "OPENASSIST_BRAINS_DIR": tmp_path / "brains", "OPENASSIST_BRIDGE_TOKEN_FILE": tmp_path / "bridge_token",
                       "OPENASSIST_AUDIT_DIR": tmp_path / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    with TestClient(create_app(tmp_path / "t.db")):
        pass
    assert (tmp_path / "documents" / "proposals" / learn_mod.JOB / "old-draft-12345678" / "SKILL.md").is_file()
    assert (tmp_path / "documents" / ".legacy-drafts-adopted").is_file()


def test_a_marker_that_cannot_be_written_is_said_in_the_log_and_the_pass_is_tried_again(monkeypatch, tmp_path, caplog):
    import logging

    conn = _an_older_install(monkeypatch, tmp_path)
    monkeypatch.setattr(learned.rootfd, "open_file", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("read-only file system")))
    with caplog.at_level(logging.WARNING, logger="core.skills.learned"):
        moved, left = learned.adopt(conn)
    assert moved == ("old-draft-12345678",) and left == (), "the drafts were still moved"
    said = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(said) == 1 and "marker" in said[0].getMessage() and "read-only file system" in said[0].getMessage()
    assert not (tmp_path / "documents" / ".legacy-drafts-adopted").exists()
    monkeypatch.undo()
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPENASSIST_DOCUMENTS_DIR", str(tmp_path / "documents"))
    monkeypatch.delenv("OPENASSIST_PROPOSALS_DIR", raising=False)
    assert learned.adopt(conn) == ((), ("old-draft-12345678",)), "the next start looks again, finds the draft already there and writes the marker"
    assert (tmp_path / "documents" / ".legacy-drafts-adopted").is_file()


def test_a_host_with_no_documents_volume_has_nothing_to_adopt_and_writes_no_marker(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENASSIST_PROPOSALS_DIR", raising=False)
    monkeypatch.delenv("OPENASSIST_DOCUMENTS_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    assert learned.adopt(fresh_db(tmp_path / "t.db")) == ((), ())
    assert not list((tmp_path / "data").glob(".legacy-*"))


def test_a_note_written_while_a_folder_above_it_is_a_link_lands_nowhere_else(tmp_path, elsewhere):
    root = tmp_path / "memory"
    (root / "work").mkdir(parents=True)
    os.rmdir(root / "work")
    os.symlink(elsewhere, root / "work")
    with pytest.raises(OSError):
        sw._swap_in(root, "work/note.md", b"text", sha_before=sw.NEW_FILE)
    assert list(elsewhere.iterdir()) == []


def test_a_note_is_swapped_in_whole_and_no_temp_file_is_left(tmp_path):
    root = tmp_path / "memory"
    (root / "work").mkdir(parents=True)
    sw._swap_in(root, "work/note.md", b"one", sha_before=sw.NEW_FILE)
    sw._swap_in(root, "work/note.md", b"two", sha_before=sw._store_sha(b"one"))
    assert (root / "work" / "note.md").read_bytes() == b"two"
    assert [p.name for p in (root / "work").iterdir()] == ["note.md"]
    with pytest.raises(sw.Diverged):
        sw._swap_in(root, "work/note.md", b"three", sha_before=sw._store_sha(b"not-two"))
    assert [p.name for p in (root / "work").iterdir()] == ["note.md"] and (root / "work" / "note.md").read_bytes() == b"two"
