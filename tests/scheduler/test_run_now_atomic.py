"""Two concurrent run-now presses start the job once: refuse-and-claim is one statement."""

from __future__ import annotations

import threading


from core.db import migrate as migrations
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.schedule import Job
from tests.doubles import fresh_db


def test_two_concurrent_presses_start_the_job_once(tmp_path, monkeypatch):
    """Both presses pass the live-row guard before either claims."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    job = Job(box="console", name="briefing", task="t", every="day", at="07:00", tz="UTC")
    monkeypatch.setattr("core.jobs.scheduler.schedule.running_jobs", lambda *a, **k: [job])
    monkeypatch.setattr(queue_mod, "_kick_the_clock", lambda: None)

    barrier = threading.Barrier(2, timeout=10)
    real_guard = queue_mod.refuse_if_live

    def guard_then_wait(conn, j):
        real_guard(conn, j)
        barrier.wait()

    monkeypatch.setattr(queue_mod, "refuse_if_live", guard_then_wait)
    # Distinct clock readings, as two real presses have: the unique key cannot save us.
    ticks = iter(range(1_000_000, 1_000_100))
    lock = threading.Lock()

    def clock():
        with lock:
            return next(ticks)

    monkeypatch.setattr("core.types.now_ms", clock)
    outcomes: list[str] = []

    def press():
        conn = migrations.connect(path)
        try:
            queue_mod.start_now(conn, "briefing", tapped=True)
            outcomes.append("started")
        except RuntimeError as exc:
            outcomes.append(f"refused: {exc}")
        finally:
            conn.close()

    threads = [threading.Thread(target=press) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    conn = migrations.connect(path)
    rows = conn.execute("SELECT COUNT(*) FROM job_runs WHERE job = 'briefing'").fetchone()[0]
    assert rows == 1, f"{rows} occurrences claimed: {outcomes}"
    assert sorted(o.split(":")[0] for o in outcomes) == ["refused", "started"], outcomes
    assert any("already running" in o for o in outcomes), outcomes
