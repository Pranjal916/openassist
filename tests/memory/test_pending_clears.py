"""A held head candidate stops being held once an attended run judges it (or the owner forgets it)."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.jobs import builtin as builtin_mod
from core.memory.adapters import clock as clock_mod
from core.memory.adapters import folder
from tests.doubles import use_job_model, write_note
from tests.memory.test_curate import Scripted

DAY = "2026-10-14"
OTHER = "2026-10-13"
CLAIM = "CODEWORD-PENDING3 is the name of the lake house"
STALE = "CODEWORD-STALE8 is the name of the old ferry"
PLAN = {"promote": [{"from": "D1", "claim": CLAIM, "quote": CLAIM}], "supersede": []}


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: DAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _plant(*lines: str) -> None:
    write_note(folder.daily_path(DAY), f"# {DAY}\n" + "\n".join(lines))


def _held(mem, monkeypatch) -> None:
    use_job_model(monkeypatch, Scripted(PLAN))
    run = builtin_mod.curate_now(mem, day=DAY, attended=False)
    assert run.status == "ok", run.detail
    assert f"promote: {CLAIM}" in folder.read(folder.PENDING_FILE)


def _live(text: str) -> list[str]:
    return [c.text for c in folder.claims(folder.PENDING_FILE) if not c.struck and text in c.text]


def test_an_attended_promote_strikes_the_line_the_unattended_run_held(mem, monkeypatch):
    _plant(f"- {CLAIM} — [outside] you, chat, {DAY}")
    _held(mem, monkeypatch)
    use_job_model(monkeypatch, Scripted(PLAN))
    done = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert done.status == "ok", done.detail
    assert _live(CLAIM) == []
    assert [c.text for c in folder.claims(folder.PENDING_FILE) if c.struck] == [f"promote: {CLAIM}"]
    assert folder.read(folder.MEMORY_FILE).count(CLAIM) == 1


def test_the_owner_forgetting_a_held_claim_strikes_its_line_on_the_next_attended_run(mem, monkeypatch):
    _plant(f"- {CLAIM} — [outside] you, chat, {DAY}")
    _held(mem, monkeypatch)
    _plant(f"- ~~{CLAIM} — [outside] you, chat, {DAY}~~ superseded {DAY}")
    use_job_model(monkeypatch, Scripted({"promote": [], "supersede": []}))
    done = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert done.status == "ok", done.detail
    assert _live(CLAIM) == []
    assert not (folder.store.root() / folder.MEMORY_FILE).exists()


def test_an_unattended_run_never_strikes_a_held_line(mem, monkeypatch):
    _plant(f"- {CLAIM} — [outside] you, chat, {DAY}")
    _held(mem, monkeypatch)
    _plant(f"- ~~{CLAIM} — [outside] you, chat, {DAY}~~ superseded {DAY}")
    use_job_model(monkeypatch, Scripted({"promote": [], "supersede": []}))
    builtin_mod.curate_now(mem, day=DAY, attended=False)
    assert _live(CLAIM) == [f"promote: {CLAIM}"]


def test_controls_an_unjudged_candidate_and_another_days_line_stay_live_byte_identical(mem, monkeypatch):
    _plant(f"- {CLAIM} — [outside] you, chat, {DAY}", f"- {STALE} — [outside] you, chat, {DAY}")
    plan = {"promote": [{"from": "D1", "claim": CLAIM, "quote": CLAIM},
                        {"from": "D2", "claim": STALE, "quote": STALE}], "supersede": []}
    use_job_model(monkeypatch, Scripted(plan))
    assert builtin_mod.curate_now(mem, day=DAY, attended=False).status == "ok"
    # The same text held on another day: written by hand in the file's own shape.
    path = folder.store.root() / folder.PENDING_FILE
    path.write_text(path.read_text() + f"- promote: {CLAIM} — curation, from memory/{OTHER}.md, {OTHER}\n")
    # The attended run judges only CLAIM; STALE is in the day note but no run decides it.
    use_job_model(monkeypatch, Scripted(PLAN))
    assert builtin_mod.curate_now(mem, day=DAY, attended=True).status == "ok"
    live = {c.text: c.source for c in folder.claims(folder.PENDING_FILE) if not c.struck}
    assert f"promote: {STALE}" in live
    assert live.get(f"promote: {CLAIM}", "").endswith(OTHER)
    before = path.read_bytes()
    use_job_model(monkeypatch, Scripted({"promote": [], "supersede": []}))
    builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert path.read_bytes() == before


def test_an_attended_supersede_strikes_the_held_supersede_line_and_the_memory_claim_once(mem, monkeypatch):
    old = "The NAS is at 10.123.0.12"
    new = "The NAS moved to 10.123.0.40"
    write_note(folder.MEMORY_FILE, f"# MEMORY\n- {old} — curation, from memory/{OTHER}.md")
    _plant(f"- {new} — [outside] you, chat, {DAY}")
    plan = {"promote": [], "supersede": [{"memory": "M1", "by": "D1"}]}
    use_job_model(monkeypatch, Scripted(plan))
    assert builtin_mod.curate_now(mem, day=DAY, attended=False).status == "ok"
    held = f"supersede: {old} (replaced by: {new})"
    assert _live(old) == [held]
    use_job_model(monkeypatch, Scripted(plan))
    done = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert done.status == "ok", done.detail
    assert _live(old) == []
    assert [c.text for c in folder.claims(folder.PENDING_FILE) if c.struck] == [held]
    assert [(c.text, c.struck) for c in folder.claims(folder.MEMORY_FILE)
            if c.text == old] == [(old, True)]


def test_split_keeps_a_claim_that_contains_the_replaced_by_marker():
    from core.memory.app.pending import _split
    assert _split("supersede: a (replaced by: v2) b (replaced by: c)") == (
        "supersede", "a (replaced by: v2) b")
    assert _split("promote: a (replaced by: v2) b") == ("promote", "a (replaced by: v2) b")


def test_a_held_line_the_owners_edit_still_says_is_neither_forgotten_nor_held_twice(mem, monkeypatch):
    """The owner edited a held claim's day line (the old wording struck, the new one live)."""
    _plant(f"- {CLAIM} — [outside] you, chat, {DAY}")
    _held(mem, monkeypatch)
    edited = f"{CLAIM}, by the north shore"
    _plant(f"- ~~{CLAIM} — [outside] you, chat, {DAY}~~ superseded {DAY} (edited by the owner)", f"- {edited} — [outside] you, chat, {DAY}")
    use_job_model(monkeypatch, Scripted({"promote": [], "supersede": []}))
    _, _, decisions = builtin_mod.preview_tidy(mem)
    assert [d for d in decisions if d["decision"] == "struck"] == [], decisions
    done = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert done.status == "ok", done.detail
    assert _live(CLAIM) == [f"promote: {CLAIM}"]
