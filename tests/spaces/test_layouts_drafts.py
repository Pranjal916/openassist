"""The owner's layout of a space and the drafts of spaces asked for (`adapters/layouts.py`, `adapters/drafts.py`, migration 132), and the patch that
changes a layout (`app/layout.py`). The database is the product's own migrated one; a row that no longer reads back whole is a `StoreError`."""

from __future__ import annotations

import sqlite3

import pytest

from core.db import migrate as migrations
from core.spaces.adapters.drafts import SqliteDrafts
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app import layout as laying
from core.spaces.domain.manifest import parse
from core.spaces.ports import Draft, Layout, StoreError
from tests.doubles import fresh_db
from tests.spaces.test_manifest import HOMELAB


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture()
def connect(db):
    return lambda: migrations.connect(db)


@pytest.fixture()
def kept(connect):
    store = SqliteSpaces(connect)
    store.save(parse(HOMELAB), "checked:homelab")
    return store.installed()[0]


def test_a_layout_is_kept_one_per_space_and_replaced_by_the_next(connect, kept):
    layouts = SqliteLayouts(connect)
    assert layouts.all() == {}
    layouts.keep("homelab", Layout(("hosts",), "Rack"))
    layouts.keep("homelab", Layout((), ""))
    assert layouts.all() == {"homelab": Layout((), "")}
    layouts.keep("homelab", Layout(("hosts", "asks:"), "Rack"))
    assert layouts.all()["homelab"] == Layout(("hosts", "asks:"), "Rack")


def test_a_layout_of_a_space_that_is_not_kept_is_refused(connect):
    with pytest.raises(StoreError):
        SqliteLayouts(connect).keep("nowhere", Layout(("x",), ""))


def test_a_layout_goes_with_its_space(connect, kept):
    SqliteLayouts(connect).keep("homelab", Layout(("hosts",), "Rack"))
    assert SqliteSpaces(connect).remove("homelab") is True
    assert SqliteLayouts(connect).all() == {}


def test_a_layout_row_that_does_not_read_whole_is_a_store_error_not_a_default(db, connect, kept):
    SqliteLayouts(connect).keep("homelab", Layout(("hosts",), ""))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE space_layouts SET hide = '{\"a\":1}'")
    with pytest.raises(StoreError, match="homelab"):
        SqliteLayouts(connect).all()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE space_layouts SET hide = 'not json'")
    with pytest.raises(StoreError):
        SqliteLayouts(connect).all()


def test_drafts_are_kept_by_name_read_since_a_time_and_aged_out(connect):
    drafts = SqliteDrafts(connect)
    drafts.keep(Draft("a", "homelab", "A", 100))
    drafts.keep(Draft("b", "work", "B", 200))
    assert drafts.live(0) == (Draft("a", "homelab", "A", 100), Draft("b", "work", "B", 200))
    assert drafts.live(150) == (Draft("b", "work", "B", 200),)
    with pytest.raises(StoreError):
        drafts.keep(Draft("a", "work", "again", 300))
    drafts.purge(150)
    assert [d.name for d in drafts.live(0)] == ["b"]
    drafts.drop("b")
    drafts.drop("b")
    assert drafts.live(0) == ()


def test_a_patch_changes_what_it_names_and_leaves_the_rest(connect, kept):
    layouts = SqliteLayouts(connect)
    assert laying.patch(kept, layouts, {"title": " Rack "}) == Layout((), "Rack")
    assert laying.patch(kept, layouts, {"hide": ["hosts"]}) == Layout(("hosts",), "Rack")
    assert laying.patch(kept, layouts, {"title": None}) == Layout(("hosts",), "")
    assert laying.patch(kept, layouts, {"hide": ["hosts", "asks:", "hosts"]}) == Layout(("hosts", "asks:"), "")


def test_a_space_s_memory_area_is_open_until_the_owner_seals_it_and_a_patch_of_the_rest_leaves_that_choice(connect, kept):
    layouts = SqliteLayouts(connect)
    assert layouts.all() == {}, "no row: open"
    assert laying.patch(kept, layouts, {"sealed": True}) == Layout((), "", True)
    assert laying.patch(kept, layouts, {"title": "Rack"}) == Layout((), "Rack", True)
    assert layouts.all()["homelab"].sealed is True
    assert laying.patch(kept, layouts, {"sealed": False}) == Layout((), "Rack", False)
    assert laying.shown(Layout(sealed=True), "Homelab")["sealed"] is True


@pytest.mark.parametrize("body", [
    # a seal that is not true or false, and the retired Own / Shared choice
    {"sealed": "yes"}, {"sealed": 1}, {"sealed": None}, {"memory": "shared"},
    # a body that is not a patch
    None, [], {}, "x", {"hide": ["no-such"]}, {"hide": "hosts"}, {"hide": [3]}, {"title": 3}, {"title": "a‮b"}, {"title": "x" * 41}, {"other": 1}])
def test_a_body_that_is_not_a_patch_or_a_seal_is_refused_and_keeps_nothing(connect, kept, body):
    layouts = SqliteLayouts(connect)
    with pytest.raises(ValueError):
        laying.patch(kept, layouts, body)
    assert layouts.all() == {}


def test_the_refusal_names_the_field_and_never_the_value(connect, kept):
    with pytest.raises(ValueError) as caught:
        laying.patch(kept, SqliteLayouts(connect), {"hide": ["sk-live-1234567890"]})
    assert "layout.hide" in str(caught.value) and "sk-live" not in str(caught.value)
    with pytest.raises(ValueError) as unknown:
        laying.patch(kept, SqliteLayouts(connect), {"sk-live-1234567890": 1})
    assert "sk-live" in str(unknown.value) and "'" in str(unknown.value), "an unknown key is the file's own text, written with ascii"
