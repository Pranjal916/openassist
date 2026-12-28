"""The price rule behind every cost figure: dollars only where the pricebook priced them."""

from core.views.reads import occurrence_cost, ledger_dict

LOCAL, PRICED, UNPRICED = "ollama-local", "claude-haiku-4-5", "some-unlisted-model"


def _run(db, trace, job, provider, model, cost, ts=10, on_machine=None):
    db.execute("INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier) "
               "VALUES (?, 'q', 'x', 1, 'ok', 'work', 'cheap')", (trace,))
    db.execute("UPDATE runs SET job = ? WHERE trace_id = ?", (job, trace))
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, provider, model, "
               "tokens_in, tokens_out, cost, on_machine) VALUES (?, ?, ?, 'model_call', ?, ?, 100, 20, ?, ?)",
               (trace, trace + "s", ts, provider, model, cost, on_machine))
    db.commit()


def test_each_price_state_is_told_apart(db):
    _run(db, "t-local", "a", LOCAL, "qwen3:8b", 0.0, on_machine=1)
    _run(db, "t-priced", "b", "anthropic", PRICED, 0.02)
    _run(db, "t-unpriced", "c", "custom", UNPRICED, 0.5)
    got = occurrence_cost.by_trace(db, ["t-local", "t-priced", "t-unpriced", "t-none"])
    assert got["t-local"] == {"tokens": 120, "price": "local", "cost_usd": 0.0}
    assert got["t-priced"]["price"] == "priced" and got["t-priced"]["cost_usd"] == 0.02
    # WALL: no price in the book means tokens and no dollar figure, never $0.00 or a guess.
    assert got["t-unpriced"] == {"tokens": 120, "price": "unpriced", "cost_usd": None}
    assert "t-none" not in got
    rows = occurrence_cost.attach(db, [{"trace_id": "t-none"}])
    assert rows[0]["price"] == "none" and rows[0]["cost_usd"] is None


def test_local_is_what_the_call_recorded_never_the_provider_name(db):
    """`ollama-local` re-pointed at another host recorded 0: its tokens left, and the pricebook prices them."""
    _run(db, "t-left", "a", LOCAL, PRICED, 0.02, on_machine=0)
    _run(db, "t-unrecorded", "b", LOCAL, "qwen3:8b", 0.0, on_machine=None)
    _run(db, "t-stayed", "c", "custom", "qwen3:8b", 0.0, on_machine=1)
    got = occurrence_cost.by_trace(db, ["t-left", "t-unrecorded", "t-stayed"])
    assert got["t-left"] == {"tokens": 120, "price": "priced", "cost_usd": 0.02}
    assert got["t-unrecorded"] == {"tokens": 120, "price": "unpriced", "cost_usd": None}
    assert got["t-stayed"] == {"tokens": 120, "price": "local", "cost_usd": 0.0}


def test_the_ledger_serves_a_row_per_task(db):
    _run(db, "t1", "curate", LOCAL, "qwen3:8b", 0.0, on_machine=1)
    _run(db, "t2", "curate", LOCAL, "qwen3:8b", 0.0, on_machine=1)
    _run(db, "t3", "briefing", "anthropic", PRICED, 0.02)
    by_task = ledger_dict(db, 0, 100)["by_task"]
    assert [(t["name"], t["tokens"], t["price"]) for t in by_task] == [
        ("curate", 240, "local"), ("briefing", 120, "priced")]


def test_rows_that_spent_nothing_do_not_decide_the_label(db):
    _run(db, "t-local", "a", LOCAL, "qwen3:8b", 0.0, on_machine=1)
    for i, (kind, provider, model) in enumerate(
            [("model_skip", "anthropic", PRICED), ("model_call", None, None)]):
        # The real resume marker (replay.py) is a model_call row with no provider.
        db.execute("INSERT INTO events (trace_id, span_id, ts, kind, provider, model, status) "
                   "VALUES ('t-local', ?, 11, ?, ?, ?, 'resumed')", (f"x{i}", kind, provider, model))
    db.commit()
    assert occurrence_cost.by_trace(db, ["t-local"])["t-local"]["price"] == "local"
    assert occurrence_cost.by_job(db, 0, 100)[0]["price"] == "local"


def test_parented_control_plane_overhead_does_not_inflate_per_occurrence_spend(db):
    """A critic/judge call stamped overhead=1 on the occurrence's trace (metered.py) is the ledger's spend."""
    _run(db, "t1", "briefing", "anthropic", PRICED, 1.0)
    db.execute("INSERT INTO events (trace_id, span_id, ts, kind, cost, overhead) "
               "VALUES ('t1', 't1-critic', 11, 'model_call', 1.0, 1)")
    db.commit()
    got = occurrence_cost.by_trace(db, ["t1"])["t1"]
    assert got["cost_usd"] == 1.0 and got["tokens"] == 120
    assert occurrence_cost.by_job(db, 0, 100)[0]["cost_usd"] == 1.0
