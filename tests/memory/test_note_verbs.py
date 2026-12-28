"""`delete_note` and `move_note`: the model's two ways to remove or relocate a whole note."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import folder
from core.memory.adapters import revert as revert_mod
from core.memory.adapters import safe_write as sw
from core.memory.adapters import looptools as memtools
from core.types import FailedAnswer
from tests.doubles import write_note

NOTE = "# Ada\n- Ada runs the pilot — you, chat, 2026-09-21\n"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    (tmp_path / "audit").mkdir()
    write_note("MEMORY.md", "# MEMORY\n- The NAS is wrenlow — owner, chat, 2026-09-20\n")
    write_note("PERSONA.md", "Be brief.\n")
    write_note("memory/people/ada.md", NOTE)
    write_note("sources/gmail/m1.md", "synced mail\n")
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _delete(conn, **args):
    return memtools.handle("delete_note", args, conn=conn, trace_id="trace-del", lineage="own")


def _move(conn, **args):
    return memtools.handle("move_note", args, conn=conn, trace_id="trace-mv", lineage="own")


def _exists(path: str) -> bool:
    try:
        folder.read(path)
    except FileNotFoundError:
        return False
    return True


def test_both_verbs_are_held_for_a_card_with_the_gateways_argument_names():
    from core.security import rails

    for name in ("delete_note", "move_note"):
        assert name in rails.effective()[0]["irreversible_tools"], (
            f"{name} is not held for a card in config/policy.json irreversible_tools")
    specs = {s["function"]["name"]: s["function"]["parameters"] for s in memtools.SPECS}
    assert set(specs["delete_note"]["properties"]) == {"path", "why"}
    assert set(specs["move_note"]["properties"]) == {"path", "to_path", "to_ns", "why"}


def test_delete_removes_the_note_and_is_undone_by_its_trace(mem):
    result = _delete(mem, path="memory/people/ada.md", why="duplicate")
    assert not isinstance(result, FailedAnswer), result
    assert not _exists("memory/people/ada.md")
    revert_mod.revert_trace(mem, "trace-del")
    assert folder.read("memory/people/ada.md") == NOTE


@pytest.mark.parametrize("path", ["MEMORY.md", "./memory.md", "PERSONA.md", "sources/gmail/m1.md",
                                  "../outside.md"])
def test_delete_refuses_head_files_sources_and_the_outside(mem, path):
    result = _delete(mem, path=path)
    assert isinstance(result, FailedAnswer), result
    assert _exists("MEMORY.md") and _exists("PERSONA.md") and _exists("sources/gmail/m1.md")


def test_delete_of_a_missing_note_is_a_plain_failure(mem):
    result = _delete(mem, path="memory/people/nobody.md")
    assert isinstance(result, FailedAnswer)
    assert "nobody.md" in result


def test_move_carries_the_bytes_and_one_revert_puts_it_back(mem):
    before = (folder.read("memory/people/ada.md"))
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/ada-l.md")
    assert not isinstance(result, FailedAnswer), result
    assert not _exists("memory/people/ada.md")
    assert folder.read("memory/people/ada-l.md") == before
    revert_mod.revert_trace(mem, "trace-mv")
    assert folder.read("memory/people/ada.md") == before
    # `revert` undoes the move's create side by unlinking: the destination note is
    # gone entirely, never left as an empty file.
    assert not _exists("memory/people/ada-l.md")


def test_move_into_its_own_namespace_is_accepted_and_another_is_refused(mem):
    assert not isinstance(_move(mem, path="memory/people/ada.md", to_ns="memory",
                                to_path="memory/ada.md"), FailedAnswer)
    other = _move(mem, path="memory/ada.md", to_ns="personal", to_path="memory/ada2.md")
    assert isinstance(other, FailedAnswer)
    assert _exists("memory/ada.md") and not _exists("memory/ada2.md")


@pytest.mark.parametrize("src,dst", [
    ("MEMORY.md", "memory/x.md"), ("PERSONA.md", "memory/x.md"),
    ("memory/people/ada.md", "MEMORY.md"), ("memory/people/ada.md", "PERSONA.md"),
    ("sources/gmail/m1.md", "memory/x.md"), ("memory/people/ada.md", "sources/gmail/x.md"),
    ("memory/people/ada.md", "../outside.md"), ("../outside.md", "memory/x.md"),
])
def test_move_refuses_head_files_sources_and_the_outside(mem, src, dst):
    result = _move(mem, path=src, to_path=dst)
    assert isinstance(result, FailedAnswer), result
    assert folder.read("memory/people/ada.md") == NOTE
    assert folder.read("MEMORY.md").startswith("# MEMORY")
    assert not _exists("memory/x.md")


def test_move_refuses_an_existing_destination_and_overwrites_nothing(mem):
    write_note("memory/people/bob.md", "# Bob\n")
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/bob.md")
    assert isinstance(result, FailedAnswer)
    assert folder.read("memory/people/ada.md") == NOTE
    assert folder.read("memory/people/bob.md") == "# Bob\n"


def test_move_of_a_missing_source_is_a_plain_failure(mem):
    result = _move(mem, path="memory/people/nobody.md", to_path="memory/x.md")
    assert isinstance(result, FailedAnswer)
    assert not _exists("memory/x.md")


def test_a_failed_delete_after_the_write_leaves_no_half_move(mem, monkeypatch):
    real_delete = sw.safe_delete

    def fail_on_source(relative, **kwargs):
        if relative == "memory/people/ada.md":
            raise sw.SafeWriteError("injected: the source could not be removed")
        return real_delete(relative, **kwargs)

    monkeypatch.setattr(sw, "safe_delete", fail_on_source)
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/ada-l.md")
    assert isinstance(result, FailedAnswer)
    assert folder.read("memory/people/ada.md") == NOTE
    assert not _exists("memory/people/ada-l.md"), "the destination write was not taken back"


def test_a_source_that_changed_after_it_was_read_keeps_the_copy(mem, monkeypatch):
    real_write = sw.safe_write

    def edit_then_write(relative, **kwargs):
        receipt = real_write(relative, **kwargs)
        write_note("memory/people/ada.md", NOTE + "- a late edit — owner, 2026-10-11\n")
        return receipt

    monkeypatch.setattr(sw, "safe_write", edit_then_write)
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/ada-l.md")
    assert isinstance(result, FailedAnswer)
    assert "late edit" in folder.read("memory/people/ada.md")
    # The source holds different bytes than the move read, so the take-back keeps the copy: the code cannot
    # tell a late edit (a superset of the read bytes, like this one) from a recreation (wholly other bytes),
    # and deleting the copy would lose the read bytes in the latter case.
    assert folder.read("memory/people/ada-l.md") == NOTE
    assert "memory/people/ada.md" in result and "memory/people/ada-l.md" in result


def test_a_lineage_label_moves_with_its_claim(mem):
    labelled = "# Ada\n- Ada runs it — you, chat, 2026-09-21 [tainted-derived]\n"
    write_note("memory/people/lab.md", labelled)
    before = folder.read("memory/people/lab.md")
    _move(mem, path="memory/people/lab.md", to_path="memory/people/lab2.md")
    assert folder.read("memory/people/lab2.md") == before


def test_a_delete_that_fails_after_the_unlink_keeps_the_note_at_the_destination(mem,
                                                                                monkeypatch):
    """`safe_delete` can raise after it unlinked (the commit record failing); the copy must stay."""
    real_delete = sw.safe_delete

    def unlink_then_fail(relative, **kwargs):
        real_delete(relative, **kwargs)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sw, "safe_delete", unlink_then_fail)
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/ada-l.md")
    assert isinstance(result, FailedAnswer)
    assert "memory/people/ada-l.md" in result
    assert "do not revert this run" in result
    assert folder.read("memory/people/ada-l.md") == NOTE


def test_a_double_failure_says_what_is_on_disk(mem, monkeypatch):
    def always_fail(relative, **kwargs):
        raise sw.SafeWriteError("injected")

    monkeypatch.setattr(sw, "safe_delete", always_fail)
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/ada-l.md")
    assert isinstance(result, FailedAnswer)
    assert "Nothing was written" not in result
    assert "memory/people/ada.md" in result and "memory/people/ada-l.md" in result
    # The take-back may itself have unlinked before failing, so the message must not claim
    # both files exist — it names both paths and says the note may be at either, or both.
    assert "both files exist" not in result
    assert "either path, or both" in result
    assert folder.read("memory/people/ada.md") == NOTE
    assert folder.read("memory/people/ada-l.md") == NOTE


def test_pending_head_is_never_a_source_or_a_destination(mem):
    assert isinstance(_move(mem, path="memory/people/ada.md", to_path="PENDING-HEAD.md"),
                      FailedAnswer)
    assert not _exists("PENDING-HEAD.md"), "a move created the held-candidate file"
    write_note("PENDING-HEAD.md", "- a held candidate — curation, 2026-10-01\n")
    assert isinstance(_move(mem, path="PENDING-HEAD.md", to_path="memory/x.md"), FailedAnswer)
    assert isinstance(_delete(mem, path="PENDING-HEAD.md"), FailedAnswer)
    assert _exists("PENDING-HEAD.md") and not _exists("memory/x.md")


def test_a_symlink_is_refused_so_the_card_names_the_file_that_changes(mem, tmp_path):
    root = tmp_path / "memory"
    (root / "alias.md").symlink_to(root / "memory" / "people" / "ada.md")
    (root / "linkdir").symlink_to(root / "memory" / "people")
    assert isinstance(_delete(mem, path="alias.md"), FailedAnswer)
    assert isinstance(_delete(mem, path="linkdir/ada.md"), FailedAnswer)
    assert isinstance(_move(mem, path="alias.md", to_path="memory/x.md"), FailedAnswer)
    assert isinstance(_move(mem, path="memory/people/ada.md", to_path="linkdir/z.md"),
                      FailedAnswer)
    assert folder.read("memory/people/ada.md") == NOTE
    assert not (root / "memory" / "people" / "z.md").exists()


def test_an_absolute_spelling_of_a_symlink_is_refused(mem, tmp_path):
    """An absolute spelling would never meet the link it passes through while the card names the
    link and the verb acts on the target: refused outright."""
    root = tmp_path / "memory"
    (root / "alias.md").symlink_to(root / "memory" / "people" / "ada.md")
    with pytest.raises(folder.MemoryFileRefused):
        folder.verb_path(str(root / "alias.md"))
    assert isinstance(_move(mem, path=str(root / "alias.md"), to_path="memory/y.md"),
                      FailedAnswer)
    assert isinstance(_delete(mem, path=str(root / "alias.md")), FailedAnswer)
    assert folder.read("memory/people/ada.md") == NOTE
    assert not _exists("memory/y.md")


def test_a_dotdot_spelling_is_refused_before_the_symlink_walk(mem, tmp_path):
    """`normpath` collapses `..` before the walk, so `linkdir/../x.md` would never see the link it traverses."""
    root = tmp_path / "memory"
    (root / "linkdir").symlink_to(root / "memory" / "people")
    with pytest.raises(folder.MemoryFileRefused):
        folder.verb_path("linkdir/../x.md")
    assert isinstance(_move(mem, path="linkdir/../people/ada.md", to_path="memory/y.md"), FailedAnswer)
    assert isinstance(_delete(mem, path="memory/people/../people/ada.md"), FailedAnswer)
    assert not _exists("memory/y.md")
    assert folder.read("memory/people/ada.md") == NOTE


def test_a_recreated_source_keeps_the_copy_and_names_both_paths(mem, monkeypatch):
    """The take-back checks the source still holds the bytes the move read, not just that it exists."""
    real_delete = sw.safe_delete
    recreated = "# Ada\n- a different note lives here now — owner, chat, 2026-10-12\n"

    def recreate_then_fail(relative, **kwargs):
        if relative == "memory/people/ada.md":
            write_note("memory/people/ada.md", recreated)
            raise sw.SafeWriteError("injected: the source changed under the move")
        return real_delete(relative, **kwargs)

    monkeypatch.setattr(sw, "safe_delete", recreate_then_fail)
    result = _move(mem, path="memory/people/ada.md", to_path="memory/people/ada-l.md")
    assert isinstance(result, FailedAnswer)
    assert "memory/people/ada.md" in result and "memory/people/ada-l.md" in result
    assert folder.read("memory/people/ada.md") == recreated
    assert folder.read("memory/people/ada-l.md") == NOTE


@pytest.mark.parametrize("path", [".obsidian/app.md", "memory/.hidden.md", ".git/x.md",
                                  "memory/people/ada.txt", "memory/people"])
def test_hidden_and_non_note_paths_are_refused_by_both_verbs(mem, path):
    (mem_dir := folder.store.root() / ".obsidian").mkdir(exist_ok=True)
    for target in (".obsidian/app.md", "memory/.hidden.md", "memory/people/ada.txt"):
        (folder.store.root() / target).write_text("x", encoding="utf-8")
    assert isinstance(_delete(mem, path=path), FailedAnswer)
    assert isinstance(_move(mem, path=path, to_path="memory/y.md"), FailedAnswer)
    assert isinstance(_move(mem, path="memory/people/ada.md", to_path=path), FailedAnswer)
    assert mem_dir.is_dir() and not _exists("memory/y.md")
