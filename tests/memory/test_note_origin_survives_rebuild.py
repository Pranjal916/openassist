"""A rebuilt index has to remember which notes are somebody else's words."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.memory.adapters import index as index_mod
from core.memory.domain import origins as origins_mod
from tests.doubles import fresh_db, write_note

REPO = Path(__file__).resolve().parent.parent.parent

SOURCE = "sources/gmail/2026-08-15-your-new-subscription-1a0041cc.md"
SOURCE_BODY = "Thank you for setting up a new auto-delivery with Subscribe & Save."


@pytest.fixture
def rebuilt(tmp_path, monkeypatch):
    """A folder on disk holding one source note and two the owner wrote."""
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note(SOURCE, SOURCE_BODY)
    write_note("memory/gmail/my-own-note.md", "What I decided about the Amazon subscription.")
    write_note("memory/2026-09-23.md", "- Sprint planning moved to Thursdays — you, chat, 2026-09-23")
    index_mod.reindex(conn)
    return conn


def _origins(conn) -> dict[str, str]:
    return {row["path"]: row["origin"] for row in conn.execute("SELECT path, origin FROM notes")}


def test_a_rebuilt_index_remembers_which_notes_a_stranger_wrote(rebuilt):
    """Before the fix both rows here came back `store`. A source is never `store`, and it is not a memory claim."""
    assert _origins(rebuilt)[SOURCE] == index_mod.UNCLAIMED_SOURCES_ORIGIN
    assert rebuilt.execute("SELECT COUNT(*) FROM claims WHERE path = ?", (SOURCE,)).fetchone()[0] == 0


def test_the_owners_own_note_is_still_his_even_in_a_folder_named_for_a_connector(rebuilt):
    """Only `sources/` is somebody else's. A `gmail` folder the owner makes elsewhere is theirs."""
    origins = _origins(rebuilt)
    assert origins["memory/gmail/my-own-note.md"] == index_mod.STORE_ORIGIN
    assert origins["memory/2026-09-23.md"] == index_mod.STORE_ORIGIN


def test_a_second_reindex_does_not_relabel_anything(rebuilt):
    before = _origins(rebuilt)
    index_mod.reindex(rebuilt, force=True)
    assert _origins(rebuilt) == before


def test_upsert_stamps_the_same_origin_as_reindex(rebuilt):
    """The other writer: a note first indexed through `upsert` says the same as one the full pass inserted."""
    second = "sources/gmail/2026-08-16-second-message-1a0041dd.md"
    write_note(second, "A second message.")
    index_mod.upsert(rebuilt, second)
    assert _origins(rebuilt)[second] == index_mod.UNCLAIMED_SOURCES_ORIGIN


@pytest.mark.parametrize("path,expected", [
    ("sources/gmail/2026-08-15-x-abc.md", True),
    ("sources/anything/x.md", True),
    ("Sources/Gmail/x.md", True),                # the memory folder is case-insensitive on macOS
    ("gmail/2026-08-15-x-abc.md", False),        # a folder named for a vendor, outside `sources/`
    ("memory/2026-09-23.md", False),             # an ordinary note
    ("", False),
])
def test_the_derivation_asks_the_shallowest_question_that_can_be_right(path, expected):
    assert origins_mod.is_source_path(path) is expected
    assert index_mod.origin_for(path) == (index_mod.UNCLAIMED_SOURCES_ORIGIN if expected else index_mod.STORE_ORIGIN)
