"""Rung 2 — what every comparable harness does inside a turn, and this one did not."""

from __future__ import annotations

from unittest import mock

from core.agent.loop import runbus as runbus_mod


def test_two_turns_in_one_conversation_take_the_same_lock():
    """The mechanism, unit-level."""
    a = runbus_mod._conversation_lock("conv-1")
    b = runbus_mod._conversation_lock("conv-1")
    assert a is b
    assert runbus_mod._conversation_lock("conv-2") is not a


def test_a_run_with_no_conversation_takes_no_lock_at_all():
    """A job, a probe, an eval."""
    assert runbus_mod._hold_conversation(None, "trace-x") is None
    assert runbus_mod._hold_conversation("", "trace-x") is None


def test_the_second_turn_waits_and_says_so_rather_than_running_beside_the_first():
    """Both halves in one test, because either alone is the wrong behaviour."""
    frames: list[tuple[str, str]] = []
    with mock.patch.object(runbus_mod, "publish",
                           lambda trace, name, payload: frames.append((trace, name))):
        first = runbus_mod._hold_conversation("conv-busy", "trace-a")
        assert first is not None
        assert frames == [], "an uncontended turn published something new"

        import threading

        got: list[object] = []

        def second():
            got.append(runbus_mod._hold_conversation("conv-busy", "trace-b"))

        waiter = threading.Thread(target=second)
        waiter.start()
        waiter.join(timeout=0.5)
        assert waiter.is_alive(), "the second turn did not wait for the first"
        assert ("trace-b", "queued") in frames, 'the waiting turn published no `queued` frame'

        first.release()
        waiter.join(timeout=2.0)
        assert not waiter.is_alive(), "the second turn never got the conversation"
        assert got and got[0] is not None
        got[0].release()


def test_a_queued_turn_reads_the_conversation_as_it_is_when_it_starts(tmp_path, monkeypatch):
    """THE HALF THE LOCK ALONE DOES NOT FIX, and the reason `history_of` exists."""
    from tests.doubles import fresh_db
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunRequest
    from core.sessions import store as sessions_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    try:
        session = sessions_mod.create(conn, title="t")
        sessions_mod.append(conn, session.id, "user", "first question")
        asked = sessions_mod.append(conn, session.id, "user", "second question")
        stale = RunRequest(text="second question", history=(), history_of=session.id,
                           asked_id=asked.id)

        # …and then the first turn's answer lands, while the second is still queued.
        sessions_mod.append(conn, session.id, "assistant", "the first answer")

        fresh = run_mod._with_current_history(conn, stale)
        said = [row.get("content") for row in fresh.history]
        assert "the first answer" in said, 'the queued turn answered without the answer it was waiting for'
        assert "second question" not in said, 'the turn being answered is the TASK, not context for itself'
    finally:
        conn.close()


def test_a_turn_drops_its_own_row_when_a_later_one_is_queued_behind_it(tmp_path, monkeypatch):
    """The turn being answered is found by its row, never by its place: with a third question typed while it waited."""
    from tests.doubles import fresh_db
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunRequest
    from core.sessions import store as sessions_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    try:
        session = sessions_mod.create(conn, title="t")
        sessions_mod.append(conn, session.id, "user", "first question")
        asked = sessions_mod.append(conn, session.id, "user", "second question")
        sessions_mod.append(conn, session.id, "user", "third question")
        request = RunRequest(text="second question", history=(), history_of=session.id,
                             asked_id=asked.id)

        said = [row["content"] for row in run_mod._with_current_history(conn, request).history]
        assert "second question" not in said, said
        assert said == ["first question", "third question"], said
    finally:
        conn.close()


def test_a_turn_whose_own_row_says_nothing_still_keeps_the_answer_before_it(tmp_path, monkeypatch):
    """An empty question is not in a model's history at all."""
    from tests.doubles import fresh_db
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunRequest
    from core.sessions import store as sessions_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    try:
        session = sessions_mod.create(conn, title="t")
        sessions_mod.append(conn, session.id, "user", "first question")
        sessions_mod.append(conn, session.id, "assistant", "the first answer")
        asked = sessions_mod.append(conn, session.id, "user", "  ")
        request = RunRequest(text="what", history=(), history_of=session.id, asked_id=asked.id)

        said = [row["content"] for row in run_mod._with_current_history(conn, request).history]
        assert said == ["first question", "the first answer"], said
    finally:
        conn.close()


def test_a_request_that_names_no_conversation_keeps_its_own_history():
    """Every caller with nothing to re-read — the scheduler, eval, a resume replaying its own checkpoint."""
    from core.agent.loop.outcome import RunRequest

    from core.agent.loop import run as run_mod

    given = RunRequest(text="x", history=({"role": "user", "content": "kept"},))
    assert run_mod._with_current_history(None, given) is given


def test_an_unreadable_conversation_leaves_the_snapshot_alone():
    """A run continues on a slightly stale history; it never dies of one."""
    from core.agent.loop.outcome import RunRequest

    from core.agent.loop import run as run_mod

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("gone")

    given = RunRequest(text="x", history=({"role": "user", "content": "kept"},),
                       history_of="nope")
    assert run_mod._with_current_history(_Broken(), given).history == given.history


def test_the_credentials_container_is_not_a_shared_boundary(monkeypatch):
    """R15's one owed test: `is_shared()` is unchanged, and it is a HOST-path guard."""
    from core.clients import hostd as hostd_client

    # `is_shared()` takes no argument — it asks what THIS process's resolved address means, which is the whole
    # point: the question is "was I pointed somewhere, or did I inherit the box's one daemon", and an argument
    # would let a caller ask it about an address it is not using.
    monkeypatch.delenv(hostd_client.SHARED_BOUNDARY_ENV, raising=False)
    monkeypatch.delenv("OPENASSIST_HOSTD_URL", raising=False)

    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", "http://127.0.0.1:8787")
    assert hostd_client.is_shared() is True, 'the host-path guard stopped firing on the shared loopback daemon'

    # Every spelling of that same daemon, because three of them walked past a string
    # comparison once.
    for spelling in ("http://localhost:8787", "http://[::1]:8787",
                     "http://host.docker.internal:8787"):
        monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", spelling)
        assert hostd_client.is_shared() is True, f"{spelling} walked past the guard"

    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", "http://vault:8787")
    assert hostd_client.is_shared() is False, (
        "the deployment's own vault container was judged to be somebody else's "
        "boundary; it holds this assistant's own accounts")
