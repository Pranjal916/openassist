"""A Stop is heard while a call is in flight, not only between calls."""

from __future__ import annotations

import threading
import time

import pytest

from core.db.events import SqliteEventSink
from core.runs import cancel as cancel_mod
from core.runs import stopwatch as stopwatch_mod
from core.types import Caps, now_ms
from tests.doubles import fresh_db

RUN = "t-watch"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "m.db"
    conn = fresh_db(path)
    SqliteEventSink(conn).start_run(RUN, "a task", "work", "cheap", "ollama", Caps(), now_ms())
    yield path, conn
    conn.close()


def _until(condition, seconds=3.0) -> bool:
    give_up = time.monotonic() + seconds
    while time.monotonic() < give_up:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_a_stop_cuts_what_the_run_has_going_within_a_second(db):
    path, conn = db
    cut = threading.Event()
    with stopwatch_mod.Stopwatch(conn, RUN, [cut.set], poll_s=0.05):
        assert not cut.wait(0.3), "the watcher cut a run nobody stopped"
        cancel_mod.request(conn, RUN, by="owner", reason="test")
        assert cut.wait(1.0), "a stop was not heard"


def test_it_keeps_cutting_while_the_stop_stands_so_a_call_started_after_the_first_cut_is_cut_too(db):
    path, conn = db
    cuts: list[float] = []
    with stopwatch_mod.Stopwatch(conn, RUN, [lambda: cuts.append(time.monotonic())], poll_s=0.05):
        cancel_mod.request(conn, RUN, by="owner", reason="test")
        assert _until(lambda: len(cuts) >= 3), "it cut once and stopped listening"


def test_a_cutter_that_raises_does_not_stop_the_others_or_the_watcher(db):
    path, conn = db
    cut = threading.Event()

    def broken():
        raise RuntimeError("the runner is gone")

    with stopwatch_mod.Stopwatch(conn, RUN, [broken, cut.set], poll_s=0.05):
        cancel_mod.request(conn, RUN, by="owner", reason="test")
        assert cut.wait(1.0)


def test_closing_it_ends_the_thread(db):
    path, conn = db
    before = threading.active_count()
    with stopwatch_mod.Stopwatch(conn, RUN, [], poll_s=0.05):
        assert threading.active_count() == before + 1
    assert _until(lambda: threading.active_count() == before)


def test_a_database_with_no_file_has_no_one_to_watch_for(tmp_path):
    import sqlite3
    memory = sqlite3.connect(":memory:")
    with stopwatch_mod.Stopwatch(memory, RUN, [lambda: None], poll_s=0.05) as watch:
        assert watch.thread is None


def test_a_call_under_a_shield_is_not_cut_and_what_the_stop_owes_is_cut_the_moment_it_returns(db):
    """An irreversible call executing under a ticket is let finish: a stop that cut it would leave an error over an effect that may have happened."""
    path, conn = db
    cut = threading.Event()
    with stopwatch_mod.Stopwatch(conn, RUN, [cut.set], poll_s=0.05) as watch:
        with watch.shielded():
            cancel_mod.request(conn, RUN, by="owner", reason="test")
            assert not cut.wait(0.5), "a shielded call was cut mid-flight"
        assert cut.wait(1.0), "the stop was forgotten when the shield lifted"


def test_what_a_stop_took_is_kept_for_the_runs_closing_words(db):
    path, conn = db

    def commands() -> int:
        return 1

    def rooms() -> int:
        return 0                                    # nothing running: not worth a line

    with stopwatch_mod.Stopwatch(conn, RUN, [commands, rooms], poll_s=0.05) as watch:
        cancel_mod.request(conn, RUN, by="owner", reason="test")
        assert _until(lambda: watch.cut)

    assert watch.cut[0] == {"cut": "commands", "count": 1} and all(c["cut"] != "rooms" for c in watch.cut)


def test_a_stop_that_lands_on_a_call_being_let_finish_says_which_once(db):
    path, conn = db
    told: list[str] = []
    with stopwatch_mod.Stopwatch(conn, RUN, [lambda: None], poll_s=0.05, on_shielded=told.append) as watch:
        with watch.shielded("send_mail"):
            cancel_mod.request(conn, RUN, by="owner", reason="test")
            assert _until(lambda: told)
            time.sleep(0.3)                                     # several polls later: still said once

    assert told == ["send_mail"]


def test_a_call_a_stop_cut_mid_flight_is_named_once_and_a_call_it_let_finish_or_never_met_is_not(db):
    path, conn = db
    with stopwatch_mod.Stopwatch(conn, RUN, [lambda: 0], poll_s=0.05) as watch:
        with watch.flying("mcp__mail__send"):
            with watch.shielded("mcp__mail__other"):
                pass                                            # a call let finish is the loop's to say, not the watcher's
            cancel_mod.request(conn, RUN, by="owner", reason="test")
            assert _until(lambda: watch.cut)
            time.sleep(0.3)                                     # several polls later

    assert watch.cut == [{"cut": "in_flight", "tool": "mcp__mail__send"}]


def test_a_stop_with_nothing_in_flight_names_no_call(db):
    path, conn = db
    with stopwatch_mod.Stopwatch(conn, RUN, [lambda: 0], poll_s=0.05) as watch:
        with watch.flying("mcp__mail__read"):
            pass
        cancel_mod.request(conn, RUN, by="owner", reason="test")
        time.sleep(0.3)

    assert watch.cut == []
