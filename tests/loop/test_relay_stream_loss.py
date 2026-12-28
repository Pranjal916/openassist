"""The reader is told the moment the room's stream ends without an ending, not when the wait for the row is over."""

from __future__ import annotations

import asyncio
import concurrent.futures

import pytest

from core.clients import cell as cell_client
from core.agent.loop import relay as relay_mod, runbus as runbus_mod
from core.types import new_id
from tests.doubles import fresh_db


@pytest.fixture
def door(tmp_path, monkeypatch):
    db_path = tmp_path / "door.db"
    fresh_db(db_path).close()
    trace = new_id()
    runbus_mod.register(trace)
    seen_at_the_wait: list[list[str]] = []

    def waits(_db, trace_id, patience_s=None):
        # The relay is now where it used to wait out the run's cap: what a subscriber has been told by this point is what it saw all that time.
        seen_at_the_wait.append([name for name, _ in runbus_mod.backlog_of(trace_id)])
        return "error", "the agent went away"

    monkeypatch.setattr(relay_mod, "_wait_for_an_ending", waits)
    return db_path, trace, seen_at_the_wait


def _relay(db_path, trace) -> None:
    asyncio.run(relay_mod._relay(db_path, trace, None, concurrent.futures.Future()))


def test_a_stream_that_ends_with_no_ending_says_lost_before_it_waits(door, monkeypatch):
    db_path, trace, seen = door

    async def ends(_trace):
        yield "delta", {"label": "answer", "channel": "text", "block": "b", "text": "par"}

    monkeypatch.setattr(cell_client, "stream_turn", ends)
    _relay(db_path, trace)
    assert seen == [["delta", "lost"]], f"the reader was told nothing while the relay waited: {seen}"


def test_a_stream_the_agent_broke_says_lost_before_it_waits(door, monkeypatch):
    db_path, trace, seen = door

    async def breaks(_trace):
        yield "delta", {"label": "answer", "channel": "text", "block": "b", "text": "par"}
        raise cell_client.CellUnavailable("the room's stream ended: peer closed")

    monkeypatch.setattr(cell_client, "stream_turn", breaks)
    _relay(db_path, trace)
    assert seen == [["delta", "lost"]]


def test_the_frame_says_in_plain_words_that_the_agent_stopped_answering(door, monkeypatch):
    db_path, trace, _seen = door

    async def ends(_trace):
        return
        yield

    monkeypatch.setattr(cell_client, "stream_turn", ends)
    _relay(db_path, trace)
    lost = [payload for name, payload in runbus_mod.backlog_of(trace) if name == "lost"]
    assert len(lost) == 1, "one admission, not one before the wait and another after it"
    said = lost[0]["reason"]
    assert said.startswith("The agent stopped answering") and "room" not in said and "stream" not in said, said
