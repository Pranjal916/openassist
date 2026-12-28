"""The installed spaces (`adapters/store.py`, migration 121): the manifest kept canonical."""

from __future__ import annotations

import itertools
import sqlite3

import pytest

from core.db import migrate as migrations
from core.spaces.adapters import store as store_mod
from core.spaces.domain.manifest import parse
from core.spaces.ports import StoreError
from tests.doubles import fresh_db
from tests.spaces.test_manifest import HOMELAB, MINIMAL


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture()
def spaces(db, monkeypatch):
    """The store over a fresh database, stamping each write one second after the one before."""
    clock = itertools.count(1_000, 1_000)
    monkeypatch.setattr(store_mod, "now_ms", lambda: next(clock))
    return store_mod.SqliteSpaces(lambda: migrations.connect(db))


def test_a_fresh_database_keeps_no_spaces(spaces):
    assert spaces.installed() == ()


def test_a_saved_space_reads_back_equal_with_its_source_and_time(spaces):
    spaces.save(parse(HOMELAB), "checked:homelab")
    (kept,) = spaces.installed()
    assert (kept.space, kept.source, kept.at_ms) == (parse(HOMELAB), "checked:homelab", 1_000)


def test_spaces_come_back_in_the_order_they_were_installed(spaces):
    for name in ("work", "homelab", "personal"):
        spaces.save(parse({**MINIMAL, "name": name}), f"checked:{name}")
    assert [kept.space.name for kept in spaces.installed()] == ["work", "homelab", "personal"]


def test_a_reinstall_replaces_the_space_and_moves_its_time(spaces):
    spaces.save(parse(MINIMAL), "checked:notes")
    spaces.save(parse({**MINIMAL, "title": "Notes v2"}), "package:abc")
    (kept,) = spaces.installed()
    assert (kept.space.title, kept.source, kept.at_ms) == ("Notes v2", "package:abc", 2_000)


def test_a_removal_forgets_one_space_and_says_whether_there_was_one(spaces):
    spaces.save(parse(MINIMAL), "checked:notes")
    spaces.save(parse(HOMELAB), "checked:homelab")
    assert spaces.remove("notes") is True and spaces.remove("notes") is False
    assert [kept.space.name for kept in spaces.installed()] == ["homelab"]


@pytest.mark.parametrize("keys_on", [True, False])
def test_a_removal_keeps_the_area_each_of_its_chats_was_filed_under_and_only_those(spaces, db, keys_on):
    """The chats' `space` goes NULL with the row where foreign keys are on; either way the area is written in the removal's own transaction, so a seal made later still reaches them."""
    from core.sessions import store as sessions_mod

    spaces.save(parse(HOMELAB), "checked:homelab")
    spaces.save(parse(MINIMAL), "checked:notes")
    conn = migrations.connect(db)
    mine, theirs, nowhere = (sessions_mod.create(conn, title=name).id for name in ("a", "b", "c"))
    with conn:
        conn.execute("UPDATE sessions SET space = 'homelab' WHERE id = ?", (mine,))
        conn.execute("UPDATE sessions SET space = 'notes' WHERE id = ?", (theirs,))
    if not keys_on:
        spaces = store_mod.SqliteSpaces(lambda: sqlite3.connect(db))
    assert spaces.remove("homelab")
    assert [tuple(row) for row in conn.execute("SELECT session_id, area FROM removed_space_chats")] == [(mine, "homelab")]
    assert spaces.remove("notes") and not spaces.remove("notes")
    assert {row[0]: row[1] for row in conn.execute("SELECT session_id, area FROM removed_space_chats")} == {mine: "homelab", theirs: "notes"}
    with conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (mine,))
    assert [row[0] for row in conn.execute("SELECT session_id FROM removed_space_chats")] == [theirs], "a chat's row goes with it"
    assert nowhere not in {row[0] for row in conn.execute("SELECT session_id FROM removed_space_chats")}


@pytest.mark.parametrize("keys_on", [True, False])
def test_a_removal_copies_the_seal_of_the_space_into_area_seals_and_a_space_the_owner_left_open_gets_none(spaces, db, keys_on):
    from core.spaces.adapters.layouts import SqliteLayouts
    from core.spaces.ports import Layout

    connect = (lambda: migrations.connect(db)) if keys_on else (lambda: sqlite3.connect(db))
    spaces = store_mod.SqliteSpaces(connect)
    spaces.save(parse(HOMELAB), "checked:homelab")
    spaces.save(parse(MINIMAL), "checked:notes")
    SqliteLayouts(lambda: migrations.connect(db)).keep("homelab", Layout(sealed=True))
    SqliteLayouts(lambda: migrations.connect(db)).keep("notes", Layout(sealed=False))
    conn = migrations.connect(db)
    assert spaces.remove("notes")
    assert conn.execute("SELECT area FROM area_seals").fetchall() == [], "an area the owner left open stays open"
    assert spaces.remove("homelab")
    assert [row[0] for row in conn.execute("SELECT area FROM area_seals")] == ["homelab"]


def test_a_removal_that_fails_keeps_the_space_its_layout_and_leaves_no_seal_behind(spaces, db):
    from core.spaces.adapters.layouts import SqliteLayouts
    from core.spaces.ports import Layout

    spaces.save(parse(HOMELAB), "checked:homelab")
    SqliteLayouts(lambda: migrations.connect(db)).keep("homelab", Layout(sealed=True))
    conn = migrations.connect(db)
    with conn:
        conn.execute("CREATE TRIGGER refuse_removal BEFORE DELETE ON spaces BEGIN SELECT RAISE(ABORT, 'refused'); END")
    with pytest.raises(StoreError, match="could not be removed"):
        spaces.remove("homelab")
    assert [kept.space.name for kept in spaces.installed()] == ["homelab"]
    assert conn.execute("SELECT COUNT(*) FROM area_seals").fetchone()[0] == 0, "the seal is copied in the removal's own transaction or not at all"


def test_a_source_the_store_cannot_name_is_refused_and_writes_nothing(spaces):
    with pytest.raises(StoreError, match="could not be written"):
        spaces.save(parse(MINIMAL), "")
    assert spaces.installed() == ()


@pytest.mark.parametrize("manifest", ["{not json", "[]", '{"name": "notes"}', '{"name": "other", "title": "T", "icon": "i", "memory": {"area": "a"}}',
                                      '{"name": "notes", "title": "T", "icon": "i", "memory": {"area": "a"}, "layout": 1}'])
def test_a_row_that_no_longer_parses_or_names_another_space_is_a_store_error(spaces, db, manifest):
    spaces.save(parse(MINIMAL), "checked:notes")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE spaces SET manifest = ? WHERE name = 'notes'", (manifest,))
    with pytest.raises(StoreError, match="the space notes is not whole"):
        spaces.installed()


def test_a_store_that_cannot_be_opened_or_has_no_table_is_a_store_error(tmp_path):
    bare = tmp_path / "bare.db"
    sqlite3.connect(bare).close()
    with pytest.raises(StoreError, match="could not be read"):
        store_mod.SqliteSpaces(lambda: sqlite3.connect(bare)).installed()


def test_removing_a_space_that_indexed_folders_says_the_text_of_its_files_stays(spaces, db):
    """The file index is walked for installed spaces only, so nothing clears a removed space's text. The removal lines say so; a space with no files says nothing of it."""
    from core.spaces.adapters.layouts import SqliteLayouts
    from core.spaces.app import removal

    spaces.save(parse({**MINIMAL, "name": "docs", "memory": {"area": "docs"}, "files": "filesystem"}), "checked:docs")
    spaces.save(parse(MINIMAL), "checked:notes")

    done = removal.remove(spaces, SqliteLayouts(lambda: migrations.connect(db)), "docs")
    assert done is not None and [line["kind"] for line in done["stays"]] == ["memory", "files"]
    assert "file index" in done["stays"][1]["says"] and "does not clear it" in done["stays"][1]["says"]
    plain = removal.remove(spaces, SqliteLayouts(lambda: migrations.connect(db)), "notes")
    assert plain is not None and [line["kind"] for line in plain["stays"]] == ["memory"]


def test_the_removal_line_for_a_sealed_space_says_its_area_stays_sealed_and_one_for_an_open_space_says_any_chat_can_read_it(spaces, db):
    from core.spaces.adapters.layouts import SqliteLayouts
    from core.spaces.app import removal
    from core.spaces.ports import Layout

    layouts = SqliteLayouts(lambda: migrations.connect(db))
    spaces.save(parse(HOMELAB), "checked:homelab")
    spaces.save(parse(MINIMAL), "checked:notes")
    layouts.keep("homelab", Layout(sealed=True))
    layouts.keep("notes", Layout(sealed=False))
    sealed, opened = removal.remove(spaces, layouts, "homelab"), removal.remove(spaces, layouts, "notes")
    assert "stays sealed" in sealed["stays"][0]["says"] and "any chat can read" not in sealed["stays"][0]["says"]
    assert "any chat can read" in opened["stays"][0]["says"] and "sealed" not in opened["stays"][0]["says"]


def test_a_layout_that_cannot_be_read_does_not_stop_the_removal_and_the_line_claims_nothing_about_who_reads_the_area(spaces):
    from core.spaces.app import removal

    class Unreadable:
        def of(self, space):
            raise StoreError("the space layout could not be read")

    spaces.save(parse(MINIMAL), "checked:notes")
    done = removal.remove(spaces, Unreadable(), "notes")
    assert done is not None and done["stays"][0]["says"] == "Its notes in the notes memory area."
    assert spaces.installed() == ()
