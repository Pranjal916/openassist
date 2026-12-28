"""The metering seam: every model call writes a row, and our own thinking is not the owner's work."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from core.views.eval import ledger
from core.security import metered
from core.inference.model import ChatResult, effort_for


class ScriptedClient:
    """A model client that answers once, and remembers what it was asked."""

    provider = "ollama"

    def __init__(self, text: str = "ok", raises: Exception | None = None):
        self.text, self.raises = text, raises
        self.calls: list[list[dict]] = []

    def chat(self, messages, *, model="qwen3:8b", **kwargs) -> ChatResult:
        self.calls.append(messages)
        if self.raises is not None:
            raise self.raises
        return ChatResult(text=self.text, model=model, provider=self.provider,
                          tokens_in=1200, tokens_out=300, latency_ms=42, status="ok")


def rows(db) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM events ORDER BY id").fetchall()


# --------------------------------------------------------------------- the row exists at all

class SpanWitness(ScriptedClient):
    """Remembers the span the SDK path would send hostd, as it stands inside `chat`."""

    def __init__(self):
        super().__init__()
        self.sent_as: list[str] = []

    def chat(self, messages, **kwargs) -> ChatResult:
        self.sent_as.append(metered.span())
        return super().chat(messages, **kwargs)


def test_a_metered_call_is_sent_to_hostd_under_the_span_its_row_carries(db):
    """The reader, the compactor, the critic and the compiler go through here: their rows can be proven like a turn's only if the row names the span the call was sent under."""
    client = SpanWitness()
    for purpose in ("judge", "compaction"):
        metered.metered_chat(client, [{"role": "user", "content": "hi"}], purpose=purpose, conn=db, trace_id="t-1")

    assert len(client.sent_as) == 2 and all(len(s) == 32 for s in client.sent_as) and len(set(client.sent_as)) == 2
    assert [r["span_id"] for r in rows(db)] == client.sent_as
    assert metered.span() == ""


def test_a_metered_call_writes_the_event_row_the_direct_call_did_not(db):
    client = ScriptedClient()
    metered.metered_chat(client, [{"role": "user", "content": "hi"}],
                         purpose="judge", conn=db, trace_id="t-1")
    (row,) = rows(db)
    assert row["kind"] == "model_call"
    assert row["trace_id"] == "t-1"
    assert (row["tokens_in"], row["tokens_out"]) == (1200, 300)
    # A local call costs 0.00, asserted rather than assumed.
    assert row["cost"] == 0.0, "a model on this machine charged for its own electricity"


def test_the_purpose_lands_on_the_row_so_overhead_has_a_breakdown(db):
    metered.metered_chat(ScriptedClient(), [], purpose="critic", conn=db, trace_id="t-2")
    assert rows(db)[0]["purpose"] == "critic"


def test_an_unknown_purpose_is_refused_before_the_model_is_called():
    client = ScriptedClient()
    with pytest.raises(ValueError, match="unknown metering purpose"):
        metered.metered_chat(client, [], purpose="vibes")
    assert client.calls == [], "the check must be before the spend, not after it"


def test_the_refusal_names_the_module_the_table_actually_lives_in():
    with pytest.raises(ValueError, match=r"add it to core\.security\.metered\.PURPOSES$"):
        metered.metered_chat(ScriptedClient(), [], purpose="vibes")
    assert metered.__name__ == "core.security.metered"


def test_kwargs_reach_the_client_untouched(db):
    class Recorder(ScriptedClient):
        def chat(self, messages, **kwargs):
            self.kwargs = kwargs
            return super().chat(messages, **{k: v for k, v in kwargs.items() if k == "model"})

    client = Recorder()
    metered.metered_chat(client, [], purpose="judge", conn=db, trace_id="t",
                         model="qwen3:8b", temperature=0.0, think=False)
    assert client.kwargs == {"model": "qwen3:8b", "temperature": 0.0, "think": False}, \
        "metering kwargs must not leak into the client call, and its own must not be eaten"


# ------------------------------------------------------------------- ours versus theirs

def test_our_own_thinking_is_flagged_and_his_work_is_not(db):
    metered.metered_chat(ScriptedClient(), [], purpose="judge", conn=db, trace_id="t")
    metered.metered_chat(ScriptedClient(), [], purpose="curate", conn=db, trace_id="t")
    judged, distilled = rows(db)
    assert judged["overhead"] == 1, "arm A never runs a judge over its own answers"
    assert not distilled["overhead"], "arm A writes its own notes by hand — that is value"


def test_the_owners_column_does_not_rise_because_we_started_metering_ourselves(db):
    """The regression this column exists to prevent, driven rather than asserted."""
    metered.metered_chat(ScriptedClient(), [], purpose="curate", conn=db, trace_id="t")
    before = ledger.compute(db, 0, 10**13)

    for _ in range(20):
        metered.metered_chat(ScriptedClient(), [], purpose="judge", conn=db, trace_id="t")
    after = ledger.compute(db, 0, 10**13)

    assert after.cost == pytest.approx(before.cost), \
        "twenty judge calls were charged to the owner's own column"
    assert after.overhead_calls == 20, "and they are not hidden either — they are counted"


def test_overhead_that_actually_cost_money_is_reported_rather_than_absorbed(db):
    db.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tier, "
        "tokens_in, tokens_out, cost, ns, status, overhead, purpose) "
        "VALUES ('t','s',1,'model_call','anthropic','claude-sonnet-5','mid',10,10,"
        "0.25,'work','ok',1,'judge')")
    db.commit()
    led = ledger.compute(db, 0, 10**13)
    assert led.cost == 0.0, "the judge's own thinking was charged to the owner's work"
    assert led.overhead_cost == pytest.approx(0.25)
    assert led.overhead_calls == 1


def test_the_historical_ledger_is_unchanged_by_this_migration(db):
    """Every row written before 051 has `overhead` null, and null must mean the owner's work."""
    db.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tier, "
        "tokens_in, tokens_out, cost, ns, status) "
        "VALUES ('old','s1',1,'model_call','ollama','qwen3:8b','cheap',100,100,0.0,"
        "'work','ok')")
    db.commit()
    led = ledger.compute(db, 0, 10**13)
    # 0.00: an Ollama call charges nothing. `overhead` NULL still puts the row in the owner's column.
    assert led.cost == pytest.approx(0.0)
    assert led.overhead_calls == 0
    assert led.model_calls == 1, "the row fell out of the window entirely"


# ------------------------------------------------------------------- where unparented work goes

def test_work_with_no_run_hangs_off_the_days_overhead_run_rather_than_orphaning(db, monkeypatch):
    monkeypatch.setattr("core.obs.log.current_trace", lambda: "")
    metered.record(ScriptedClient().chat([]), purpose="judge", conn=db)

    trace = metered.overhead_trace()
    (event,) = rows(db)
    assert event["trace_id"] == trace
    run = db.execute("SELECT * FROM runs WHERE trace_id = ?", (trace,)).fetchone()
    assert run is not None, "an event whose trace has no run row is an orphan on every surface"
    assert run["source"] == "overhead"


def test_the_days_overhead_run_is_created_once_not_once_per_call(db, monkeypatch):
    monkeypatch.setattr("core.obs.log.current_trace", lambda: "")
    for _ in range(5):
        metered.record(ScriptedClient().chat([]), purpose="judge", conn=db)
    n = db.execute("SELECT COUNT(*) AS n FROM runs WHERE source = 'overhead'").fetchone()["n"]
    assert n == 1


def test_an_ambient_run_wins_over_the_overhead_bucket(db, monkeypatch):
    """The ContextVar this project already binds around a run answers "which run is this for"."""
    monkeypatch.setattr("core.obs.log.current_trace", lambda: "real-run")
    metered.record(ScriptedClient().chat([]), purpose="judge", conn=db)
    assert rows(db)[0]["trace_id"] == "real-run"
    assert db.execute("SELECT COUNT(*) AS n FROM runs WHERE source='overhead'"
                      ).fetchone()["n"] == 0


def test_the_overhead_trace_is_one_per_utc_day():
    assert metered.overhead_trace(1_755_000_000_000) == metered.overhead_trace(1_755_000_001_000)
    assert metered.overhead_trace(1_755_000_000_000) != metered.overhead_trace(1_755_200_000_000)


# ------------------------------------------------------------------- failure never costs the answer

def test_a_broken_ledger_loses_the_row_and_never_the_work(db, monkeypatch):
    before = metered.unmetered()
    monkeypatch.setattr("core.db.events.SqliteEventSink.emit",
                        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    result = metered.metered_chat(ScriptedClient(text="the answer"), [], purpose="judge",
                                  conn=db, trace_id="t")
    assert result.text == "the answer", "a ledger write must never eat the model's answer"
    assert rows(db) == []
    assert metered.unmetered() == before + 1, "and it is counted rather than silent"


def test_the_dropped_row_names_the_exception_that_dropped_it(db, monkeypatch):
    """A count alone says a row was lost and nothing about why."""
    monkeypatch.setattr("core.db.events.SqliteEventSink.emit",
                        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    metered.metered_chat(ScriptedClient(), [], purpose="judge", conn=db, trace_id="t")
    assert metered.unmetered_cause() == "OperationalError"


def test_a_different_failure_class_overwrites_the_cause_rather_than_stacking(db, monkeypatch):
    """The cause is the last drop's class, not a history — a counter, not a log."""
    monkeypatch.setattr("core.db.events.SqliteEventSink.emit",
                        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    metered.metered_chat(ScriptedClient(), [], purpose="judge", conn=db, trace_id="t")
    assert metered.unmetered_cause() == "OperationalError"

    monkeypatch.setattr("core.db.events.SqliteEventSink.emit",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad row")))
    metered.metered_chat(ScriptedClient(), [], purpose="judge", conn=db, trace_id="t")
    assert metered.unmetered_cause() == "ValueError"


def test_a_process_that_has_never_dropped_a_row_names_no_cause(monkeypatch):
    """The other half of the promise `core/views/eval/recount.py`'s structural check relies on: a cause is named if and only if something was actually dropped."""
    monkeypatch.setattr(metered, "_DROPPED", 0)
    monkeypatch.setattr(metered, "_DROPPED_CAUSE", None)
    assert metered.unmetered() == 0
    assert metered.unmetered_cause() is None


def test_a_model_failure_still_propagates_exactly_as_it_did_before(db):
    """Thirteen call sites each have their own opinion about an unreachable model — a fallback, an empty list, a note on the report."""
    with pytest.raises(RuntimeError, match="ollama is down"):
        metered.metered_chat(ScriptedClient(raises=RuntimeError("ollama is down")), [],
                             purpose="judge", conn=db, trace_id="t")
    assert rows(db) == [], "a call that never happened owes no row"


# ------------------------------------------- the waiting turn gets to see the overhead


def test_a_parented_call_reaches_the_runs_live_stream(db, monkeypatch):
    """The ledger row was always written; nothing handed the event to the run's stream, so a call made on behalf of a turn never appeared in that turn's trace — a long compaction showed `quiet` and could not say why."""
    from core.agent.loop import runbus

    runbus._reset_for_tests()
    monkeypatch.setattr("core.obs.log.current_trace", lambda: "watched-run")
    metered.record(ScriptedClient().chat([]), purpose="compaction", conn=db)

    frames = runbus.backlog_of("watched-run")
    assert frames, "the parented call never reached the run's topic"
    (name, payload), = frames
    assert name == "span"
    assert payload["trace_id"] == "watched-run"
    assert payload["tokens_in"] == 1200


def test_unparented_overhead_stays_off_the_live_bus(db, monkeypatch):
    """The day's overhead bucket has no watcher; publishing to it would build topics nothing follows and nothing ever finishes, which the ring gc only clears on a terminal frame."""
    from core.agent.loop import runbus

    runbus._reset_for_tests()
    monkeypatch.setattr("core.obs.log.current_trace", lambda: "")
    metered.record(ScriptedClient().chat([]), purpose="judge", conn=db)
    assert runbus.backlog_of(metered.overhead_trace()) == []


# ------------------------------------------------------------------ the thinking budget ----
# Every purpose states `think`; `None` marks the two whose answers change until the nightly eval prices them.


def test_every_purpose_states_whether_it_wants_the_model_to_reason():
    """A purpose missing from `THINKING` is the absence this table exists to end."""
    missing = set(metered.PURPOSES) - set(metered.THINKING)
    assert not missing, f"no thinking budget stated for {sorted(missing)}"
    orphaned = set(metered.THINKING) - set(metered.PURPOSES)
    assert not orphaned, f"{sorted(orphaned)} has a thinking budget and is not a purpose"


def test_a_call_that_says_nothing_is_labelled_with_its_purpose_and_left_to_the_client():
    """The seam no longer decides `think`: the client reads the purpose below the owner's setting for the role (`effort_for`)."""
    seen = {}

    class Client:
        def chat(self, messages, **kwargs):
            seen.update(kwargs, label=metered.label())
            return ChatResult(text="ok", model="m", provider="ollama",
                              tokens_in=1, tokens_out=1, latency_ms=1, status="ok")

    metered.metered_chat(Client(), [{"role": "user", "content": "x"}], purpose="vision")
    assert "think" not in seen and seen["label"] == "vision"


def test_an_explicit_choice_at_the_call_site_still_wins():
    seen = {}

    class Client:
        def chat(self, messages, **kwargs):
            seen.update(kwargs)
            return ChatResult(text="ok", model="m", provider="ollama",
                              tokens_in=1, tokens_out=1, latency_ms=1, status="ok")

    metered.metered_chat(Client(), [{"role": "user", "content": "x"}],
                         purpose="vocab-audit", think=False)
    assert seen["think"] is False, "the class overrode the call site"
    assert metered.THINKING["vocab-audit"] is True, "the fixture stopped testing the conflict"


def test_the_order_is_the_call_then_the_owner_then_the_job_then_the_role(tmp_path, monkeypatch):
    """The call's own choice, the owner's `models.effort.<role>`, the job's `THINKING`, the role's auto."""
    def owner(efforts: dict) -> None:
        path = tmp_path / f"routing-{len(list(tmp_path.iterdir()))}.json"
        path.write_text(json.dumps({"models": {"effort": efforts}}), encoding="utf-8")
        monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(path))

    owner({})
    assert effort_for("chat", None) == "low" and effort_for("background", None) == "low", "O1 and O2"
    assert effort_for("chat", None, "reader") == "none", "a purpose names its role"
    assert effort_for("background", None, "curate") == "none", "the job's THINKING"
    assert effort_for("chat", None, "hygiene") is None and effort_for("summariser", None, "compaction") is None, "the model's own"
    owner({"chat": "high", "background": "medium", "reader": "low", "summariser": "bogus"})
    assert effort_for("chat", None) == "high"
    assert effort_for("background", None, "curate") == "medium", "the owner beats the job"
    assert effort_for("chat", None, "reader") == "low"
    assert effort_for("chat", False) == "none" and effort_for("chat", True) is None, "the call beats the owner"
    assert effort_for("summariser", None, "compaction") is None, "a word that is not one reads as auto"


def test_every_frontend_path_the_module_cites_exists():
    """A comment naming the screen that reads a field is a claim the tree can check."""
    root = Path(__file__).resolve().parents[2]
    cited = re.findall(r"frontend/[\w./-]*\w", Path(metered.__file__).read_text())
    assert [p for p in cited if not (root / p).exists()] == []
