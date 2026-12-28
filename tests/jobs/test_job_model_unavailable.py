"""A background job whose model does not answer leaves a `model_skip` row naming the member and why."""

from __future__ import annotations

import json

import pytest

from core.inference.model import ModelUnavailable
from core.jobs import builtin as builtin_mod
from core.jobs.scheduler.job import Job
from core.sessions import store as sessions_mod
from core.settings import store as settings_mod
from core.types import PASSED_OVER_STATUS, SENT_STATUS
from tests.doubles import fresh_db, use_job_model

TITLE = "Fix backup retention"
ECHOED = "the request said: Fix backup retention for the owner's NAS"


class Unavailable:
    """A job's client that raises what a refused key or a tunnel that is down raises."""

    def __init__(self, status, **flags):
        self.provider, self.on_machine, self.status, self.flags = "custom", False, status, flags

    def chat(self, messages, **_kw):
        raise ModelUnavailable(ECHOED, status=self.status, human=ECHOED, **self.flags)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db = fresh_db(tmp_path / "t.db")
    s = sessions_mod.create(db, title=TITLE)
    sessions_mod.append(db, s.id, "user", TITLE)
    sessions_mod.append(db, s.id, "assistant", "An answer.", trace_id=f"t-{s.id}", status="ok")
    settings_mod.set_value(db, "assistant.proactivity", "balanced")
    db.commit()
    yield db
    db.close()


def _job(name):
    return Job(box="console", name=name, task="x", handler=name, every="day", at="03:40", tz="UTC")


def _skips(conn, trace_id):
    rows = conn.execute("SELECT provider, model, status, purpose, input_summary FROM events WHERE trace_id = ? AND kind = 'model_skip'",
                        (trace_id,)).fetchall()
    return [(r["provider"], r["model"], r["status"], r["purpose"], json.loads(r["input_summary"])) for r in rows]


@pytest.mark.parametrize("handler, runner, purpose", [("topics", builtin_mod.run_topics_job, "topics"),
                                                       ("ideas", builtin_mod.run_ideas_job, "ideas")])
@pytest.mark.parametrize("status, reason", [(401, "key refused"), (None, "unreachable"), (503, "failing (503)")])
def test_a_job_whose_model_did_not_answer_records_who_and_why(conn, monkeypatch, handler, runner, purpose, status, reason):
    use_job_model(monkeypatch, Unavailable(status))

    outcome = runner(conn, _job(handler))

    assert outcome.status == "failed"
    assert "custom/m" in outcome.detail and reason in outcome.detail, outcome.detail
    [(provider, model, state, purposed, said)] = _skips(conn, outcome.trace_id)
    assert (provider, model, state, purposed) == ("custom", "m", SENT_STATUS, purpose)
    assert said["model"] == "custom/m" and said["reason"] == reason and said["status"] == status


def test_the_provider_text_is_in_neither_the_row_nor_the_output(conn, monkeypatch):
    use_job_model(monkeypatch, Unavailable(401))

    outcome = builtin_mod.run_topics_job(conn, _job("topics"))

    row = conn.execute("SELECT input_summary FROM events WHERE trace_id = ? AND kind = 'model_skip'", (outcome.trace_id,)).fetchone()
    assert "Fix backup" not in outcome.detail and "Fix backup" not in row["input_summary"]


def test_a_failure_that_is_not_the_model_being_unavailable_writes_no_skip_row(conn, monkeypatch):
    class Broken:
        provider = "custom"

        def chat(self, messages, **_kw):
            raise RuntimeError("boom")

    use_job_model(monkeypatch, Broken())

    outcome = builtin_mod.run_topics_job(conn, _job("topics"))

    assert outcome.status == "failed" and "RuntimeError" in outcome.detail
    assert _skips(conn, outcome.trace_id) == []


def test_a_call_that_failed_before_anything_was_sent_is_a_passed_over_row_and_hostds_own_401_is_not_a_refused_key(conn, monkeypatch):
    use_job_model(monkeypatch, Unavailable(None, before_send=True))
    outcome = builtin_mod.run_topics_job(conn, _job("topics"))
    [(_p, _m, state, _purpose, said)] = _skips(conn, outcome.trace_id)
    assert state == PASSED_OVER_STATUS and said["reason"] == "unreachable"

    use_job_model(monkeypatch, Unavailable(401, by_hostd=True, before_send=True))       # hostd's own 401 is decided before anything is sent (`sdk._not_sent`)
    outcome = builtin_mod.run_topics_job(conn, _job("topics"))
    [(_p, _m, state, _purpose, said)] = [r for r in _skips(conn, outcome.trace_id)]
    assert state == PASSED_OVER_STATUS and said["reason"] == "refused (401)", "the vault's refusal says nothing of the key, and nothing reached the provider"
