"""The audit file outlives the broker that wrote it, so its shape carries a version."""

from __future__ import annotations

import sqlite3

import pytest

from core.rooms.adapters.journal import FILE, SCHEMA, VERSION, SqliteJournal
from core.rooms.domain.crossing import Decision
from core.rooms.domain.record import Refusal, RoomRecord

BEFORE_HOSTS = """CREATE TABLE rooms (
    room TEXT PRIMARY KEY, digest TEXT NOT NULL, image TEXT NOT NULL, mounts TEXT NOT NULL,
    network TEXT, started REAL NOT NULL, stopped REAL, exit_code INTEGER)"""


def _version(directory):
    return sqlite3.connect(directory / FILE).execute("PRAGMA user_version").fetchone()[0]


def test_a_new_file_is_stamped_and_reopening_it_changes_nothing(tmp_path):
    SqliteJournal(tmp_path)
    assert _version(tmp_path) == VERSION == 10
    SqliteJournal(tmp_path)
    assert _version(tmp_path) == VERSION


def test_a_file_from_before_the_hosts_column_gains_it_and_keeps_its_rows(tmp_path):
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(BEFORE_HOSTS)
    old.execute("INSERT INTO rooms VALUES ('r1', 'd', 'img', '[]', NULL, 5.0, NULL, NULL)")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    row = journal.get("r1")
    assert row is not None and row.hosts == () and row.started == 5.0
    assert _version(tmp_path) == VERSION


def test_a_file_from_before_the_secrets_column_gains_it_and_a_room_records_the_names_it_was_handed(tmp_path):
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(BEFORE_HOSTS.replace("network TEXT,", "network TEXT, hosts TEXT NOT NULL DEFAULT '[]',"))
    old.execute("INSERT INTO rooms VALUES ('r1', 'd', 'img', '[]', NULL, '[]', 5.0, NULL, NULL)")
    old.execute("PRAGMA user_version = 1")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    before = journal.get("r1")
    assert before is not None and before.secrets == () and _version(tmp_path) == VERSION
    journal.opened(RoomRecord("r2", "d", "img", (), None, (), 6.0, secrets=("a", "b")))
    after = SqliteJournal(tmp_path).get("r2")
    assert after is not None and after.secrets == ("a", "b")


def test_a_file_from_before_the_plugin_and_trace_columns_gains_them_and_a_room_records_both(tmp_path):
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(BEFORE_HOSTS.replace("network TEXT,", "network TEXT, hosts TEXT NOT NULL DEFAULT '[]',")
                .replace("exit_code INTEGER)", "exit_code INTEGER, secrets TEXT NOT NULL DEFAULT '[]', "
                         "secret_mode TEXT NOT NULL DEFAULT 'env')"))
    old.execute("INSERT INTO rooms (room, digest, image, mounts, network, started) VALUES ('r1', 'd', 'img', '[]', NULL, 5.0)")
    old.execute("PRAGMA user_version = 2")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    before = journal.get("r1")
    assert before is not None and (before.plugin, before.trace) == ("", "") and _version(tmp_path) == VERSION
    journal.opened(RoomRecord("r2", "d", "img", (), None, (), 6.0, plugin="time", trace="turn-1"))
    after = SqliteJournal(tmp_path).get("r2")
    assert after is not None and (after.plugin, after.trace) == ("time", "turn-1")


@pytest.mark.parametrize("mode", ["secret_mode TEXT NOT NULL DEFAULT 'env', ", ""], ids=["written before secrets were files", "written since"])
def test_a_file_from_before_the_runtime_column_gains_it_and_a_room_records_the_runtime_it_ran_under(tmp_path, mode):
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(BEFORE_HOSTS.replace("network TEXT,", "network TEXT, hosts TEXT NOT NULL DEFAULT '[]',")
                .replace("exit_code INTEGER)", "exit_code INTEGER, secrets TEXT NOT NULL DEFAULT '[]', "
                         f"{mode}plugin TEXT NOT NULL DEFAULT '', trace TEXT NOT NULL DEFAULT '')"))
    old.execute("INSERT INTO rooms (room, digest, image, mounts, network, started) VALUES ('r1', 'd', 'img', '[]', NULL, 5.0)")
    old.execute("PRAGMA user_version = 3")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    before = journal.get("r1")
    assert before is not None and before.runtime == "runc" and _version(tmp_path) == VERSION
    journal.opened(RoomRecord("r2", "d", "img", (), None, (), 6.0, runtime="runsc"))
    after = SqliteJournal(tmp_path).get("r2")
    assert after is not None and after.runtime == "runsc"


def test_a_file_from_before_builds_were_recorded_gains_the_table_and_a_build_is_kept_by_its_request_until_its_image_goes(tmp_path):
    SqliteJournal(tmp_path)
    old = sqlite3.connect(tmp_path / FILE)
    old.execute("DROP TABLE builds")
    old.execute("PRAGMA user_version = 4")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    assert journal.built_key("request-1") is None and _version(tmp_path) == VERSION
    journal.built("request-1", "k" * 64)
    journal.built("request-2", "k" * 64)
    journal.built("request-3", "m" * 64)
    assert SqliteJournal(tmp_path).built_key("request-1") == "k" * 64, "the row outlives the broker that wrote it"
    journal.built("request-3", "n" * 64)
    assert journal.built_key("request-3") == "n" * 64, "a request built again names the image it has now"
    journal.unbuilt("k" * 64)
    assert (journal.built_key("request-1"), journal.built_key("request-2"), journal.built_key("request-3")) == (None, None, "n" * 64)


def test_a_file_from_before_images_were_looked_in_gains_the_table_and_what_was_found_is_kept_by_the_images_key_until_the_image_goes(tmp_path):
    SqliteJournal(tmp_path)
    old = sqlite3.connect(tmp_path / FILE)
    old.execute("DROP TABLE images")
    old.execute("PRAGMA user_version = 5")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    assert journal.has_shell("k" * 64) is None and _version(tmp_path) == VERSION, "no row is no answer, which is not a no"
    journal.imaged("k" * 64, shell=False)
    journal.imaged("m" * 64, shell=True)
    assert SqliteJournal(tmp_path).has_shell("k" * 64) is False and journal.has_shell("m" * 64) is True, "the row outlives the broker that wrote it"
    journal.imaged("k" * 64, shell=True)
    assert journal.has_shell("k" * 64) is True, "an image looked in again names what it has now"
    journal.unbuilt("k" * 64)
    assert (journal.has_shell("k" * 64), journal.has_shell("m" * 64)) == (None, True)


def test_a_file_from_before_refusals_were_kept_gains_the_table_and_a_refusal_is_kept_by_its_plugin_until_a_start_clears_it(tmp_path):
    SqliteJournal(tmp_path)
    old = sqlite3.connect(tmp_path / FILE)
    old.execute("DROP TABLE refusals")
    old.execute("PRAGMA user_version = 6")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    assert journal.refusal("time") is None and _version(tmp_path) == VERSION
    first, other = Refusal("time", 5.0, "mount_root", "one"), Refusal("other", 6.0, "mount_nested", "two")
    journal.refused(first)
    journal.refused(other)
    assert SqliteJournal(tmp_path).refusal("time") == first, "the row outlives the broker that wrote it"
    journal.refused(Refusal("time", 7.0, "mount_system", "three"))
    assert journal.refusal("time") == Refusal("time", 7.0, "mount_system", "three") and journal.refusal("other") == other
    journal.cleared("time")
    journal.cleared("time")
    assert (journal.refusal("time"), journal.refusal("other")) == (None, other)


def test_pruning_forgets_the_refusals_older_than_the_cutoff_with_the_rooms_that_stopped_before_it(tmp_path):
    journal = SqliteJournal(tmp_path)
    journal.refused(Refusal("old", 5.0, "mount_root", "x"))
    journal.refused(Refusal("new", 50.0, "mount_root", "y"))
    journal.prune(10.0)
    assert (journal.refusal("old"), journal.refusal("new")) == (None, Refusal("new", 50.0, "mount_root", "y"))


def test_a_file_from_a_newer_broker_is_not_opened(tmp_path):
    other = sqlite3.connect(tmp_path / FILE)
    other.execute(f"PRAGMA user_version = {VERSION + 1}")
    other.close()
    with pytest.raises(RuntimeError, match="newer"):
        SqliteJournal(tmp_path)


def test_a_file_names_its_broker_once_and_keeps_the_name(tmp_path):
    first = SqliteJournal(tmp_path).owner
    assert first and SqliteJournal(tmp_path).owner == first
    assert SqliteJournal(tmp_path / "other").owner != first


def test_a_file_from_before_the_hosts_column_is_given_a_broker_name_too(tmp_path):
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(BEFORE_HOSTS)
    old.close()
    assert SqliteJournal(tmp_path).owner


def test_a_file_written_while_secrets_had_a_mode_keeps_its_rows_gains_the_new_version_and_writes_without_the_column(tmp_path):
    """`secret_mode` is no column of the table any more, and a file that has it is left as it is."""
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(BEFORE_HOSTS.replace("network TEXT,", "network TEXT, hosts TEXT NOT NULL DEFAULT '[]',")
                .replace("exit_code INTEGER)", "exit_code INTEGER, secrets TEXT NOT NULL DEFAULT '[]', "
                         "secret_mode TEXT NOT NULL DEFAULT 'env', plugin TEXT NOT NULL DEFAULT '', trace TEXT NOT NULL DEFAULT '')"))
    old.execute("INSERT INTO rooms (room, digest, image, mounts, network, started, plugin) VALUES ('r1', 'd', 'img', '[]', NULL, 5.0, 'time')")
    old.execute("PRAGMA user_version = 3")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    kept = journal.get("r1")
    assert kept is not None and kept.plugin == "time" and _version(tmp_path) == VERSION > 3
    journal.opened(RoomRecord("r2", "d", "img", (), None, (), 6.0, secrets=("a",), plugin="time", trace="t"))
    after = SqliteJournal(tmp_path).get("r2")
    assert after is not None and after.secrets == ("a",)
    newer = sqlite3.connect(tmp_path / FILE)
    newer.execute(f"PRAGMA user_version = {VERSION + 1}")
    newer.commit()
    newer.close()
    with pytest.raises(RuntimeError, match="newer"):
        SqliteJournal(tmp_path)


def test_a_version_8_file_gains_the_egress_tables_and_the_unreadable_count_and_keeps_its_rows(tmp_path):
    """Version 9 is a room's egress and calls (`adapters/egressdb.py`) and the count of its proxy's lines that were not what smokescreen writes."""
    old = sqlite3.connect(tmp_path / FILE)
    old.execute(SCHEMA.replace(", unreadable INTEGER NOT NULL DEFAULT 0", ""))
    old.execute("INSERT INTO rooms (room, digest, image, mounts, started, plugin, trace) VALUES ('r1', 'd', 'img', '[]', 5.0, 'time', 'turn-1')")
    old.execute("PRAGMA user_version = 8")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    kept = journal.get("r1")
    assert kept is not None and (kept.plugin, kept.trace) == ("time", "turn-1") and _version(tmp_path) == VERSION == 10
    journal.egress.unreadable("r1", 6000)
    journal.egress.gap("r1", 6000, "stream_ended")
    journal.egress.called("r1", "turn-1", "span-1", "get_current_time", 5000)
    seen = journal.egress.crossings("turn-1", 10)
    assert [(w.room, w.plugin, w.unreadable, w.gap) for w in seen.rooms] == [("r1", "time", 1, True)]
    tables = {row[0] for row in sqlite3.connect(tmp_path / FILE).execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"egress", "room_calls"} <= tables


def test_a_version_9_file_gains_the_made_table_and_knows_no_image_was_made_here(tmp_path):
    """An image held before the broker recorded what it made is not this broker's to remove: an upgrade leaves it on the engine rather than guess."""
    SqliteJournal(tmp_path)
    old = sqlite3.connect(tmp_path / FILE)
    old.execute("DROP TABLE made")
    old.execute("PRAGMA user_version = 9")
    old.commit()
    old.close()
    journal = SqliteJournal(tmp_path)
    assert _version(tmp_path) == VERSION == 10 and journal.made_here("a" * 64) is False
    journal.made("a" * 64)
    assert journal.made_here("a" * 64) is True
    journal.unbuilt("a" * 64)
    assert journal.made_here("a" * 64) is False


def test_a_kept_rooms_between_call_traffic_stays_with_the_turn_that_held_it_after_the_next_turn_joins(tmp_path):
    """A join moves the room's trace; what crossed between calls before it is still the earlier turn's (`room_traces`), never the joiner's."""
    journal = SqliteJournal(tmp_path)
    journal.opened(RoomRecord("r1", "d", "img", (), "n", ("example.com",), 100.0, plugin="browser", trace="turn-1"))

    def crossed(conn: str, at_ms: int) -> None:
        journal.egress.crossed("r1", Decision(conn, "example.com", True, "", "", at_ms, at_ms + 5, 10, 10))

    crossed("before", 100_500)                          # a page's own loads after the call returned, in turn 1
    call = journal.egress.called("r1", "turn-1", "s1", "browser_navigate", 100_100)
    journal.egress.returned(call, 100_200)
    journal.retraced("r1", "turn-2", 200.0)
    crossed("after", 200_500)
    journal.retraced("r1", "turn-3", 300.0)
    assert [row.conn for row in journal.egress.crossings("turn-1", 10).rows] == ["before"], "a past turn keeps its rows after a join"
    assert [row.conn for row in journal.egress.crossings("turn-2", 10).rows] == ["after"]
    assert journal.egress.crossings("turn-3", 10).rows == (), "the latest joiner is given nothing it did not hold the room for"
