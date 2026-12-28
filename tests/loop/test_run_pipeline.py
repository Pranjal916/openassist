"""The extracted run pipeline (`core.agent.loop.run`), and the two callers that must not diverge."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.security.approvals import pending_approvals
from core.agent.loop.run import Cancelled, RunRequest, execute_task
from core.types import now_ms


#: The brain the refusal cases run in; the pin is `allow_cloud=False` and the name carries
#: nothing.
SEALED_NS = "health"


@pytest.fixture
def offline(monkeypatch):
    """A chat model is set."""
    from tests.doubles import use_scripted_model

    use_scripted_model(monkeypatch, lambda: None)


@pytest.fixture
def nothing_installed(monkeypatch):
    """No chat model is set, so every turn has nowhere to go and is refused."""
    from core.config import routing as dial_mod

    real = dial_mod.Dial.model_chain
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (
        () if role in ("chat", "jobs") else real(self, role)))


@pytest.fixture
def sealed_brain(tmp_path, monkeypatch):
    """A brain whose policy overlay lives in `tmp_path`."""
    from core.security import rails as policy_mod

    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "policy-overlay.json"))
    policy_mod.forget()
    yield SEALED_NS
    policy_mod.forget()


def run(db, request, **kwargs):
    return asyncio.run(execute_task(db, request, **kwargs))


def test_a_refused_run_is_still_a_row(db, nothing_installed, sealed_brain):
    """A refusal is a fact about the system, not an absence of one."""
    outcome = run(db, RunRequest(text="check my reading list notes", ns=sealed_brain,
                                allow_cloud=False))
    assert outcome.status == "refused"
    row = db.execute("SELECT status, ns FROM runs WHERE trace_id = ?",
                     (outcome.trace_id,)).fetchone()
    assert row["status"] == "refused"
    assert row["ns"] == sealed_brain


def test_cancelling_at_the_prompt_still_leaves_a_row(db, offline):
    """The ordering bug this test exists to prevent: if the confirm hook ran BEFORE `start_run`."""
    def refuse(spec, route, started_ts, memory_used):
        raise Cancelled("cancelled")

    outcome = run(db, RunRequest(text="something expensive"), on_plan=refuse)
    assert outcome.status == "cancelled"
    row = db.execute("SELECT status FROM runs WHERE trace_id = ?",
                     (outcome.trace_id,)).fetchone()
    assert row["status"] == "cancelled"


def test_a_dry_run_executes_nothing_but_records_the_route(db, offline):
    outcome = run(db, RunRequest(text="what is 2+2", dry_run=True))
    assert outcome.status == "dry_run"
    row = db.execute("SELECT status, route FROM runs WHERE trace_id = ?",
                     (outcome.trace_id,)).fetchone()
    assert row["status"] == "dry_run"
    assert json.loads(row["route"])["rules_fired"]
    assert db.execute("SELECT COUNT(*) FROM events WHERE trace_id = ?",
                      (outcome.trace_id,)).fetchone()[0] == 0


def test_a_run_stores_its_turn_intent_and_run_v_prints_it(db, offline, capsys):
    """The record the context stage decided the search on is the one on the row (`runs.intent`)."""
    from core.cli.runs import _print_intent

    outcome = run(db, RunRequest(text="find the invoice from the plumber", dry_run=True))
    row = db.execute("SELECT intent FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()
    assert json.loads(row["intent"]) == {
        "kind": "own_world", "wants": "notes", "tool_queries": ["find the invoice from the plumber"]}
    capsys.readouterr()
    _print_intent(db, outcome.trace_id)
    assert capsys.readouterr().err == (
        "  intent: kind=own_world wants=notes tool_queries='find the invoice from the plumber'\n")


def test_the_job_that_caused_a_run_is_recorded(db, offline):
    """So the ledger can tell "you asked for this" from "it happened while you were asleep"."""
    outcome = run(db, RunRequest(text="nightly thing", dry_run=True, job="briefing"))
    row = db.execute("SELECT job FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()
    assert row["job"] == "briefing"


def test_an_interactive_run_records_no_job(db, offline):
    outcome = run(db, RunRequest(text="a thing I typed", dry_run=True))
    row = db.execute("SELECT job FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()
    assert row["job"] is None


def test_the_plan_hook_never_sees_a_refused_route(db, nothing_installed, sealed_brain):
    """There is nothing to confirm about a run that is not going to happen."""
    seen = []
    run(db, RunRequest(text="check my reading list notes", ns=sealed_brain,
                       allow_cloud=False),
        on_plan=lambda spec, route, started_ts, memory_used: seen.append(route))
    assert seen == []


def test_a_refusal_exits_two_as_the_cli_promised(db, nothing_installed, sealed_brain):
    assert run(db, RunRequest(text="x", ns=sealed_brain,
                              allow_cloud=False)).exit_code == 2


def test_a_dry_run_exits_zero_as_the_cli_promised(db, offline):
    assert run(db, RunRequest(text="x", dry_run=True)).exit_code == 0


# They pinned the seat's own resume — handing a stored `session_id` back to the `claude` CLI, and the recovery
# for the day that id stopped resolving — which was the one kind of resume this product could not do for
# itself, because the conversation lived in that CLI's store and not in ours.


def test_an_unresumable_run_says_so_rather_than_starting_over(db):
    from core.agent.loop import resume as resume_mod

    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, status, started_ts) "
        "VALUES ('t-none', 'x', 'work', 'cheap', 'ollama', 'error', ?)", (now_ms(),)
    )
    db.commit()
    outcome = asyncio.run(resume_mod.resume_run(db, "t-none"))
    assert outcome.status == "error"
    assert "cannot resume" in outcome.output


def test_a_still_running_row_is_told_the_truth_not_a_false_race(db):
    """`claim_resume`'s own `plan.status in UNSETTLED` guard refuses before it ever attempts the compare-and-swap
    when the run was already `queued`/`running` — nobody else won a race for it here, because there was no
    race for the row to lose: it never moved."""
    from core.agent.loop import replay as replay_mod
    from core.agent.loop import resume as resume_mod

    trace = "t-still-running"
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, status, started_ts) "
        "VALUES (?, 'x', 'work', 'cheap', 'ollama', 'running', ?)", (trace, now_ms()))
    replay_mod.checkpoint(db, trace, "messages", [{"role": "user", "content": "q"}])
    db.commit()

    outcome = asyncio.run(resume_mod.resume_run(db, trace))
    assert outcome.status == "error"
    assert "still marked running" in outcome.output
    assert "startup sweep" in outcome.output
    assert "openassist runs reap" not in outcome.output
    assert "another resume claimed" not in outcome.output
    # NOT A LOST RACE: nobody else claimed this run, so nothing here should read like a
    # winner exists whose own caller will record the ending.
    assert outcome.superseded_underneath is False
    assert outcome.stopped_underneath is False


def test_a_database_error_seeding_the_resume_raises_rather_than_zeroing_the_caps(db):
    """A database error is not evidence a trace has no prior legs."""
    import sqlite3

    from core.agent.loop import replay as replay_mod
    from core.agent.loop import resume as resume_mod

    trace = "t-prior-usage-db-error"
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, status, started_ts) "
        "VALUES (?, 'x', 'work', 'cheap', 'ollama', 'needs_approval', ?)", (trace, now_ms()))
    replay_mod.checkpoint(db, trace, "messages", [{"role": "user", "content": "q"}])
    db.commit()

    # `prior_usage` reads `events`; dropping it is a database error `plan_resume` never sees
    # (it reads `runs`/`checkpoints`/`approvals`), isolating the failure to the seed itself.
    db.execute("DROP TABLE events")
    db.commit()

    with pytest.raises(sqlite3.Error):
        asyncio.run(resume_mod.resume_run(db, trace))

    row = db.execute("SELECT status, COALESCE(resumed_count, 0) AS rc FROM runs "
                     "WHERE trace_id = ?", (trace,)).fetchone()
    assert row["status"] == "needs_approval", 'a failed seed must leave the run exactly as resumable as it was'
    assert row["rc"] == 0, "claim_resume must not have run before the seed it depends on"


def test_the_gateway_digest_lands_on_the_approval(db, tmp_path, monkeypatch):
    """End to end for the defect that turned up during that move: the gateway writes what the action was."""
    from core.security.audit import ingest

    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path))
    (tmp_path / "gateway-20260806.jsonl").write_text(json.dumps({
        "ts_ms": now_ms(), "trace_id": "t-9", "span_id": "span-9", "ns": "health",
        "tool": "Bash", "decision": "need_approval", "rule": "irreversible-needs-approval",
        "reason": "tool is irreversible", "input_digest": "rm -rf ~/old-notes",
    }) + "\n")

    ingest(db)
    pending = pending_approvals(db)
    assert len(pending) == 1
    assert pending[0]["input_digest"] == "rm -rf ~/old-notes"


def test_an_audit_line_without_a_digest_still_queues(db, tmp_path, monkeypatch):
    """Older audit files predate the field; an approval with no digest is worse than one with."""
    from core.security.audit import ingest

    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path))
    (tmp_path / "gateway-20260806.jsonl").write_text(json.dumps({
        "ts_ms": now_ms(), "trace_id": "t-8", "span_id": "span-8", "ns": "work",
        "tool": "Write", "decision": "need_approval", "rule": "x", "reason": "y",
    }) + "\n")

    ingest(db)
    assert pending_approvals(db)[0]["input_digest"] is None


def test_a_run_on_a_database_from_before_the_intent_column_still_runs(db, offline):
    """The room never migrates."""
    db.execute("ALTER TABLE runs DROP COLUMN intent")
    db.commit()
    outcome = run(db, RunRequest(text="find the invoice from the plumber", dry_run=True))
    assert outcome.status == "dry_run"
    row = db.execute("SELECT status FROM runs WHERE trace_id = ?", (outcome.trace_id,)).fetchone()
    assert row["status"] == "dry_run"


def test_a_failing_intent_write_that_is_not_an_old_schema_still_raises(db, offline):
    """The guard above is for the missing column alone: a locked, full or otherwise failing database is told."""
    import sqlite3

    db.execute("CREATE TRIGGER intent_breaks BEFORE UPDATE OF intent ON runs BEGIN INSERT INTO nowhere VALUES (1); END")
    db.commit()
    with pytest.raises(sqlite3.OperationalError, match="nowhere"):
        run(db, RunRequest(text="find the invoice from the plumber", dry_run=True))
