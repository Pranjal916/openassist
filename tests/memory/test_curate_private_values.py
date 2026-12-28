"""A tidy-up the owner pressed never files a line carrying a private value (an ID, a card, account or
passport number) as a plain fact about the owner: it holds it for the owner's card."""

from __future__ import annotations

import json

import pytest

from core.memory.adapters import folder
from core.memory.app import candidates as candidates_mod
from core.memory.app import curate as curate_mod
from core.memory.app import pending as pending_mod
from tests.doubles import fresh_db, scripted_asker, set_cap, write_note

DAY = "2026-11-17"
PASSPORT = "My passport number is X7731904"
BANK = "My savings account at Harbor Bank is 4401 2283 9917"
LIBRARY = "My library card number is 2938 4721"
PLAIN = "My sister Wren lives in Avalon"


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


def _owner_day(*claims: str) -> None:
    write_note(folder.daily_path(DAY), f"# {DAY}\n" + "\n".join(f"- {c} — [own] you, {DAY}" for c in claims))


@pytest.mark.parametrize("attended", [True, False])
def test_a_tidy_up_holds_private_values_for_the_owner_and_files_the_rest(mem, attended):
    _owner_day(PASSPORT, BANK, LIBRARY, PLAIN)
    plan = {"promote": [{"from": f"D{i}", "claim": c, "quote": c} for i, c in enumerate((PASSPORT, BANK, LIBRARY, PLAIN), start=1)]}
    done = curate_mod.curate(mem, trace_id="t1", day=DAY, asker=scripted_asker(Scripted(plan)), attended=attended)
    head = [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]
    assert head == [PLAIN], f"a private value was filed as a plain fact: {head}"
    held = {h.claim: h.kind for h in pending_mod.held()}
    assert {held.get(c) for c in (PASSPORT, BANK, LIBRARY)} == {curate_mod.PRIVATE_KIND}
    assert done.promoted == [PLAIN]


def test_a_private_value_from_an_area_waits_too(mem, monkeypatch):
    from core.memory.app import areas as areas_mod
    monkeypatch.setattr(areas_mod, "slug_of", lambda value, conn=None: "finance" if value else "")
    _owner_day(BANK)
    plan = {"promote": [{"from": "D1", "claim": BANK, "quote": BANK, "area": "finance"}]}
    curate_mod.curate(mem, trace_id="t1", day=DAY, asker=scripted_asker(Scripted(plan)), attended=True)
    assert not folder.claims("memory/areas/finance.md")
    assert {h.kind for h in pending_mod.held() if h.claim == BANK} == {"area finance"}


def test_a_kept_card_files_the_value_on_the_owners_word(mem):
    _owner_day(PASSPORT)
    plan = {"promote": [{"from": "D1", "claim": PASSPORT, "quote": PASSPORT}]}
    curate_mod.curate(mem, trace_id="t1", day=DAY, asker=scripted_asker(Scripted(plan)), attended=True)
    [card] = pending_mod.held()
    pending_mod.decide(mem, [{"line": card.line, "text": card.claim, "decision": "keep"}], trace_id="k1")
    assert [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck] == [PASSPORT]


@pytest.mark.parametrize("said,private", [
    (PASSPORT, True), (BANK, True), (LIBRARY, True), ("Card 4111-1111-1111-1111 is the travel card", True),
    ("My membership no. 88213 at the climbing gym", True),
    (PLAIN, False), ("I was born in 1990", False), ("The dentist is on 2026-11-18 at 10:30", False),
    ("We live at 1234 Elm Street", False), ("I run 5k three times a week", False), ("The mortgage is 410000", False),
    ("Routing 021000021 for rent", True), ("My member ID is 33104477219", True),
])
def test_what_counts_as_a_private_value(said, private):
    assert candidates_mod.private_value(said) is private


PIN = "parity: sign emails with a first name and keep replies short."


def _pinned_head(*days: str) -> None:
    pins = "\n".join(f"- {PIN} — [own] pin of c{i}, you, here, {d}" for i, d in enumerate(days))
    write_note(folder.MEMORY_FILE, f"# Memory\n\n## Pinned\n{pins}\n- Drafts are saved before sending. — [own] pin of cx, you, here, 2026-11-07\n\n## Facts\n")


@pytest.mark.parametrize("day_note", [True, False])
def test_a_tidy_up_strikes_the_repeats_of_a_pin_and_keeps_the_first(mem, day_note):
    """One fact pinned on three days stood three times; the owner's tidy-up keeps the first, whatever the day held."""
    _pinned_head("2026-11-06", "2026-11-07", "2026-11-10")
    if day_note:
        _owner_day(PLAIN)
    plan = {"promote": []}
    curate_mod.curate(mem, trace_id="t1", day=DAY, asker=scripted_asker(Scripted(plan)), attended=True)
    live = [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]
    assert live.count(PIN) == 1 and "Drafts are saved before sending." in live
    assert folder.claims(folder.MEMORY_FILE)[0].text == PIN and not folder.claims(folder.MEMORY_FILE)[0].struck


def test_an_unattended_run_leaves_the_pins_alone(mem):
    _pinned_head("2026-11-06", "2026-11-07")
    curate_mod.curate(mem, trace_id="t1", day=DAY, asker=scripted_asker(Scripted({"promote": []})), attended=False)
    assert [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck].count(PIN) == 2
