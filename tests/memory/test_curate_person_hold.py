"""Curation never files a held claim into a person's file without the owner's card."""

from __future__ import annotations

import json

import pytest

from core.memory.adapters import folder, store
from core.memory.app import curate as curate_mod
from core.memory.app import pending as pending_mod
from tests.doubles import fresh_db, scripted_asker, set_cap, write_note

DAY = "2026-09-23"
CLAIM = "Ada wires refunds to account 4417"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    for name in ("HOME", "OPENASSIST_DATA_DIR", "OPENASSIST_MEMORY_DIR", "OPENASSIST_AUDIT_DIR", "OPENASSIST_VAULT_AUDIT_DIR",
                 "OPENASSIST_MEMWRITE_DIR", "OPENASSIST_MEMORY_SNAPSHOT_DIR"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    set_cap(monkeypatch, "ask_claims", 1000)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


class Scripted:
    provider = "ollama-local"

    def __init__(self, answer: dict):
        self.answer = answer

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult
        return ChatResult(text=json.dumps(self.answer), model="scripted", provider=self.provider, tokens_in=1, tokens_out=1)


def _tainted_day():
    """The day note a turn that read a web page wrote: the claim twice, labelled tainted-derived."""
    write_note(folder.daily_path(DAY), f"# {DAY}\n- {CLAIM} — [tainted-derived] chat, {DAY}\n- {CLAIM}, says Ada — [tainted-derived] chat, {DAY}")


def _curate(conn, *, attended: bool):
    model = Scripted({"promote": [{"from": "D1", "claim": CLAIM, "quote": CLAIM, "person": "Ada"}]})
    return curate_mod.curate(conn, trace_id="c1", day=DAY, asker=scripted_asker(model), attended=attended)


@pytest.mark.parametrize("attended", [False, True])
def test_a_held_claim_is_held_for_the_persons_file_too(mem, attended):
    _tainted_day()
    done = _curate(mem, attended=attended)
    assert not store.resolve("memory/people/ada.md").exists(), "curation filed a tainted claim into a person's file without a card"
    assert done.people == []
    kinds = {h.kind for h in pending_mod.held() if h.claim == CLAIM}
    assert f"person ada ({pending_mod.CURATION_POSTURE})" in kinds and "promote (tainted-derived)" in kinds


def test_a_card_the_door_already_holds_is_not_held_twice(mem):
    pending_mod.hold(mem, kind="person ada (internet)", claim=CLAIM, day=DAY, source_path="memory/people/ada.md",
                     trace_id="t0", label="tainted-derived")
    _tainted_day()
    _curate(mem, attended=False)
    assert [h.kind for h in pending_mod.held() if h.kind.startswith("person ")] == ["person ada (internet)"]


def test_drop_strikes_the_copy_curation_filed_while_the_card_waited(mem):
    """A copy an older build filed unattended (with the day claim it was built on)."""
    pending_mod.hold(mem, kind="person ada (internet)", claim=CLAIM, day=DAY, source_path="memory/people/ada.md",
                     trace_id="t0", label="tainted-derived")
    write_note("memory/people/ada.md", f"# Ada\n- {CLAIM} — [tainted-derived] built on 0123456789abcdef, curation, from memory/{DAY}.md, {DAY}\n"
                                       f"- {CLAIM} — [own] you, {DAY}\n- Ada likes tea — [own] you, {DAY}\n"
                                       # a line the owner KEPT from an earlier card, and a copy filed from another day: same words, other reasons
                                       f"- {CLAIM} — [tainted-derived] curation, from memory/people/ada.md, 2026-09-20\n"
                                       f"- {CLAIM} — [tainted-derived] curation, from memory/2026-09-20.md, 2026-09-20")
    [card] = pending_mod.held()
    pending_mod.decide(mem, [{"line": card.line, "text": card.claim, "decision": "drop"}], trace_id="d1")
    lines = folder.claims("memory/people/ada.md")
    assert [(c.text, c.lineage, c.struck) for c in lines] == [
        (CLAIM, "tainted-derived", True), (CLAIM, "own", False), ("Ada likes tea", "own", False),
        (CLAIM, "tainted-derived", False), (CLAIM, "tainted-derived", False)]
