"""Curation asks its model in this process, on the background role's model (`models.background`)."""

from __future__ import annotations

import pytest

from core.jobs import builtin as builtin_mod
from core.memory.adapters import clock as clock_mod
from core.memory.adapters import folder
from core.memory.adapters import store
from tests.doubles import fresh_db, use_job_model, write_note
from tests.memory.test_curate import Scripted, _RawText

DAY = "2026-09-23"
PLAN = {"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                     "quote": "The NAS is called wrenlow"}], "supersede": []}
NO_MODEL = "no chat model is set — pick one in Settings → Models"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: DAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _a_day(*claims):
    lines = "\n".join(f"- {text} — you, chat, {DAY}" for text in claims)
    write_note(folder.daily_path(DAY), f"# {DAY}\n{lines}")


def _job():
    from types import SimpleNamespace
    return SimpleNamespace(name=builtin_mod.CURATE_JOB, tier="cheap", task="curate")


def _booked(conn, trace_id):
    return conn.execute("SELECT purpose, tokens_in, tokens_out, cost FROM events "
                        "WHERE trace_id = ? AND kind = 'model_call' ORDER BY ts, id", (trace_id,)).fetchall()


@pytest.mark.parametrize("entry", ["curate_now", "run_curate_job"])
def test_the_model_is_asked_in_this_process_and_the_promotion_lands(mem, monkeypatch, entry):
    _a_day("The NAS is called wrenlow")
    model = Scripted(PLAN)
    use_job_model(monkeypatch, model)
    if entry == "curate_now":
        outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    else:
        outcome = builtin_mod.run_curate_job(mem, _job(), tapped=True)
    assert outcome.status == "ok", outcome.detail
    assert "The NAS is called wrenlow." in folder.read(folder.MEMORY_FILE)
    assert len(model.asked) >= 1
    rows = _booked(mem, outcome.trace_id)
    assert len(rows) == len(model.asked) and {r["purpose"] for r in rows} <= {"curate", "extract"}
    assert sum(r["tokens_in"] for r in rows) == 10 * len(rows)


def test_one_bad_item_costs_that_item_not_the_day(mem, monkeypatch):
    _a_day("The NAS is called wrenlow")
    bad = {"from": "D1; rm -rf", "claim": "x", "quote": "x"}
    use_job_model(monkeypatch, Scripted({"promote": [bad, PLAN["promote"][0]], "supersede": []}))
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert outcome.status == "ok", outcome.detail
    rows = [tuple(r) for r in mem.execute(
        "SELECT decision, claim FROM memory_decisions WHERE trace_id = ? ORDER BY seq", (outcome.trace_id,))]
    assert ("dropped-ungrounded", "") in rows and ("promoted", "The NAS is called wrenlow.") in rows


def test_a_plan_naming_a_key_the_schema_does_not_is_refused_whole_and_writes_nothing(mem, monkeypatch):
    _a_day("The NAS is called wrenlow")
    use_job_model(monkeypatch, Scripted({**PLAN, "run": "rm -rf /"}))
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert outcome.status == "failed" and "the plan was refused" in outcome.detail
    assert not store.resolve(folder.MEMORY_FILE).exists()


class _Raises:
    def chat(self, *a, **k):
        raise RuntimeError("connection refused")


def test_a_model_that_fails_is_a_failed_run_that_says_so_and_books_no_tokens(mem, monkeypatch):
    _a_day("The NAS is called wrenlow")
    use_job_model(monkeypatch, _Raises())
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert outcome.status == "failed", outcome.detail
    assert "the model call did not complete" in outcome.detail and "connection refused" in outcome.detail
    assert _booked(mem, outcome.trace_id) == []
    assert mem.execute("SELECT status FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()[0] == "error"


def test_an_unusable_answer_still_books_the_tokens_the_model_spent(mem, monkeypatch):
    _a_day("The NAS is called wrenlow")
    use_job_model(monkeypatch, _RawText("I would rather not say."))
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert outcome.status == "failed", outcome.detail
    assert _booked(mem, outcome.trace_id)


def test_no_model_for_the_class_blocks_the_run_and_names_why(mem, monkeypatch):
    _a_day("The NAS is called wrenlow")
    model = Scripted(PLAN)
    use_job_model(monkeypatch, model, down=NO_MODEL)
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert outcome.status == "blocked" and outcome.detail.startswith(NO_MODEL), outcome.detail
    row = mem.execute("SELECT status, output FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()
    assert row["status"] == "blocked" and NO_MODEL in row["output"]
    assert not store.resolve(folder.MEMORY_FILE).exists() and model.asked == []


def test_a_struck_day_line_still_strikes_its_copy_with_no_model(mem, monkeypatch):
    write_note("MEMORY.md", f"# MEMORY\n- The NAS is called wrenlow — curation, from memory/{DAY}.md")
    _a_day("The NAS is called wrenlow", "The router is called edge")
    claim = folder.claims(f"memory/{DAY}.md")[0]
    folder.supersede(mem, claim.path, claim.line_no, actor="owner:chat", trace_id="f")
    use_job_model(monkeypatch, Scripted(PLAN), down=NO_MODEL)
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert [c.struck for c in folder.claims(folder.MEMORY_FILE)] == [True]
    assert outcome.status == "blocked", "the unstruck claim still needs a model"


def test_an_empty_day_asks_nothing_and_is_ok_with_no_model_to_be_had(mem, monkeypatch):
    model = Scripted(PLAN)
    use_job_model(monkeypatch, model, down=NO_MODEL)
    outcome = builtin_mod.curate_now(mem, day=DAY, attended=True)
    assert outcome.status == "ok", outcome.detail
    assert model.asked == []
