"""The index's second clock: a row records WHAT a file said and WHICH indexer read it."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from core.db import migrate as migrations
from core.memory.adapters import index as index_mod
from core.memory.adapters import store
from tests.doubles import fresh_db, write_note

REPO = Path(__file__).resolve().parent.parent.parent

#: Every module that writes a `notes` row from the content of a note.
WRITERS = {
    "core/memory/adapters/index.py": "reindex and upsert — the passes over the memory folder",
}

#: Statements that touch `notes` without being an indexer, with the reason each is not one.
EXEMPT: dict[str, str] = {}

#: Columns that say WHICH row this is or WHEN we touched it — not what the file said.
#: Re-reading a file cannot improve any of them, so they are outside the clock.
BOOKKEEPING = {"ns", "path", "origin", "indexed_ts", "indexer_stamp", "origin_sha256"}

_INSERT = re.compile(r"INSERT\s+INTO\s+notes\s*\(([^)]*)\)", re.I)
_SET = re.compile(r"\bSET\s+(.*?)(?:\s+WHERE\b|$)", re.I | re.S)


def _split_top_level(text: str) -> list[str]:
    """Split on commas outside parentheses: `created_ts = COALESCE(notes.created_ts,
    excluded.created_ts)` is one assignment."""
    out, depth, current = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(current)
            current = ""
        else:
            current += ch
    out.append(current)
    return [part.strip() for part in out if part.strip()]


def _statements(path: Path) -> list[tuple[str, set[str]]]:
    """Every `notes` write in one module, as (statement, the columns it fills)."""
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        sql = node.value
        if not re.search(r"(INSERT\s+INTO|UPDATE)\s+notes\b", sql, re.I):
            continue
        columns: set[str] = set()
        for match in _INSERT.finditer(sql):
            columns |= {c.strip() for c in _split_top_level(match.group(1))}
        for match in _SET.finditer(sql):
            columns |= {a.split("=")[0].strip() for a in _split_top_level(match.group(1))}
        found.append((sql, columns))
    return found


def _indexing_statements(path: Path) -> list[tuple[str, set[str]]]:
    """The subset that is an ACT OF INDEXING: a statement filling at least one column from the file's own content."""
    return [(sql, columns) for sql, columns in _statements(path)
            if columns - BOOKKEEPING]


def test_every_writer_of_a_notes_row_is_classified():
    writers = set()
    for path in REPO.glob("core/**/*.py"):
        rel = str(path.relative_to(REPO))
        if _indexing_statements(path):
            writers.add(rel)
    unclassified = writers - set(WRITERS) - set(EXEMPT)
    assert not unclassified, (
        f"{sorted(unclassified)} writes a `notes` row and is neither in WRITERS (so it "
        f"stamps) nor in EXEMPT (with a reason it does not have to). A row written by an "
        f"unstamped writer is invisible to the next backfill, which is the whole defect."
    )
    assert set(WRITERS) <= writers, (
        f"{sorted(set(WRITERS) - writers)} is listed as a notes writer and no longer "
        f"writes one. A census that names files that do not exist stops being read."
    )


@pytest.mark.parametrize("module", sorted(WRITERS))
def test_a_writer_fills_exactly_the_columns_the_stamp_covers(module):
    """A new file-derived column in a writer's SQL but not in `FILE_DERIVED_COLUMNS` fails."""
    statements = _indexing_statements(REPO / module)
    assert statements, f"{module} is listed as a notes writer and writes no notes"
    for sql, columns in statements:
        derived = columns - BOOKKEEPING
        assert derived == set(index_mod.FILE_DERIVED_COLUMNS), f'{module} fills {sorted(derived)} from the file'


@pytest.mark.parametrize("module", sorted(WRITERS))
def test_a_writer_records_which_indexer_wrote_the_row(module):
    for sql, columns in _indexing_statements(REPO / module):
        assert "indexer_stamp" in columns, f'{module} writes a notes row without saying which indexer produced it.'


def test_the_stamp_moves_when_the_column_set_does():
    """A stamp computed from something other than the tuple (a constant, a version string) would heal nothing."""
    import hashlib

    def stamp_for(columns, revision):
        return hashlib.sha256(
            ("|".join(columns) + f"|r{revision}").encode()).hexdigest()[:12]

    live = index_mod.INDEXER_STAMP
    assert stamp_for(index_mod.FILE_DERIVED_COLUMNS, index_mod._EXTRACTOR_REVISION) == live
    assert stamp_for((*index_mod.FILE_DERIVED_COLUMNS, "summary"),
                     index_mod._EXTRACTOR_REVISION) != live
    assert stamp_for(index_mod.FILE_DERIVED_COLUMNS,
                     index_mod._EXTRACTOR_REVISION + 1) != live


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note("work/sprint.md", "Sprint planning moved to Thursdays.")
    write_note("work/deploy.md", "Deployment runbook for the gateway.")
    index_mod.reindex(conn)
    return conn


def test_an_unchanged_file_is_still_skipped(brain):
    """Two clocks means two conditions, not none: a second reindex over an untouched brain still reads nothing."""
    again = index_mod.reindex(brain)
    assert again["unchanged"] == 2
    assert again["restamped"] == 0
    assert again["updated"] == 0


def test_a_row_an_older_indexer_wrote_is_re_read_without_force(brain):
    """A column the file could fill is empty behind an unchanged hash; an ORDINARY reindex has to heal it."""
    write_note("work/tagged.md", "A note about the gateway.", tags=tuple(["infra"]))
    index_mod.reindex(brain)
    assert brain.execute("SELECT tags FROM notes WHERE path = 'work/tagged.md'"
                         ).fetchone()["tags"] == "infra"

    brain.execute("UPDATE notes SET tags = NULL, indexer_stamp = 'older' "
                  "WHERE path = 'work/tagged.md'")
    brain.commit()

    summary = index_mod.reindex(brain)
    assert brain.execute("SELECT tags FROM notes WHERE path = 'work/tagged.md'"
                         ).fetchone()["tags"] == "infra", (
        "the row was written by an older indexer and the file never changed")
    assert summary["restamped"] == 1
    assert summary["updated"] == 0, 'a file that did not change is not an edit'


def test_a_healed_row_is_not_re_read_again(brain):
    """The backfill happens ONCE per indexer generation, not on every reindex."""
    brain.execute("UPDATE notes SET indexer_stamp = NULL")
    brain.commit()
    healed = index_mod.reindex(brain)
    assert healed["restamped"] == 2 and healed["updated"] == 0

    again = index_mod.reindex(brain)
    assert again["unchanged"] == 2 and again["restamped"] == 0 and again["updated"] == 0


def test_the_content_clock_alone_cannot_heal_it(brain):
    """Why a second clock was needed: the stamp says current and the broken row stays broken."""
    write_note("work/tagged.md", "A note about the gateway.", tags=tuple(["infra"]))
    index_mod.reindex(brain)

    brain.execute("UPDATE notes SET tags = NULL WHERE path = 'work/tagged.md'")
    brain.commit()

    summary = index_mod.reindex(brain)
    assert brain.execute("SELECT tags FROM notes WHERE path = 'work/tagged.md'"
                         ).fetchone()["tags"] is None
    assert summary["unchanged"] == 3 and summary["restamped"] == 0


def test_an_edited_file_is_still_an_update_not_a_restamp(brain):
    """The two counters stay distinguishable, or the backfill report stops meaning anything."""
    write_note("work/sprint.md", "Sprint planning moved to Wednesdays.")
    summary = index_mod.reindex(brain)
    assert summary["updated"] == 1
    assert summary["restamped"] == 0


def test_a_new_row_carries_the_stamp_of_the_indexer_that_wrote_it(brain):
    write_note("work/fresh.md", "Something new.")
    index_mod.reindex(brain)
    row = brain.execute("SELECT indexer_stamp FROM notes WHERE path = 'work/fresh.md'"
                        ).fetchone()
    assert row["indexer_stamp"] == index_mod.INDEXER_STAMP


def test_every_pre_existing_row_is_stale_by_construction(brain):
    """NULL is not "unknown, leave it alone"; it is "written before anybody was counting", which is stale."""
    brain.execute("UPDATE notes SET indexer_stamp = NULL")
    brain.commit()
    summary = index_mod.reindex(brain)
    assert summary["restamped"] == 2
    assert brain.execute(
        "SELECT COUNT(*) c FROM notes WHERE indexer_stamp IS NOT ?",
        (index_mod.INDEXER_STAMP,)).fetchone()["c"] == 0


def test_an_unexplained_mass_disappearance_trips_the_wire(brain, tmp_path):
    """Files vanishing WITHOUT the product's hand (an unmounted volume, a wrong
    `OPENASSIST_MEMORY_DIR`) present as "every note is gone": refused whole, nothing removed."""
    write_note("work/third.md", "A third note, so the wipe rule applies.")
    index_mod.reindex(brain)
    for path in list((store.root() / "work").glob("*.md")):
        path.rename(tmp_path / f"lost-{path.name}")
    summary = index_mod.reindex(brain)
    assert summary["refused"], "three of three notes vanished unexplained and nothing refused"
    assert brain.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 3


def test_upsert_and_remove_index_one_note_without_walking_the_namespace(brain):
    """The row says what the file says, carries the stamp, re-reads its origin off the path on every write."""
    path = store.root() / "work" / "one.md"
    path.write_text("---\ntitle: One\ntags: [infra]\n---\nfirst\n", encoding="utf-8")
    index_mod.upsert(brain, "work/one.md")
    row = brain.execute("SELECT sha256, tags, indexer_stamp, origin FROM notes "
                        "WHERE path='work/one.md'").fetchone()
    assert row["sha256"] == store.read("work/one.md").sha256
    assert row["tags"] == "infra" and row["indexer_stamp"] == index_mod.INDEXER_STAMP

    brain.execute("UPDATE notes SET origin = 'connector:x' WHERE path = 'work/one.md'")
    brain.commit()
    path.write_text("---\ntitle: One\ntags: [infra, edited]\n---\nsecond\n", encoding="utf-8")
    index_mod.upsert(brain, "work/one.md")
    row = brain.execute("SELECT tags, origin FROM notes WHERE path='work/one.md'").fetchone()
    assert row["tags"] == "infra,edited" and row["origin"] == "store", (
        "an origin a row claims and its path does not is corrected on the next write")
    assert index_mod.reindex(brain)["unchanged"] == 3, "upsert left nothing to re-read"

    path.unlink()
    index_mod.remove(brain, "work/one.md")
    assert brain.execute("SELECT COUNT(*) FROM notes WHERE path='work/one.md'").fetchone()[0] == 0
    assert index_mod.reindex(brain)["removed"] == 0


def test_a_note_a_sibling_indexer_landed_first_is_updated_not_died_on(tmp_path, monkeypatch):
    """With a plain INSERT this raises `sqlite3.IntegrityError` out of `reindex`."""
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "data" / "openassist.db"))
    write_note("sources/gmail/one.md", "A message that two passes both saw.")
    conn = fresh_db(tmp_path / "data" / "openassist.db")
    sibling = migrations.connect(tmp_path / "data" / "openassist.db")

    real_origin_for = index_mod.origin_for
    landed: list[str] = []

    def _sibling_lands_first(path: str) -> str:
        # Evaluated after `existing` was read and before this pass's INSERT runs — the exact window the race
        # lives in.
        if path not in landed:
            landed.append(path)
            with sibling:
                sibling.execute(
                    "INSERT INTO notes (ns, path, title, body, sha256, bytes, created_ts, "
                    "indexed_ts, origin, tags, indexer_stamp) "
                    "VALUES ('memory', ?, 'sibling', 'sibling body', 'abc', 12, 1, 1, "
                    "'connector:gmail', NULL, 'older')", (path,))
        return real_origin_for(path)

    monkeypatch.setattr(index_mod, "origin_for", _sibling_lands_first)
    summary = index_mod.reindex(conn)

    rows = conn.execute("SELECT title, origin, indexer_stamp FROM notes "
                        "WHERE path = 'sources/gmail/one.md'").fetchall()
    assert len(rows) == 1, "the race left two rows, or none"
    assert rows[0]["title"] != "sibling", "this pass's content did not land"
    assert rows[0]["indexer_stamp"] == index_mod.INDEXER_STAMP
    # Origin is read off the path by whichever pass wrote last, so the race cannot leave a
    # stranger's words labelled as the owner's.
    assert rows[0]["origin"] == index_mod.UNCLAIMED_SOURCES_ORIGIN
    assert summary["refused"] == []
