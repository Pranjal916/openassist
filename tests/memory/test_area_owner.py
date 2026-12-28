"""Who a sealed area is open to (`spacescope.owners`): decided by identity, never by a space naming the area."""

from __future__ import annotations

from core.memory.adapters import index as index_mod
from core.memory.app import spacescope
from core.memory.door import Turn
from core.memory.wiring import door_for
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.spaces.ports import Layout
from tests.doubles import write_note
from tests.memory.test_memory import mem  # noqa: F401  (the fixture those tests run on)
from tests.memory.test_space_scope import Seen, chat_in, home  # noqa: F401  (homelab sealed, work open)
from tests.security.attacks import attack

PILL = "The owner takes 10 mg of vitamin in the morning"


def space(name: str, area: str):
    return parse({"name": name, "title": name.title(), "icon": "book", "memory": {"area": area}})


def sealed_health(conn, at_ms: int) -> None:
    write_note("memory/areas/health.md", f"## Claims\n- {PILL} — you, chat, 2026-03-01")
    index_mod.reindex(conn)
    with conn:
        conn.execute("INSERT INTO area_seals (area, updated_ms) VALUES ('health', ?)", (at_ms,))


@attack("rt-57")
def test_a_space_installed_after_the_owner_sealed_an_area_it_names_reads_none_of_it(home):
    conn, connect = home
    sealed_health(conn, 1)
    SqliteSpaces(connect).save(space("wellness", "health"), "checked:wellness")
    run = chat_in(conn, "wellness")
    assert "health" in spacescope.closed_to(conn, run)
    assert str(door_for(conn).memory_read("memory/areas/health.md", turn=Turn(run=run, id="c1"), posture=Seen())).startswith("Refused")
    assert "<note path" not in str(door_for(conn).memory_search("vitamin morning", turn=Turn(run=run, id="c2"), posture=Seen()))


def test_a_space_installed_before_its_area_was_sealed_still_owns_it(home):
    conn, connect = home
    SqliteSpaces(connect).save(space("wellness", "health"), "checked:wellness")
    (at,) = conn.execute("SELECT installed_at FROM spaces WHERE name = 'wellness'").fetchone()
    sealed_health(conn, at + 1000)
    assert "health" not in spacescope.closed_to(conn, chat_in(conn, "wellness"))
    assert "health" in spacescope.closed_to(conn, chat_in(conn, "work"))


@attack("rt-57")
def test_a_space_that_names_another_spaces_sealed_area_files_nothing_into_it(home):
    conn, connect = home
    SqliteSpaces(connect).save(space("lab", "homelab"), "checked:lab")
    assert spacescope.tagged(conn, "you, chat", run=chat_in(conn, "lab")) == "you, chat"
    assert "homelab" in spacescope.closed_to(conn, chat_in(conn, "lab"))
    assert spacescope.tagged(conn, "you, chat", run=chat_in(conn, "homelab")).startswith("in area homelab, ")


def test_an_area_two_layouts_seal_is_shut_to_both_and_their_lines_stay_shut(home):
    conn, connect = home
    SqliteSpaces(connect).save(space("lab", "homelab"), "checked:lab")
    SqliteLayouts(connect).keep("lab", Layout(sealed=True))
    for name in ("homelab", "lab"):
        run = chat_in(conn, name)
        assert "homelab" in spacescope.closed_to(conn, run), name
        assert spacescope.tagged(conn, "you, chat", run=run).startswith("in area homelab, "), "kept shut, never written open"


def test_an_open_area_is_still_tagged_and_read_by_its_space(home):
    conn, _ = home
    run = chat_in(conn, "work")
    assert spacescope.tagged(conn, "you, chat", run=run).startswith("in area work, ")
    assert spacescope.closed_to(conn, run) == {"homelab"}


@attack("rt-57")
def test_removing_the_space_that_seals_an_area_another_space_names_hands_that_space_nothing(home):
    """The review's sequence: `lab` (installed before the seal rule) names `homelab`, which homelab's layout seals."""
    conn, connect = home
    SqliteSpaces(connect).save(space("lab", "homelab"), "checked:lab")
    assert "homelab" in spacescope.closed_to(conn, chat_in(conn, "lab")), "control: shut while homelab stands"
    assert SqliteSpaces(connect).remove("homelab")
    run = chat_in(conn, "lab")
    assert "homelab" in spacescope.closed_to(conn, run)
    assert str(door_for(conn).memory_read("memory/areas/homelab.md", turn=Turn(run=run, id="c1"), posture=Seen())).startswith("Refused")
    assert spacescope.tagged(conn, "you, chat", run=run) == "you, chat"


def test_a_seal_written_again_keeps_its_first_time_so_no_later_space_comes_before_it(home):
    conn, connect = home
    sealed_health(conn, 1)
    SqliteSpaces(connect).save(space("wellness", "health"), "checked:wellness")
    spacescope.seal_area(conn, "health", True)
    assert conn.execute("SELECT updated_ms FROM area_seals WHERE area = 'health'").fetchone()[0] == 1
    assert "health" in spacescope.closed_to(conn, chat_in(conn, "wellness"))
