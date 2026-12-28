"""When the marks are rebuilt, and what the owner sees when that fails (`docs/specs/3-gateway.md`, "Private
marks")."""

from __future__ import annotations

import concurrent.futures
import threading
import time
from types import SimpleNamespace

import pytest

from core import chat as chat_mod
from core.jobs import builtin as builtin_mod
from core.jobs import embed as embed_mod
from core.jobs import marks as export_mod
from core.jobs import offthread
from core.views.reads import schedule as reads
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db, write_note

JOB = "private-marks"


@pytest.fixture
def home(tmp_path, monkeypatch, threads_end_with_the_test):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "m.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "a-key-for-the-rebuild-suite")
    (tmp_path / "policy").mkdir()
    # A worker of the test's own: a wedged one would otherwise carry its state into the next test.
    monkeypatch.setattr(export_mod, "_WORKER",
                        offthread.Worker(lambda: export_mod.rebuild_now(), lambda exc: export_mod._say(exc), name="private-marks"))
    write_note("MEMORY.md", "- Rustam Qureshi keeps the quokka ledger — [own] you, chat, 2026-10-01")
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _until(condition, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def _failures(conn) -> list[dict]:
    return [row for row in reads.schedule_dict(conn)["history"] if row["job"] == JOB]


def test_the_build_runs_off_the_turns_path(home, monkeypatch):
    started, release, builds = threading.Event(), threading.Event(), []

    def slow_build():
        builds.append(time.monotonic())
        started.set()
        assert release.wait(10)

    monkeypatch.setattr(export_mod, "rebuild_now", slow_build)
    before = time.monotonic()
    export_mod.request_rebuild()
    assert time.monotonic() - before < 1.0, "the caller waited for the build"
    assert started.wait(5), "nothing built"
    assert len(builds) == 1
    # Asked again while it runs, once or many times: one more build, not one each, and not at once.
    for _ in range(5):
        export_mod.request_rebuild()
    assert len(builds) == 1
    release.set()
    deadline = time.monotonic() + 10
    while len(builds) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.1)
    assert len(builds) == 2


def test_a_host_with_no_approval_key_builds_nothing(home, tmp_path, monkeypatch):
    monkeypatch.delenv("OPENASSIST_APPROVAL_KEY")
    export_mod.request_rebuild()
    export_mod.rebuild_now()
    assert list((tmp_path / "policy").iterdir()) == []
    assert _failures(home) == [], "a host with no sentinel to read the file has nothing to report"


def test_a_turn_asks_for_a_rebuild_when_it_ends_not_while_it_runs(home, monkeypatch):
    running: concurrent.futures.Future = concurrent.futures.Future()
    asked: list[int] = []
    monkeypatch.setattr(chat_mod.runbus_mod, "launch", lambda *_a, **_k: running)
    monkeypatch.setattr(export_mod, "request_rebuild", lambda: asked.append(1))
    session = sessions_mod.create(home)

    chat_mod.turn(home, ":memory:", session, "hi", picked={},
                  source="chat", kind="chat", label="hi")
    assert asked == [], "asked while the turn was still running"
    running.set_result(None)
    assert asked == [1]


@pytest.mark.parametrize("name,asks", [("curate", True), ("verify-chain", False), ("call-text-prune", False)])
def test_the_curate_job_asks_for_a_rebuild_and_the_others_do_not(home, monkeypatch, name, asks):
    monkeypatch.setattr(turn_mod, "begin_turn", lambda *_a, **_k: "")
    asked: list[int] = []
    monkeypatch.setattr(export_mod, "request_rebuild", lambda: asked.append(1))
    job = SimpleNamespace(name=name, tier="cheap", task=name)

    outcome = builtin_mod._run_maintenance_job(home, job, work=lambda _c, _t: "done")
    assert outcome.status == "ok" and asked == ([1] if asks else [])
    failed = builtin_mod._run_maintenance_job(home, job, work=lambda _c, _t: 1 / 0)
    assert failed.status == "failed" and asked == ([1, 1] if asks else []), "a failed job asks too"


def _no_thread_once(monkeypatch, times: int = 1) -> None:
    """`Thread.start` of the marks thread raises `RuntimeError`, as a container at its `pids_limit` does."""
    left = {"n": times}
    start = threading.Thread.start

    def refusing(self):
        if self.name == "private-marks" and left["n"] > 0:
            left["n"] -= 1
            raise RuntimeError("can't start new thread")
        return start(self)

    monkeypatch.setattr(threading.Thread, "start", refusing)


def test_a_thread_that_will_not_start_leaves_a_receipt_and_the_next_request_builds(home, monkeypatch):
    builds: list[int] = []
    monkeypatch.setattr(export_mod, "rebuild_now", lambda: builds.append(1))
    _no_thread_once(monkeypatch)

    export_mod.request_rebuild()                              # it does not raise
    assert builds == []
    assert [r["status"] for r in _failures(home)] == ["failed"]
    assert "RuntimeError" in _failures(home)[0]["reason"] and "more searches ask" in _failures(home)[0]["reason"]
    export_mod.request_rebuild()
    assert _until(lambda: len(builds) == 1), "the failed start left the worker wedged"


def test_a_thread_that_will_not_start_does_not_unfinish_the_jobs_run(home, monkeypatch):
    monkeypatch.setattr(turn_mod, "begin_turn", lambda *_a, **_k: "")
    _no_thread_once(monkeypatch, times=5)
    outcome = builtin_mod._run_maintenance_job(home, SimpleNamespace(name="curate", tier="cheap", task="curate"),
                                               work=lambda _c, _t: "done")
    assert outcome.status == "ok"
    assert home.execute("SELECT status FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()[0] == "ok"


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_build_that_ends_its_thread_does_not_wedge_the_next_request(home, monkeypatch):
    calls: list[int] = []

    def dies_once():
        calls.append(1)
        if len(calls) == 1:
            raise SystemExit                                  # not an `Exception`: the loop does not catch it

    monkeypatch.setattr(export_mod, "rebuild_now", dies_once)
    export_mod.request_rebuild()
    assert _until(lambda: not [t for t in threading.enumerate() if t.name == "private-marks"])
    export_mod.request_rebuild()
    assert _until(lambda: len(calls) == 2)


def test_the_console_asks_for_a_rebuild_as_it_starts(home, monkeypatch):
    import argparse

    from core.cli import runs as runs_mod

    order: list[str] = []
    monkeypatch.setenv("OPENASSIST_NO_GATEWAY", "1")
    monkeypatch.setattr(runs_mod, "_start_children", lambda _active: order.append("children"))
    monkeypatch.setattr(runs_mod, "api_token", lambda: "a-token")
    monkeypatch.setattr("core.api.serve", lambda **_k: order.append("serve"))
    monkeypatch.setattr(export_mod, "request_rebuild", lambda: order.append("rebuild"))
    monkeypatch.setattr(embed_mod, "subscribe", lambda: order.append("subscribe"))
    monkeypatch.setattr(embed_mod, "request", lambda: order.append("embed"))

    assert runs_mod._cmd_serve(argparse.Namespace(db=None, port=0, host="127.0.0.1")) == 0
    assert order == ["children", "rebuild", "subscribe", "embed", "serve"]


def test_export_failure_shows_on_today(home, tmp_path, monkeypatch):
    export_mod.rebuild_now()
    assert (tmp_path / "policy" / "private-marks.bin").is_file()
    assert _failures(home) == [], "the control: a build that works leaves no receipt"

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("a file where the policy volume should be", encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(blocker / "policy"))
    export_mod.rebuild_now()                                  # it does not raise: the turn never sees it

    rows = _failures(home)
    assert [r["status"] for r in rows] == ["failed"]
    assert "private marks were not exported" in rows[0]["reason"] and "more searches ask" in rows[0]["reason"]
    assert "quokka" not in rows[0]["reason"].lower(), "a note's text is not in the receipt"
    assert rows[0]["started_ts"] and rows[0]["finished_ts"], "the page lists what settled today"

    export_mod.rebuild_now()
    assert len(_failures(home)) == 1, "the same failure is one receipt a day, not one a turn"
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "other"))
    (tmp_path / "other").mkdir()
    export_mod.rebuild_now()
    assert len(_failures(home)) == 1 and (tmp_path / "other" / "private-marks.bin").is_file()
