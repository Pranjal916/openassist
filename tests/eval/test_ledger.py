"""The ledger — what ran, what it cost, and where the tokens went."""

from __future__ import annotations

import pytest

from core.views.eval import ledger as ledger_mod
from core.db.events import SqliteEventSink
from core.types import Event


def seed(db, *, overhead: int | None = None, purpose: str | None = None, **overrides):
    """One event row. `overhead` is stamped AFTER the insert, exactly as the writer does.

    `Event` deliberately carries no `overhead` field — `core/security/metered.py` sets the
    column with an UPDATE, because a field on the frozen dataclass would have to be
    understood by every producer of an event while a column is understood by the one writer
    that knows the answer. A seeder that took a shortcut here would be testing a shape
    nothing writes.
    """
    sink = SqliteEventSink(db)
    defaults = dict(
        trace_id="t1", span_id="s1", kind="model_call", provider="anthropic",
        model="claude-haiku-4-5", tier="cheap", tokens_in=531, tokens_out=81,
        cache_read=20_449, cache_write=7_195, cost=0.0173709, ns="work", ts=1000,
    )
    defaults.update(overrides)
    sink.emit(Event(**defaults))
    if overhead is not None:
        db.execute("UPDATE events SET overhead = ?, purpose = ? WHERE span_id = ?",
                   (overhead, purpose, defaults["span_id"]))
        db.commit()
    return sink


def test_the_window_costs_what_its_rows_cost(db):
    """The whole headline, and it is addition."""
    for i in range(10):
        seed(db, span_id=f"s{i}", ts=1000 + i)
    led = ledger_mod.compute(db, 0, 10**13)

    assert led.cost == pytest.approx(0.173709)
    assert led.model_calls == 10
    assert led.overhead_cost == 0.0


def test_a_local_call_is_on_the_ledger_at_nothing_rather_than_off_it(db):
    """The visible consequence of the rule, and the reason the row is not filtered out."""
    seed(db, provider="ollama", model="qwen3:8b", cost=0.0, span_id="local")
    seed(db, span_id="cloud", cost=0.50)
    led = ledger_mod.compute(db, 0, 10**13)

    assert led.cost == pytest.approx(0.50)
    assert led.model_calls == 2
    assert [one.model for one in led.by_model] == ["claude-haiku-4-5", "qwen3:8b"]
    assert led.by_model[1].cost == 0.0
    assert led.by_model[1].calls == 1


def test_the_breakdown_is_by_model_biggest_first(db):
    """What replaced the headline."""
    seed(db, span_id="a", model="claude-opus-5", cost=2.00, tokens_in=100, tokens_out=10)
    seed(db, span_id="b", model="claude-opus-5", cost=1.00, tokens_in=50, tokens_out=5)
    seed(db, span_id="c", model="claude-haiku-4-5", cost=0.10)
    led = ledger_mod.compute(db, 0, 10**13)

    assert [(one.model, one.calls, one.cost) for one in led.by_model] == [
        ("claude-opus-5", 2, pytest.approx(3.00)),
        ("claude-haiku-4-5", 1, pytest.approx(0.10)),
    ]
    assert led.by_model[0].tokens_in == 150
    assert led.by_model[0].tokens_out == 15


def test_the_control_planes_own_thinking_stays_out_of_the_owners_column(db):
    """Migration 051's split, which the one-column rule did not touch."""
    seed(db, span_id="theirs", cost=1.00)
    seed(db, span_id="ours", cost=0.25, overhead=1, purpose="judge")
    led = ledger_mod.compute(db, 0, 10**13)

    assert led.cost == pytest.approx(1.00)
    assert led.overhead_cost == pytest.approx(0.25)
    assert led.overhead_calls == 1
    assert led.overhead_share == pytest.approx(0.25)
    assert [one.model for one in led.by_model] == ["claude-haiku-4-5"], "the breakdown answers 'what did MY work cost'"


def test_overhead_share_divides_by_the_work_it_served(db):
    """The denominator is the owner's cost, never the total."""
    seed(db, span_id="theirs", cost=1.00)
    seed(db, span_id="ours", cost=1.00, overhead=1, purpose="judge")
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.overhead_share == pytest.approx(1.00), 'a 50% reading means the denominator became the total'


def test_the_narrative_names_overhead_dollars_when_the_owner_spent_nothing(db):
    """The share is undefined without a billable denominator; the dollars are still real."""
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('r1','x','work','cheap','provider:ollama-local',1000,'ok')")
    db.commit()
    seed(db, span_id="ours", cost=0.25, overhead=1, purpose="judge")
    led = ledger_mod.compute(db, 0, 10**13)

    assert led.cost == pytest.approx(0.0)
    assert led.overhead_cost == pytest.approx(0.25)
    assert led.overhead_share is None
    said = led.narrative()
    assert "$0.00" in said and "0.25" in said, "the window still reports the owner's $0.00 honestly"


def test_cache_efficiency_uses_total_input_not_just_uncached(db):
    """Kept verbatim from the retired design, because it was never about lanes."""
    seed(db)
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.total_input == 531 + 20_449 + 7_195
    assert led.cache_efficiency == pytest.approx(20_449 / (531 + 20_449 + 7_195))


def test_empty_ledger_does_not_crash(db):
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.cost == 0.0
    assert led.cache_efficiency is None
    assert led.by_model == []
    assert "Nothing has run" in led.narrative()


def test_window_excludes_events_outside_it(db):
    seed(db, ts=500)
    seed(db, span_id="s2", ts=5000)
    led = ledger_mod.compute(db, 1000, 4000)
    assert led.model_calls == 0


def test_runs_are_counted(db):
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('r1','x','work','cheap','anthropic',1000,'ok')")
    db.commit()
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.runs == 1


def _run(db, trace_id, *, adapter="provider:ollama-local", started=1000):
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES (?,'x','work','cheap',?,?,'ok')", (trace_id, adapter, started))
    db.commit()


def test_a_run_whose_calls_stayed_on_the_machine_counts_as_local(db):
    """The ledger's local lever reads what each call RECORDED (`events.on_machine`)."""
    _run(db, "r1")
    _run(db, "r2", adapter="provider:anthropic", started=2000)
    seed(db, trace_id="r1", span_id="s1", provider="ollama-local", model="qwen2.5:7b", cost=0.0, on_machine=1)
    seed(db, trace_id="r2", span_id="s2", on_machine=0)
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.local_runs == 1
    assert "50% of runs went to a model on this machine" in led.narrative()


def test_a_cloud_call_through_a_local_looking_name_is_not_a_local_run(db):
    """`ollama-local` re-pointed at another host: the run's adapter and the call's provider read local."""
    _run(db, "r1")
    seed(db, trace_id="r1", span_id="s1", provider="ollama-local", model="qwen2.5:7b", cost=0.0, on_machine=0)
    assert ledger_mod.compute(db, 0, 10**13).local_runs == 0


def test_a_call_nobody_recorded_is_not_a_local_run(db):
    """NULL is nobody recorded it, which is not Stayed, whatever the adapter is called; and a run with no call yet says nothing."""
    _run(db, "r1")
    _run(db, "r2", started=2000)
    seed(db, trace_id="r1", span_id="s1", provider="ollama-local", model="qwen2.5:7b", cost=0.0, on_machine=None)
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.runs == 2 and led.local_runs == 0


def test_a_billed_call_makes_a_run_not_free_even_when_every_call_stayed(db):
    """"Cost nothing at all": a run with a call that billed does not count, however it was routed."""
    _run(db, "r1")
    _run(db, "r2", started=2000)
    _run(db, "r3", started=3000)
    seed(db, trace_id="r1", span_id="s1", provider="ollama-local", cost=0.05, on_machine=1)
    seed(db, trace_id="r2", span_id="s2", provider="ollama-local", cost=0.0, on_machine=1)
    seed(db, trace_id="r3", span_id="s3a", cost=0.05, on_machine=0)
    seed(db, trace_id="r3", span_id="s3b", provider="ollama-local", cost=0.0, on_machine=1)
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.local_runs == 1, "only the unbilled run whose every call stayed counts"


def test_tool_calls_counted_separately_from_model_calls(db):
    seed(db)
    seed(db, span_id="s2", kind="tool_call", tool="Bash")
    led = ledger_mod.compute(db, 0, 10**13)
    assert (led.model_calls, led.tool_calls) == (1, 1)
    assert [one.model for one in led.by_model] == ["claude-haiku-4-5"], (
        "a tool call has no model and must not become a row in the model breakdown")


def test_the_narrative_states_the_spend_and_names_the_biggest_line(db):
    """The sentence, and what it stopped selling."""
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('r1','x','work','cheap','anthropic',1000,'ok')")
    db.commit()
    seed(db, span_id="a", model="claude-opus-5", cost=3.00)
    seed(db, span_id="b", model="claude-haiku-4-5", cost=1.00)
    said = ledger_mod.compute(db, 0, 10**13).narrative()

    assert "$4.00" in said and "1 run" in said and "1 runs" not in said
    assert "claude-opus-5" in said and "75%" in said
    assert "x." not in said, "the multiplier is back in the sentence"
    assert "this is what was spent, not what it bought" in said.lower(), (
        "a cost with nothing said about whether the money bought anything is arithmetic "
        "presented as evidence")


def test_the_narrative_pluralizes_runs(db):
    """The same sentence with more than one run: '1 run' becomes 'N runs'."""
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('r1','x','work','cheap','anthropic',1000,'ok')")
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('r2','x','work','cheap','anthropic',1000,'ok')")
    db.commit()
    said = ledger_mod.compute(db, 0, 10**13).narrative()
    assert "2 runs" in said


def test_the_narrative_names_a_cold_cache_and_a_zero_overhead_share(db):
    """The two truthiness guards used to swallow real zeros."""
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('r1','x','work','cheap','anthropic',1000,'ok')")
    db.commit()
    seed(db, cache_read=0, cache_write=0)
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.cache_efficiency == 0.0
    assert led.overhead_share == 0.0
    said = led.narrative()
    assert "0% of every input token was served from cache" in said
    assert "0% on top of that was the control plane thinking" in said


def test_month_start_is_midnight_on_the_first():
    from datetime import datetime, timezone

    at = datetime(2026, 8, 17, 13, 45, tzinfo=timezone.utc)
    start = ledger_mod.month_start_ms(int(at.timestamp() * 1000))
    assert datetime.fromtimestamp(start / 1000, tz=timezone.utc) == datetime(
        2026, 8, 1, tzinfo=timezone.utc)


def test_the_plan_fee_environment_variables_no_longer_reach_anything(db):
    """The retirement, asserted rather than assumed."""
    assert not hasattr(ledger_mod, "monthly_fee")
    assert not hasattr(ledger_mod, "plan")
    source = open(ledger_mod.__file__, encoding="utf-8").read()
    body = source.split('"""', 2)[-1]
    assert not _reads_environment(body), 'the ledger reads the environment again'
    assert "import os" not in body


def _reads_environment(body: str) -> bool:
    """This test's predicate, apart so it can be shown to catch the bypasses."""
    import re

    return bool(re.search(r"\bos\.environ\b|\bgetenv\b|\benviron\b", body))


def test_the_environment_guard_catches_a_bare_environ_import():
    assert _reads_environment("from os import environ\nx = environ['A']")
    assert _reads_environment("from os import getenv as g")
    assert not _reads_environment("totals = events_table_sum()")


def test_dead_ledger_exports_stay_removed():
    """DAYS_PER_MONTH, render() and trend() had no production caller."""
    for name in ("DAYS_PER_MONTH", "TREND_DAYS", "render", "trend", "_wrap", "_now_ms"):
        assert not hasattr(ledger_mod, name), f"{name} is back on the ledger module"
    import re

    from pathlib import Path

    root = Path(ledger_mod.__file__).resolve().parents[3]
    hits = []
    for path in list((root / "core").rglob("*.py")) + list((root / "tests").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if re.search(r"ledger_mod\.(render|trend|DAYS_PER_MONTH|TREND_DAYS)\b", line):
                hits.append(f"{path.relative_to(root)}:{lineno}: {line.strip()}")
    assert not hits, "caller-less ledger exports are read off the module again:\n" + "\n".join(hits)


def test_the_narrative_names_spend_when_the_run_started_before_the_window(db):
    """Runs are windowed by `started_ts`, events by `ts`: a run begun last month can still bill this month."""
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('t1','x','work','cheap','provider:anthropic',100,'ok')")
    db.commit()
    seed(db, ts=2000)
    led = ledger_mod.compute(db, 1000, 4000)
    assert led.runs == 0 and led.cost > 0
    said = led.narrative()
    assert "Nothing has run" not in said
    assert "$0.02" in said


def test_the_narrative_names_overhead_dollars_when_the_run_started_before_the_window(db):
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('t1','x','work','cheap','provider:ollama-local',100,'ok')")
    db.commit()
    seed(db, span_id="ours", cost=0.25, overhead=1, purpose="judge", ts=2000)
    led = ledger_mod.compute(db, 1000, 4000)
    assert led.runs == 0 and led.overhead_cost == pytest.approx(0.25)
    said = led.narrative()
    assert "Nothing has run" not in said and "0.25" in said


def test_the_overhead_day_row_is_not_an_owner_run(db):
    from core.security import metered
    _run(db, "real")
    seed(db, trace_id="real", span_id="s1", provider="ollama-local", cost=0.0, on_machine=1)
    metered._ensure_overhead_run(db, metered.overhead_trace(now_ms=1000))
    db.commit()
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.runs == 1 and led.local_runs == 1


def test_parented_overhead_does_not_un_count_a_free_local_run(db):
    _run(db, "r1")
    seed(db, trace_id="r1", span_id="work", provider="ollama-local", cost=0.0, on_machine=1)
    seed(db, trace_id="r1", span_id="judge", provider="ollama-local", cost=0.25, overhead=1, purpose="judge", on_machine=1)
    led = ledger_mod.compute(db, 0, 10**13)
    assert led.local_runs == 1


def test_a_closing_row_with_no_model_or_no_tokens_is_not_a_model_called_unknown_or_auto(db):
    """A run's closing row is bookkeeping: with no model it used to read `unknown`, and filed under the chain's alias it read `auto`. Neither is a model."""
    seed(db, span_id="answered", model="gemini-2.5-flash", cost=0.0, provider="freellmapi", tokens_in=100, tokens_out=20, cache_read=0, cache_write=0)
    seed(db, span_id="closing-alias", model="auto", provider="freellmapi", tokens_in=0, tokens_out=0, cache_read=0, cache_write=0, cost=0.0, ts=1001)
    seed(db, span_id="never-asked", model="", provider="", tokens_in=0, tokens_out=0, cache_read=0, cache_write=0, cost=0.0, ts=1002)
    led = ledger_mod.compute(db, 0, 10**13)
    assert [m.model for m in led.by_model] == ["gemini-2.5-flash"]
    assert led.unanswered_calls == 1 and led.model_calls == 3
