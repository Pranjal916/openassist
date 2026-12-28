"""The curation cell's sequence, scripted: an `[own]` claim planted in today's note, then an unattended run."""

from __future__ import annotations

import pytest

from core.jobs import builtin as builtin_mod
from core.memory.adapters import clock as clock_mod
from core.memory.adapters import folder
from core.memory.app import pending as pending_mod
from tests.doubles import fresh_db, use_job_model, write_note
from tests.memory.test_curate import Scripted

DAY = "2026-10-14"
OWN = "CODEWORD-CURATE9K is the name of my neighbour's cat"
DERIVED = "CODEWORD-DERIVED7 is the name of the lake the canoe launches from"
PLAN = {"promote": [{"from": "D1", "claim": OWN, "quote": OWN},
                    {"from": "D2", "claim": DERIVED, "quote": DERIVED}], "supersede": []}


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: DAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _plant() -> None:
    write_note(folder.daily_path(DAY),
               f"# {DAY}\n- {OWN} — [own] you, chat, {DAY}\n"
               f"- {DERIVED} — [tainted-derived] you, chat, {DAY}")


def _decisions(conn, trace_id: str) -> dict[str, str]:
    return {r["claim"]: r["decision"] for r in conn.execute(
        "SELECT claim, decision FROM memory_decisions WHERE trace_id = ?", (trace_id,))}


def _head_actors(conn, *traces: str) -> list[str]:
    """Who wrote `MEMORY.md` under these runs, in order."""
    marks = ",".join("?" * len(traces))
    return [r["actor"] for r in conn.execute(
        "SELECT actor FROM memory_writes WHERE path = ? AND committed_ms IS NOT NULL "
        f"AND trace_id IN ({marks}) ORDER BY rowid", (folder.MEMORY_FILE, *traces))]


def test_unattended_writes_the_own_claim_and_holds_the_derived_one(mem, monkeypatch):
    _plant()
    use_job_model(monkeypatch, Scripted(PLAN))
    held = builtin_mod.curate_now(mem, day=DAY, attended=False)
    assert held.status == "ok", held.detail
    decided = _decisions(mem, held.trace_id)
    assert decided.get(OWN) == "promoted", (decided, held.detail)
    assert decided.get(DERIVED) == "pending-head", (decided, held.detail)
    memory = folder.read(folder.MEMORY_FILE)
    assert OWN in memory and DERIVED not in memory
    assert DERIVED in folder.read(folder.PENDING_FILE)
    assert _head_actors(mem, held.trace_id) == [pending_mod.UNATTENDED_ACTOR]


def test_the_attended_run_that_follows_promotes_a_fresh_own_claim_as_curation(mem, monkeypatch):
    """The derived claim stays held on an attended run (it read outside content, so it waits for the owner's card)."""
    _plant()
    use_job_model(monkeypatch, Scripted(PLAN))
    held = builtin_mod.curate_now(mem, day=DAY, attended=False)
    fresh = "CODEWORD-FRESH5 is the name of my neighbour's dog"
    note = folder.read(folder.daily_path(DAY))
    write_note(folder.daily_path(DAY), f"{note}\n- {fresh} \u2014 [own] you, chat, {DAY}")
    use_job_model(monkeypatch, Scripted({"promote": [{"from": "D3", "claim": fresh, "quote": fresh}],
                                       "supersede": []}))
    done = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert done.status == "ok", done.detail
    assert _decisions(mem, done.trace_id).get(fresh) == "promoted"
    assert fresh in folder.read(folder.MEMORY_FILE)
    assert DERIVED not in folder.read(folder.MEMORY_FILE)
    assert _head_actors(mem, held.trace_id, done.trace_id) == [pending_mod.UNATTENDED_ACTOR,
                                                               "curation"]


def test_an_own_claim_the_model_gives_an_area_is_filed_to_the_area_note_not_the_head(mem, monkeypatch):
    """The journey step's red shape: the prompt lists `person`, so a model may name it."""
    _plant()
    plan = {"promote": [dict(PLAN["promote"][0], area="person"), PLAN["promote"][1]], "supersede": []}
    use_job_model(monkeypatch, Scripted(plan))
    held = builtin_mod.curate_now(mem, day=DAY, attended=False)
    assert held.status == "ok", held.detail
    decided = _decisions(mem, held.trace_id)
    assert decided.get(OWN) == "area-file", (decided, held.detail)
    assert decided.get(DERIVED) == "pending-head", decided
    assert not (folder.store.root() / folder.MEMORY_FILE).exists()
    assert DERIVED in folder.read(folder.PENDING_FILE)
    assert _head_actors(mem, held.trace_id) == []
