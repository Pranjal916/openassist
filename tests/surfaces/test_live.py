"""The live channel: one watcher, bounded queues, versions instead of payloads."""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3

import pytest

from core.views.surfaces import live as live_mod
from core.views import reads
from core.types import now_ms


@pytest.fixture(autouse=True)
def _a_kind_that_applies(monkeypatch):
    from tests.doubles import an_appliable_kind

    an_appliable_kind(monkeypatch)


def test_a_fresh_database_has_revisions_for_every_resource(db):
    revisions = reads.revisions(db)
    for key in ("events", "runs", "approvals", "proposals", "operations", "schedule",
                "ledger", "sessions", "memory", "todos", "bench", "activity"):
        assert key in revisions
        assert isinstance(revisions[key], str)


def test_revisions_are_stable_when_nothing_happens(db):
    """The whole economy of the design."""
    assert reads.revisions(db) == reads.revisions(db)


def test_raising_a_proposal_moves_the_proposal_and_activity_revisions_only(db):
    """Scoped invalidation."""
    from core.proposals import proposals as proposals_mod

    before = reads.revisions(db)
    proposals_mod.propose(db, job="test", kind="test", title="t", body="b")
    after = reads.revisions(db)

    changed = {k for k in after if before[k] != after[k]}
    assert changed == {"proposals", "activity"}


def test_a_claim_appended_to_a_days_note_moves_the_memory_revision_and_only_that(
        db, tmp_path, monkeypatch):
    """Appending a claim to a note that already exists is an UPDATE: it moves neither `MAX(notes.id)` nor the count."""
    from core.memory.adapters import folder

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    folder.append_claim(db, "2026-09-23", "first claim", "you, chat", actor="owner:chat",
                        trace_id="t1")
    before = reads.revisions(db)
    folder.append_claim(db, "2026-09-23", "second claim", "you, chat", actor="owner:chat",
                        trace_id="t2")
    after = reads.revisions(db)

    changed = {k for k in after if before[k] != after[k]}
    assert changed == {"memory"}


def test_applying_a_proposal_moves_the_revision(db):
    """The state that had no name before must also be a state the stream can see."""
    from core.proposals import proposals as proposals_mod

    created = proposals_mod.propose(db, job="t", kind="namespace-map", title="t", body="b")
    proposals_mod.accept(db, created.id)
    before = reads.revisions(db)
    proposals_mod.mark_applied(db, created.id)

    assert reads.revisions(db)["proposals"] != before["proposals"]
    assert reads.revisions(db)["activity"] != before["activity"]


def test_progress_on_an_operation_moves_the_operations_revision(db):
    """An ingest at 12% and the same ingest at 40% are the same row."""
    from core.agent.loop import progress as progress_mod

    with progress_mod.operation(db, kind="ingest", label="Ingesting", narrate=False) as r:
        phase = r.phase("indexing", total=10)
        phase.step("note 1", done=1)
        before = reads.revisions(db)
        import time

        time.sleep(0.6)                       # clear the db sink's 500ms throttle
        phase.step("note 8", done=8)
        assert reads.revisions(db)["operations"] != before["operations"]


def test_nothing_parses_a_revision_string(db):
    """They are opaque by contract."""
    source = open(live_mod.__file__, encoding="utf-8").read()
    assert ".split(" not in source
    assert "int(" not in source.split("def _read")[0].split("FRAME_NAMES")[-1]


def test_a_slow_subscriber_loses_the_oldest_frame_and_keeps_the_newest():
    """Drop-oldest is the correct direction for version frames: the newest strictly supersedes everything behind it."""
    async def scenario():
        sub = live_mod.Subscription()
        for n in range(live_mod._QUEUE_DEPTH + 4):
            sub.offer(("rev", {"v": {"events": str(n)}}))
        assert sub.dropped == 4
        assert sub.queue.qsize() == live_mod._QUEUE_DEPTH

        drained = []
        while not sub.queue.empty():
            drained.append(sub.queue.get_nowait()[1]["v"]["events"])
        assert drained[-1] == str(live_mod._QUEUE_DEPTH + 3)     # newest survived
        assert "0" not in drained                                 # oldest was dropped

    asyncio.run(scenario())


def test_offering_to_a_full_queue_never_raises():
    """This runs inside the watcher's poll loop."""
    async def scenario():
        sub = live_mod.Subscription()
        for n in range(200):
            sub.offer(("ping", {"n": n}))

    asyncio.run(scenario())


def test_a_client_over_the_cap_is_refused_not_starved():
    """the server-side backstop."""
    async def scenario():
        watcher = live_mod.Watcher("irrelevant.db")
        held = []
        for _ in range(live_mod.MAX_STREAMS_PER_CLIENT):
            held.append(watcher.subscribe(client="token:abc@127.0.0.1"))

        with pytest.raises(live_mod.StreamCapExceeded) as excinfo:
            watcher.subscribe(client="token:abc@127.0.0.1")
        assert excinfo.value.held == live_mod.MAX_STREAMS_PER_CLIENT
        assert not watcher._subs.symmetric_difference(held), 'a refused caller must never be counted'

        # A different client is a different budget — the cap is per client, not global,
        # or one saturating browser would also refuse everyone else's tab.
        other = watcher.subscribe(client="token:xyz@10.0.0.9")
        assert other not in held

        # Freeing one slot on the FIRST client frees exactly one slot, for it alone.
        watcher.unsubscribe(held[0])
        watcher.subscribe(client="token:abc@127.0.0.1")  # does not raise

        # The untracked default ("" — no bearer, which `require_token` already refuses
        # before this is ever reached) is never capped: capping it would refuse a caller
        # this function cannot even identify, which is not a refusal anyone could act on.
        for _ in range(live_mod.MAX_STREAMS_PER_CLIENT + 2):
            watcher.subscribe()

        await watcher.aclose()

    asyncio.run(scenario())


def test_one_watcher_per_database_not_per_client(tmp_path):
    """Two tabs asking the identical question once got two query loops."""
    first = live_mod.watcher_for(tmp_path / "a.db")
    second = live_mod.watcher_for(tmp_path / "a.db")
    third = live_mod.watcher_for(tmp_path / "b.db")
    assert first is second
    assert first is not third


def test_the_watcher_refuses_the_immutable_connection_fallback(tmp_path):
    """The failure this prevents is the worst one available."""
    from core.db.migrate import open_readonly
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    conn = fresh_db(path)
    conn.close()

    reader = open_readonly(path, allow_immutable=False)
    try:
        assert reader.execute("SELECT 1").fetchone()[0] == 1
    finally:
        reader.close()

    # And the refusal is a real branch, not a parameter nobody reads.
    with pytest.raises((sqlite3.OperationalError, FileNotFoundError)):
        open_readonly(tmp_path / "does-not-exist.db", allow_immutable=False)


def test_a_reader_opened_without_immutable_sees_writes_made_after_it_opened(tmp_path):
    """The property the whole watcher depends on, asserted rather than assumed."""
    from core.db.migrate import open_readonly
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    writer = fresh_db(path)

    reader = open_readonly(path, allow_immutable=False)
    try:
        before = reads.revisions(reader)
        writer.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
            "VALUES (?,?,?,?,?,?,?)",
            ("t1", "task", "work", "cheap", "test", now_ms(), "running"))
        writer.commit()
        assert reads.revisions(reader)["runs"] != before["runs"]
    finally:
        reader.close()
        writer.close()


def test_the_watcher_pushes_a_rev_frame_when_the_database_changes(tmp_path):
    """End to end through the real poll loop: a write lands, a frame arrives."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    writer = fresh_db(path)

    async def scenario():
        watcher = live_mod.Watcher(path)
        sub = watcher.subscribe()
        try:
            await asyncio.sleep(0.1)          # let the first tick establish a baseline
            writer.execute(
                "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
                "VALUES (?,?,?,?,?,?,?)",
                ("t-live", "task", "work", "cheap", "test", now_ms(), "running"))
            writer.commit()

            names = []
            async with asyncio.timeout(8):
                while "rev" not in names:
                    name, _payload = await sub.queue.get()
                    names.append(name)
            assert "rev" in names
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    try:
        asyncio.run(scenario())
    finally:
        writer.close()


def test_the_frame_vocabulary_is_pinned():
    """The browser switches on these names."""
    assert live_mod.FRAME_NAMES == ("hello", "counts", "rev", "activity", "ping", "bye")


def test_current_returns_the_cache_rather_than_racing_an_in_flight_poll(monkeypatch):
    """This test's pin — the gate segfault that "passed on retry"."""
    watcher = live_mod.Watcher("irrelevant.db")
    watcher._revisions = {"runs": "7:1:99"}
    watcher._counts = {"needs_you": 1}

    def must_not_run(*a, **k):  # any DB touch while locked is the defect itself
        raise AssertionError("current() touched the connection while a poll held the lock")

    monkeypatch.setattr(watcher, "_connect", must_not_run)
    monkeypatch.setattr(watcher, "_read_unlocked", must_not_run)

    assert watcher._db_lock.acquire(blocking=False)  # a poll tick is "in flight"
    try:
        revisions, counts = watcher.current()
    finally:
        watcher._db_lock.release()

    assert revisions == {"runs": "7:1:99"}
    assert counts == {"needs_you": 1}


def test_reads_serialize_across_threads_on_the_shared_connection(monkeypatch):
    """The other half of that pin: every path that queries the shared connection (`_read`, `_snapshot`,
    `_ensure_conn`, `_close_conn`) goes through `_db_lock`, so two threads can never be inside SQLite at once."""
    import threading as _threading

    watcher = live_mod.Watcher("irrelevant.db")
    inside = _threading.Event()
    overlaps: list[str] = []

    def instrumented_read():
        if inside.is_set():
            overlaps.append("two threads were inside the query at once")
        inside.set()
        try:
            import time as _time
            _time.sleep(0.02)
            return {"runs": "1:1:1"}, {"needs_you": 0}
        finally:
            inside.clear()

    monkeypatch.setattr(watcher, "_read_unlocked", instrumented_read)

    threads = [_threading.Thread(target=watcher._read) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert overlaps == []


# A stream that never ends holds a graceful shutdown until its timeout, on every restart and every upgrade.

def test_a_stream_lets_go_the_moment_the_server_says_it_is_going_away():
    """The soonest the old loop could notice anything but a frame was its 20-second ping."""
    from core.api.v1.runs import _until_shutdown

    async def scenario():
        sub = live_mod.Subscription()
        stop = asyncio.Event()
        seen = []

        async def read():
            async for frame in _until_shutdown(sub, stop, quiet_after=30.0):
                seen.append(frame)

        reader = asyncio.create_task(read())
        sub.offer(("rev", {"v": {"events": "1"}}))
        await asyncio.sleep(0.05)
        stop.set()
        # A tenth of a second against a 30-second quiet window: if this needed the window
        # to expire it would time out here rather than pass slowly.
        await asyncio.wait_for(reader, timeout=1.0)
        assert seen == [("rev", {"v": {"events": "1"}})]

    asyncio.run(scenario())


def test_a_frame_that_arrives_as_the_server_stops_is_not_swallowed():
    """The pending `Queue.get` survives the loop deliberately."""
    from core.api.v1.runs import _until_shutdown

    async def scenario():
        sub = live_mod.Subscription()
        stop = asyncio.Event()
        seen = []

        async def read():
            async for frame in _until_shutdown(sub, stop, quiet_after=0.05):
                seen.append(frame)

        reader = asyncio.create_task(read())
        for n in range(3):
            await asyncio.sleep(0.08)          # let the quiet window expire between frames
            sub.offer(("rev", {"v": {"events": str(n)}}))
        await asyncio.sleep(0.1)
        stop.set()
        await asyncio.wait_for(reader, timeout=2.0)

        frames = [f for f in seen if f is not None]
        assert [f[1]["v"]["events"] for f in frames] == ["0", "1", "2"], 'a frame went missing across the quiet windows'

    asyncio.run(scenario())


def test_a_quiet_stream_still_says_something():
    """An idle stream that stops emitting is indistinguishable from a dead one to every proxy in between."""
    from core.api.v1.runs import _until_shutdown

    async def scenario():
        sub = live_mod.Subscription()
        stop = asyncio.Event()
        seen = []

        async def read():
            async for frame in _until_shutdown(sub, stop, quiet_after=0.05):
                seen.append(frame)
                if len(seen) >= 2:
                    stop.set()

        await asyncio.wait_for(asyncio.create_task(read()), timeout=2.0)
        assert seen[:2] == [None, None], f"a quiet window produced no ping: {seen}"

    asyncio.run(scenario())


def test_the_app_carries_a_shutdown_event_even_when_nobody_runs_its_lifespan():
    """`TestClient(create_app(db))` without a `with` never enters a lifespan."""
    from core.api import create_app

    app = create_app()
    assert isinstance(app.state.shutting_down, asyncio.Event)
    assert not app.state.shutting_down.is_set()


def test_the_hello_frame_carries_the_build_the_tab_is_talking_to():
    """The server half of the reload seam, which is the half that can break silently."""
    from core import version as version_mod

    identity = version_mod.identity()
    assert identity.get("build_hash"), '`hello` carries no build hash'
    assert "hello" in live_mod.FRAME_NAMES


async def _collect_until(sub, wanted: str, *, seconds: float = 5.0) -> list[str]:
    names: list[str] = []
    async with asyncio.timeout(seconds):
        while wanted not in names:
            name, _payload = await sub.queue.get()
            names.append(name)
    return names


def test_a_connect_failure_does_not_end_the_poll_loop(tmp_path, monkeypatch):
    """`_ensure_conn` ran outside the loop's only `except`, so one failed open ended the task."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()
    monkeypatch.setattr(live_mod, "_IDLE_TICK_S", 0.05)

    async def scenario():
        watcher = live_mod.Watcher(path)
        real = watcher._connect
        failures = []

        def flaky():
            if not failures:
                failures.append(1)
                raise OSError("disk hiccup")
            return real()

        monkeypatch.setattr(watcher, "_connect", flaky)
        sub = watcher.subscribe()
        try:
            await _collect_until(sub, "rev")
            assert failures == [1]
            assert watcher._task is not None and not watcher._task.done()
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())


def test_a_failed_activity_snapshot_is_retried_and_does_not_end_the_poll_loop(tmp_path, monkeypatch):
    """`_snapshot` was the other call outside the handler."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()
    monkeypatch.setattr(live_mod, "_IDLE_TICK_S", 0.05)
    monkeypatch.setattr(live_mod, "_BUSY_TICK_S", 0.05)

    async def scenario():
        watcher = live_mod.Watcher(path)
        real = watcher._snapshot
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("bad row")
            return real()

        monkeypatch.setattr(watcher, "_snapshot", flaky)
        sub = watcher.subscribe()
        try:
            names = await _collect_until(sub, "activity")
            assert len(calls) >= 2, "the failed snapshot was never retried"
            assert "activity" in names
            assert watcher.last_error is None or "bad row" not in watcher.last_error
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())


def test_a_dead_poll_task_is_restarted_for_the_tabs_already_listening(tmp_path):
    """The task used to restart only inside `subscribe()`, which an already-connected tab never calls again."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()

    async def scenario():
        watcher = live_mod.Watcher(path)
        sub = watcher.subscribe()
        try:
            first = watcher._task
            first.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await first
            assert first.done()
            watcher.ensure_running()
            assert watcher._task is not first and not watcher._task.done()
            before = watcher.ticks
            async with asyncio.timeout(5):
                while watcher.ticks == before:
                    await asyncio.sleep(0.05)
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())


def test_the_failure_is_on_the_watcher_until_the_first_good_poll(tmp_path, monkeypatch):
    """`last_error` is what the endpoint reads to stop pinging over a feed that has stopped."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()
    monkeypatch.setattr(live_mod, "_IDLE_TICK_S", 0.05)

    async def scenario():
        watcher = live_mod.Watcher(path)
        real = watcher._connect
        broken = {"on": True}

        def flaky():
            if broken["on"]:
                raise OSError("disk hiccup")
            return real()

        monkeypatch.setattr(watcher, "_connect", flaky)
        sub = watcher.subscribe()
        try:
            async with asyncio.timeout(5):
                while watcher.last_error is None:
                    await asyncio.sleep(0.01)
            assert "disk hiccup" in watcher.last_error
            broken["on"] = False
            async with asyncio.timeout(5):
                while watcher.last_error is not None:
                    await asyncio.sleep(0.01)
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())


def test_the_feed_is_healthy_while_polls_complete_and_not_once_they_stop(tmp_path, monkeypatch):
    """`feed_error` is what the live endpoint tells a tab and reads before pinging."""
    import threading

    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()
    monkeypatch.setattr(live_mod, "_IDLE_TICK_S", 0.05)
    monkeypatch.setattr(live_mod, "_FEED_STALE_S", 0.4)
    hung = threading.Event()
    release = threading.Event()

    async def scenario():
        watcher = live_mod.Watcher(path)
        real = watcher._read

        def maybe_hung():
            if hung.is_set():
                release.wait(10)
            return real()

        monkeypatch.setattr(watcher, "_read", maybe_hung)
        sub = watcher.subscribe()
        try:
            await _collect_until(sub, "rev")
            assert watcher.feed_error is None
            hung.set()
            async with asyncio.timeout(5):
                while watcher.feed_error is None:
                    await asyncio.sleep(0.02)
            assert watcher.last_error is None, "a hung poll raises nothing: the age is what says so"
            release.set()
            async with asyncio.timeout(5):
                while watcher.feed_error is not None:
                    await asyncio.sleep(0.02)
        finally:
            release.set()
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())


def test_a_watcher_restarted_after_every_tab_closed_has_a_clean_feed_until_its_first_poll_is_late(tmp_path, monkeypatch):
    """The age of the last good poll is the age of a task that ran before."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()
    monkeypatch.setattr(live_mod, "_IDLE_TICK_S", 0.05)
    monkeypatch.setattr(live_mod, "_FEED_STALE_S", 0.4)

    async def scenario():
        watcher = live_mod.Watcher(path)
        sub = watcher.subscribe()
        await _collect_until(sub, "rev")
        watcher.unsubscribe(sub)
        await watcher.aclose()                              # every tab closed
        await asyncio.sleep(0.6)                            # longer than the feed may be silent
        sub = watcher.subscribe()                           # the next tab starts the task again
        try:
            assert watcher.feed_error is None, "the last poll of the task before said how old it was, not how this one stands"
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())


def test_the_first_good_poll_after_a_failure_pings_at_once(tmp_path, monkeypatch):
    """A tab that was told the feed is failing goes live on the next ping."""
    from tests.doubles import fresh_db

    path = tmp_path / "live.db"
    fresh_db(path).close()
    monkeypatch.setattr(live_mod, "_IDLE_TICK_S", 0.05)
    monkeypatch.setattr(live_mod, "_BUSY_TICK_S", 0.05)
    monkeypatch.setattr(live_mod, "_PING_EVERY_S", 30.0)

    async def scenario():
        watcher = live_mod.Watcher(path)
        real = watcher._read
        broken = {"on": False}

        def flaky():
            if broken["on"]:
                raise RuntimeError("a read failed")
            return real()

        monkeypatch.setattr(watcher, "_read", flaky)
        sub = watcher.subscribe()
        try:
            await _collect_until(sub, "ping")             # the first tick pings
            broken["on"] = True
            async with asyncio.timeout(5):
                while watcher.last_error is None:
                    await asyncio.sleep(0.01)
            broken["on"] = False
            while not sub.queue.empty():
                sub.queue.get_nowait()
            await _collect_until(sub, "ping", seconds=3.0)  # thirty seconds had not passed since the last
        finally:
            watcher.unsubscribe(sub)
            await watcher.aclose()

    asyncio.run(scenario())
