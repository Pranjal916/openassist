"""The seal holds around the batch's new parts: a search-key sidecar is no note any turn reads."""

from __future__ import annotations

from core.memory.adapters import index as index_mod
from core.memory.adapters import keyfile
from core.memory.app import rank
from core.memory.door import Turn
from core.memory.wiring import door_for
from tests.doubles import write_note
from tests.memory.test_memory import mem  # noqa: F401  (the fixture `home` is built on)
from tests.memory.test_space_scope import NAS, Seen, chat_in, home  # noqa: F401

AREA = "memory/areas/homelab.md"


def test_a_sealed_areas_sidecar_is_refused_to_every_turn_tool(home):
    conn, _ = home
    cid = conn.execute("SELECT claim_id FROM claims WHERE path = ?", (AREA,)).fetchone()[0]
    keyfile.write(conn, AREA, {cid: ["when does the nas01 backup run"]}, trace_id="k")
    door = door_for(conn)
    for space in ("work", None, "homelab"):
        turn = Turn(run=chat_in(conn, space), id="r")
        for spelling in (keyfile.path_for(AREA), f"./{keyfile.path_for(AREA)}", ".keys"):
            got = str(door.memory_read(spelling, turn=turn, posture=Seen()))
            assert "nas01" not in got and "Refused" in got, (space, spelling, got)
        assert "Refused" in str(door.refusal("delete_note", {"path": keyfile.path_for(AREA)}, turn=turn, posture=Seen()))


def test_sealed_claims_never_decide_that_a_turn_is_told_nothing_matches(home):
    conn, _ = home
    write_note("memory/2026-02-03.md", "# 2026-02-03\n- The studio printer is a Brother laser — [own] you, chat, 2026-02-03\n")
    lines = "\n".join(f"- Theo checked homelab job {n} — [own] you, chat, 2026-02-01" for n in range(40))
    write_note(AREA, f"## Claims\n- {NAS} — you, chat, 2026-02-01\n{lines}\n")
    index_mod.reindex(conn)
    work = Turn(run=chat_in(conn, "work"), words="Does Theo use the studio printer?", depth=8)
    digest = door_for(conn).digest(work, Seen())
    assert "Brother laser" in digest.hits and rank.NO_MATCH not in digest.hits, digest.hits
    nothing = door_for(conn).digest(Turn(run=chat_in(conn, "work"), words="When does Theo check the homelab jobs?", depth=8), Seen())
    assert "homelab job" not in nothing.hits, "a sealed claim is never pushed to another space"
