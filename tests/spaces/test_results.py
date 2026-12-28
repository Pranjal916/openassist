"""The watch results (`adapters/results.py`, migration 124): one row per rule, overwritten by each run."""

from __future__ import annotations

import sqlite3

import pytest

from core.db import migrate as migrations
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.spaces.ports import Result, StoreError
from tests.doubles import fresh_db
from tests.spaces.test_manifest import HOMELAB, MINIMAL

NODES = {"nodes": [{"node": "node1", "status": "online"}]}


def good(rule: str, data: dict, at: int) -> Result:
    """A run that read its tool at `at`."""
    return Result(rule, data, "", at, at)


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture()
def spaces(db):
    store = SqliteSpaces(lambda: migrations.connect(db))
    store.save(parse(HOMELAB), "checked:homelab")
    return store


@pytest.fixture()
def results(db, spaces):
    return SqliteResults(lambda: migrations.connect(db))


def rows(db) -> list[tuple]:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT space, rule, result, read_at, error, at FROM space_watch_results ORDER BY space, rule").fetchall()


def test_a_space_that_has_not_run_has_no_results(results):
    assert results.of("homelab") == {}


def test_a_kept_result_reads_back_as_the_data_and_the_time_it_was_kept_at(results):
    results.keep("homelab", good("hosts", NODES, 5_000))
    assert results.of("homelab") == {"hosts": good("hosts", NODES, 5_000)}


def test_each_run_replaces_the_last_and_keeps_no_history(results, db):
    results.keep("homelab", good("hosts", NODES, 1_000))
    results.keep("homelab", good("hosts", {"nodes": []}, 3_000))
    assert rows(db) == [("homelab", "hosts", '{"nodes":[]}', 3_000, None, 3_000)]


def test_a_failed_run_keeps_the_last_good_data_beside_its_sentence_and_a_good_one_clears_it(results, db):
    results.keep("homelab", good("hosts", NODES, 1_000))
    results.keep("homelab", Result("hosts", NODES, "it failed", 2_000, 1_000))
    assert results.of("homelab")["hosts"] == Result("hosts", NODES, "it failed", 2_000, 1_000), "the data of 1000, the run of 2000"
    results.keep("homelab", good("hosts", {"nodes": []}, 3_000))
    assert rows(db) == [("homelab", "hosts", '{"nodes":[]}', 3_000, None, 3_000)]


def test_a_row_holds_a_result_an_error_or_both_and_never_neither_and_a_result_always_says_when_it_was_read(results, db):
    with pytest.raises(StoreError):
        results.keep("homelab", Result("hosts", None, "", 1_000))
    with pytest.raises(StoreError):
        results.keep("homelab", Result("hosts", NODES, "", 1_000, None))
    assert rows(db) == []


def test_a_rule_that_never_had_data_keeps_only_its_sentence(results, db):
    results.keep("homelab", Result("hosts", None, "no route", 4_000))
    assert results.of("homelab")["hosts"] == Result("hosts", None, "no route", 4_000, None)
    assert rows(db) == [("homelab", "hosts", None, None, "no route", 4_000)]


def test_a_dropped_rule_loses_its_row_and_no_other(results, db):
    results.keep("homelab", good("hosts", NODES, 1_000))
    results.keep("homelab", good("disks", NODES, 1_000))
    results.drop("homelab", "hosts")
    results.drop("homelab", "never-ran")
    assert [row[1] for row in rows(db)] == ["disks"]


def test_a_result_for_a_space_that_is_not_installed_is_refused(results, db):
    with pytest.raises(StoreError):
        results.keep("garage", good("hosts", NODES, 1_000))
    assert rows(db) == []


def test_the_results_of_one_space_are_not_the_results_of_another(results, spaces):
    spaces.save(parse({**MINIMAL, "name": "garage"}), "checked:garage")
    results.keep("homelab", good("hosts", NODES, 1_000))
    results.keep("garage", good("hosts", {"doors": 2}, 2_000))
    assert results.of("homelab")["hosts"].data == NODES and results.of("garage")["hosts"].data == {"doors": 2}


def test_removing_the_space_removes_its_results_and_only_its_own(results, spaces):
    spaces.save(parse({**MINIMAL, "name": "garage"}), "checked:garage")
    results.keep("homelab", good("hosts", NODES, 1_000))
    results.keep("garage", good("hosts", {"doors": 2}, 2_000))
    assert spaces.remove("homelab")
    assert results.of("homelab") == {} and "hosts" in results.of("garage")


def test_reinstalling_a_space_drops_its_results_because_its_rules_may_mean_something_else_now(results, spaces):
    results.keep("homelab", good("hosts", NODES, 1_000))
    spaces.save(parse({**HOMELAB, "watch": [{**HOMELAB["watch"][0], "tool": "list_vms"}]}), "checked:homelab")
    assert results.of("homelab") == {}


def test_the_removal_deletes_the_rows_itself_and_does_not_lean_on_the_connections_cascade(db, results):
    """Foreign keys are a pragma of the connection; the store deletes the rows with the space on a connection that has it off."""
    results.keep("homelab", good("hosts", NODES, 1_000))

    def plain() -> sqlite3.Connection:
        conn = sqlite3.connect(db)
        assert conn.execute("PRAGMA foreign_keys").fetchone() == (0,)
        return conn

    assert SqliteSpaces(plain).remove("homelab") and rows(db) == []


@pytest.mark.parametrize("stored", ["not json", "[1, 2]", "3"], ids=["garbled", "a-list", "a-number"])
def test_a_row_that_no_longer_reads_as_an_object_is_a_store_error_and_not_a_missing_result(results, db, stored):
    results.keep("homelab", good("hosts", NODES, 1_000))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE space_watch_results SET result = ?", (stored,))
    with pytest.raises(StoreError, match="homelab/hosts is not whole"):
        results.of("homelab")


def test_a_table_that_cannot_be_read_is_a_store_error():
    def broken() -> sqlite3.Connection:
        raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(StoreError, match="could not be read"):
        SqliteResults(broken).of("homelab")
    with pytest.raises(StoreError, match="could not be written"):
        SqliteResults(broken).keep("homelab", good("hosts", NODES, 1))
