"""The index uses lineage's rule for `sources/`: anything under it (case-folded) is outside, whoever filed it."""

from __future__ import annotations

import pytest

from core.memory.adapters import index as index_mod
from core.memory.domain import lineage
from core.memory.domain import origins as origins_mod
from tests.doubles import fresh_db, write_note

UNCLAIMED = [
    "sources/retired-connector/1.md",   # a connector retired with files left on disk
    "sources/gmail/2026-08-15-x-abc.md",  # what the retired mail sync filed
    "sources/loose.md",                 # a file dropped straight under sources/
    "Sources/loose.md",                 # case-folded: the folder is macOS-insensitive
    "sources/gmail",                    # the slug as a FILE, not a directory
]


@pytest.mark.parametrize("path", UNCLAIMED)
def test_an_unclaimed_sources_path_is_never_store(path):
    assert index_mod.origin_for(path) == index_mod.UNCLAIMED_SOURCES_ORIGIN


@pytest.mark.parametrize("path", [
    "memory/2026-09-23.md",
    "memory/gmail/my-own-note.md",      # a slug folder the owner made themselves
    "gmail/2026-08-15-x.md",            # a slug outside sources/
])
def test_the_owners_own_notes_are_still_store(path):
    assert index_mod.origin_for(path) == index_mod.STORE_ORIGIN


@pytest.mark.parametrize("path,expected", [
    ("sources/retired-connector/1.md", True),
    ("sources/loose.md", True),
    ("Sources/loose.md", True),
    ("sources/gmail", True),
    ("sources/", True),
    ("memory/2026-09-23.md", False),
    ("memory/gmail/my-own-note.md", False),
    ("", False),
])
def test_lineage_and_origins_agree_on_what_counts_as_a_sources_path(path, expected):
    """One rule read from `origins`, not two copies that can drift."""
    assert origins_mod.is_source_path(path) is expected
    assert lineage.is_source_path(path) is expected


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note("sources/loose.md",
               "# loose\n- The retired connector's server moved to eu-west (zebrastripe) — web, 2026-09-20\n")
    write_note("notes/own.md",
               "# own\n- The owner prefers morning standups (quokka) — you, 2026-09-20\n")
    index_mod.reindex(conn)
    yield conn
    conn.close()


def test_a_loose_sources_file_contributes_no_claims(mem):
    paths = {row[0] for row in mem.execute("SELECT DISTINCT path FROM claims")}
    assert "notes/own.md" in paths, "the control note's claim must be indexed"
    assert "sources/loose.md" not in paths, (
        "an unclaimed sources/ file's claim lines must never become the owner's claims")


def test_a_loose_sources_file_is_no_store_search_hit(mem):
    assert [h.path for h in index_mod.search(mem, "zebrastripe")] == [], (
        "the default store-origin search must never return somebody else's words")
    assert [h.path for h in index_mod.search(mem, "quokka")] == ["notes/own.md"]
