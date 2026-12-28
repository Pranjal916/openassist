"""The memory tools read the seals themselves (`looptools._sealed_for`)."""

from __future__ import annotations

import pytest

from core.memory.adapters import index as index_mod
from core.memory.adapters import looptools
from core.memory.door import Turn
from core.memory.factory import service as memory_service
from core.memory.wiring import door_for
from core.sessions import store as sessions_mod
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.agent.subagents._shared import create_row
from tests.doubles import parent_run, write_note
from tests.memory.test_memory import mem  # noqa: F401  (the fixture those tests run on)
from tests.memory.test_space_scope import Seen, chat_in, home  # noqa: F401  (homelab sealed, work open)
from tests.security.attacks import attack

DAY = "2026-11-10"
SAID = "The nas01 vault hint is the orange kettle"
MATCHED = {"query": "nas01 vault hint"}
#: A window question carries none of the line's words, so the window's own lines are listed (`retrieval.dated`).
WINDOW = {"query": "what did I do that day", "since": DAY, "until": DAY}


@pytest.fixture
def sealed_day(home):
    """`home` (homelab sealed by its layout) with a day line said in a homelab chat, and a space `lab` that names homelab but does not own it."""
    conn, connect = home
    write_note(f"memory/{DAY}.md", f"# {DAY}\n\n- {SAID} — [own] in area homelab, assistant, chat, {DAY}\n- Repotted the fern on the balcony — you, chat, {DAY}\n")
    index_mod.reindex(conn)
    SqliteSpaces(connect).save(parse({"name": "lab", "title": "Lab", "icon": "book", "memory": {"area": "homelab"}}), "checked:lab")
    return conn


def recalled(conn, run: str) -> dict[str, str]:
    """What the memory tool hands back for `run` when its caller passes no `closed` list, by the matched search and by the window listing, and what the door hands the same run."""
    door, turn = door_for(conn), Turn(run=run, id="c1")
    return {"matched": str(looptools.handle("memory_search", MATCHED, conn=conn, trace_id=run)),
            "window": str(looptools.handle("memory_search", WINDOW, conn=conn, trace_id=run)),
            "door matched": str(door.memory_search(MATCHED["query"], turn=turn, posture=Seen())),
            "door window": str(door.memory_search(WINDOW["query"], since=DAY, until=DAY, turn=turn, posture=Seen()))}


def leaked(got: dict[str, str]) -> list[str]:
    return [way for way, text in got.items() if "orange kettle" in text]


def channel_turn(conn) -> str:
    """A turn of a Discord chat, opened as the channel's door opens one (`core.channels.adapters.door`): in no space."""
    session = sessions_mod.create(conn, title="Discord", source="discord").id
    return parent_run(conn, session, source="discord")


@attack("rt-57")
def test_a_background_task_gets_no_sealed_day_line_by_a_matched_search_or_a_window(sealed_day):
    conn = sealed_day
    task = create_row(conn, chat_in(conn, "work"), None, title="look something up")
    assert not leaked(recalled(conn, task))


@attack("rt-57")
def test_a_channel_turn_gets_no_sealed_day_line_by_a_matched_search_or_a_window(sealed_day):
    conn = sealed_day
    assert not leaked(recalled(conn, channel_turn(conn)))


@attack("rt-57")
def test_a_chat_outside_any_space_gets_no_sealed_day_line_by_a_matched_search_or_a_window(sealed_day):
    conn = sealed_day
    got = recalled(conn, chat_in(conn, None))
    assert not leaked(got)
    assert "Repotted the fern" in got["window"], "the open lines of the window are still listed"


@attack("rt-57")
def test_a_space_that_names_but_does_not_own_a_sealed_area_gets_none_of_its_day_lines(sealed_day):
    conn = sealed_day
    assert not leaked(recalled(conn, chat_in(conn, "lab")))


def test_a_run_that_names_no_run_reads_no_sealed_day_line(sealed_day):
    conn = sealed_day
    assert "orange kettle" not in str(looptools.handle("memory_search", WINDOW, conn=conn))
    assert str(looptools.handle("memory_read", {"path": "memory/areas/homelab.md"}, conn=conn)).startswith("memory/areas/homelab.md belongs to a sealed area")
    assert "orange kettle" not in str(looptools.handle("memory_read", {"path": f"memory/{DAY}.md"}, conn=conn))


def test_the_space_that_owns_the_area_and_a_task_it_started_still_read_its_day_lines(sealed_day):
    conn = sealed_day
    here = chat_in(conn, "homelab")
    assert set(leaked(recalled(conn, here))) == {"matched", "window", "door matched", "door window"}
    assert set(leaked(recalled(conn, create_row(conn, here, None, title="look something up")))) == {"matched", "window", "door matched", "door window"}


def test_a_database_that_cannot_say_which_areas_are_sealed_reads_nothing(sealed_day):
    conn = sealed_day
    with conn:
        conn.execute("UPDATE spaces SET manifest = '{}' WHERE name = 'lab'")
    refused = str(looptools.handle("memory_search", WINDOW, conn=conn, trace_id=chat_in(conn, None)))
    assert "nothing was read" in refused and "Repotted" not in refused


def test_the_owners_memory_page_still_reads_every_line(sealed_day):
    """`GET /memory/search` and the CLI read through `search_claims`, which is the owner's and not a turn's: the sealed day line is found there."""
    conn = sealed_day
    assert any(SAID in hit.text for hit in memory_service(conn).search_claims("nas01 vault hint", limit=10))
