"""`runs.offered_plugin_tools` (migration 152): the plugin tools a run's turn was offered."""

from __future__ import annotations

import json
import sqlite3

import pytest

from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.runs import offered as offered_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db

GITHUB = ["mcp__github__get_me", "mcp__github__search_code"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return fresh_db(tmp_path / "w.db")


def _run(conn, trace="t-1"):
    SqliteEventSink(conn).start_run(trace, "a task", "work", "cheap", "provider:ollama-local", Caps(), now_ms(), source="chat")
    return trace


def test_a_stored_list_reads_back_in_the_order_it_was_written(conn):
    trace = _run(conn)

    offered_mod.record(conn, trace, ["mcp__github__search_code", "mcp__files__list_directory"])

    assert offered_mod.of_run(conn, trace) == ("mcp__github__search_code", "mcp__files__list_directory")


def test_an_empty_list_is_a_turn_offered_no_plugin_and_not_a_run_with_no_list(conn):
    trace = _run(conn)
    assert offered_mod.of_run(conn, trace) is None, "the control: nothing stored yet"

    offered_mod.record(conn, trace, [])

    assert offered_mod.of_run(conn, trace) == ()


def test_the_latest_leg_is_the_one_kept(conn):
    """A leg resumed after a card re-attaches the plugins, so the list is what its model was shown."""
    trace = _run(conn)
    offered_mod.record(conn, trace, GITHUB)

    offered_mod.record(conn, trace, GITHUB[:1])

    assert offered_mod.of_run(conn, trace) == tuple(GITHUB[:1])


def test_a_run_with_no_row_has_no_list_and_writing_one_makes_no_row(conn):
    offered_mod.record(conn, "nobody", GITHUB)

    assert offered_mod.of_run(conn, "nobody") is None
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE trace_id = 'nobody'").fetchone()[0] == 0


@pytest.mark.parametrize("stored", ["not json", '{"a": 1}', '"mcp__a__b"', "[1, 2]", '["mcp__a__b", null]', ""])
def test_a_stored_value_that_is_not_a_list_of_names_is_no_list(conn, stored):
    """Whatever else wrote the column, the reader answers "nothing stored" and the endpoint falls back, never a guess at half a list."""
    trace = _run(conn)
    conn.execute("UPDATE runs SET offered_plugin_tools = ? WHERE trace_id = ?", (stored, trace))

    assert offered_mod.of_run(conn, trace) is None


def test_the_column_is_nullable_and_a_run_written_before_it_reads_as_none(tmp_path, monkeypatch):
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] < 152])
    old = migrations.connect(tmp_path / "old.db")
    migrations.migrate(old)
    _run(old, "t-before")
    assert "offered_plugin_tools" not in {r[1] for r in old.execute("PRAGMA table_info(runs)")}
    assert offered_mod.of_run(old, "t-before") is None, "a database not yet migrated answers none and does not raise"
    offered_mod.record(old, "t-before", GITHUB)                            # nor does the loop's write, on a database the door has not migrated yet
    old.commit()

    monkeypatch.setattr(migrations, "discover", real)
    assert migrations.migrate(old) == [v for v, _, _ in real() if v >= 152]

    row = old.execute("SELECT offered_plugin_tools FROM runs WHERE trace_id = 't-before'").fetchone()
    assert row[0] is None, "the run that began before the column stays unlisted: it is the fallback's"
    assert offered_mod.of_run(old, "t-before") is None


def test_a_write_the_database_refuses_does_not_end_the_turn(conn):
    trace = _run(conn)
    conn.execute("CREATE TRIGGER refuse BEFORE UPDATE OF offered_plugin_tools ON runs BEGIN SELECT RAISE(ABORT, 'locked'); END")

    offered_mod.record(conn, trace, GITHUB)

    assert offered_mod.of_run(conn, trace) is None


def test_the_stored_text_is_a_plain_json_array(conn):
    trace = _run(conn)
    offered_mod.record(conn, trace, GITHUB)

    raw = conn.execute("SELECT offered_plugin_tools FROM runs WHERE trace_id = ?", (trace,)).fetchone()[0]

    assert json.loads(raw) == GITHUB


def test_the_column_is_on_the_runs_table_only(conn):
    assert "offered_plugin_tools" in {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    assert isinstance(conn, sqlite3.Connection)
