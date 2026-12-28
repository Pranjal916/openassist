"""Cost arithmetic, reconciled against a `result` record (`tests/fixtures/haiku_run_with_reported_cost.jsonl`, whose
result record's `modelUsage` carries the cost the provider reported)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.cost import metering
from core.cost.metering import event_for
from core.inference.model import ChatResult

#: The `result` record of a Haiku run: token counts and the cost the provider reports for them.
RECORDED_RUN = Path(__file__).resolve().parents[1] / "fixtures" / "haiku_run_with_reported_cost.jsonl"


@pytest.fixture
def result_record() -> dict:
    records = [json.loads(line) for line in RECORDED_RUN.read_text(encoding="utf-8").splitlines() if line.strip().startswith("{")]
    return next(r for r in records if r.get("type") == "result")


def test_pricebook_reconciles_with_cli_reported_cost(result_record):
    """Recompute the CLI's own cost number from the price book, to the cent-fraction."""
    model, usage = next(iter(result_record["modelUsage"].items()))
    creation = result_record["usage"]["cache_creation"]

    computed = metering.estimate_cost(
        model,
        tokens_in=usage["inputTokens"],
        tokens_out=usage["outputTokens"],
        cache_read=usage["cacheReadInputTokens"],
        cache_write_5m=creation["ephemeral_5m_input_tokens"],
        cache_write_1h=creation["ephemeral_1h_input_tokens"],
    )

    reported = usage["costUSD"]
    assert computed == pytest.approx(reported, rel=0.02), 'price book drifted from Anthropic list rates'


def test_dated_model_ids_resolve_to_their_alias():
    """The CLI reports `claude-haiku-4-5-20251001`; the book keys on the alias."""
    dated = metering.estimate_cost("claude-haiku-4-5-20251001", 1_000_000, 0)
    alias = metering.estimate_cost("claude-haiku-4-5", 1_000_000, 0)
    assert dated == alias == pytest.approx(1.00)


def test_unknown_model_returns_none_rather_than_guessing():
    assert metering.estimate_cost("some-other-vendor-model", 1000, 1000) is None


def test_cache_read_is_an_order_of_magnitude_cheaper_than_fresh_input():
    """The whole cost thesis: cache-read dominant input is ~10x cheaper."""
    fresh = metering.estimate_cost("claude-haiku-4-5", 1_000_000, 0)
    cached = metering.estimate_cost("claude-haiku-4-5", 0, 0, cache_read=1_000_000)
    assert cached == pytest.approx(fresh / 10)


def test_cache_write_1h_costs_more_than_5m():
    m = "claude-opus-5"
    assert metering.estimate_cost(m, 0, 0, cache_write_1h=1_000_000) > metering.estimate_cost(
        m, 0, 0, cache_write_5m=1_000_000
    )


def test_the_flat_plan_constant_is_gone_rather_than_returning_zero():
    """`flat_plan_actual_cost()` returned 0.0 — the marginal cost of one more call on a flat plan."""
    assert not hasattr(metering, "flat_plan_actual_cost")


def test_tier_baseline_prices_work_at_the_tier_it_required():
    """The yardstick, kept for the ADMISSION GATE and no longer written to any event."""
    cheap = metering.baseline_for_tier("cheap", 1_000_000, 0)
    hard = metering.baseline_for_tier("hard", 1_000_000, 0)
    assert cheap == pytest.approx(1.00)
    assert hard == pytest.approx(5.00)
    assert hard > cheap


def test_every_tier_default_exists_in_the_models_table():
    book = metering.pricebook()
    for tier, model in book["tier_defaults"].items():
        if tier.startswith("_"):
            continue
        assert model in book["models"], f"tier {tier} points at unknown model {model}"


# --- The vendor's own number can be stale ------------------------------------


def test_the_reconciliation_fixture_covers_only_one_model_and_says_so(result_record):
    """The load-bearing reconciliation runs against whichever models the fixture holds."""
    covered = set(result_record["modelUsage"])
    priced = set(metering.pricebook()["models"])
    assert covered == {"claude-haiku-4-5-20251001"}, 'the cost fixture now covers more than haiku — good'
    assert not covered & {m for m in priced if m.startswith("claude-sonnet")}, 'a Sonnet capture exists'


# These three moved here from `tests/inference/test_model.py` when `event_for` moved out of the model client.


def test_local_work_costs_nothing_and_still_says_what_ran():
    """It asserted `baseline_cost > 0.0` on the argument that routing to a free local model must raise the
    multiplier rather than make the work invisible — a cloud reference model's price for a call that never
    left the machine."""
    result = ChatResult(text="ok", model="qwen2.5:7b-instruct", provider="ollama-local",
                        tokens_in=1_000, tokens_out=500)
    event = event_for(result, trace_id="t", ns="health")
    assert event.cost == 0.0
    assert event.provider == "ollama-local"
    assert event.ns == "health"
    assert event.tier == "cheap"
    assert (event.tokens_in, event.tokens_out) == (1_000, 500)


def test_a_bigger_local_model_still_declares_the_tier_it_stands_in_for():
    """The tier survives the pricing change and is not decoration: the router reads it."""
    small = event_for(
        ChatResult("", "qwen2.5:7b-instruct", "ollama-local", 1_000, 500), trace_id="t"
    )
    large = event_for(ChatResult("", "deepseek-r1:32b", "ollama-local", 1_000, 500), trace_id="t")
    assert (small.tier, large.tier) == ("cheap", "hard")
    assert small.cost == 0.0 and large.cost == 0.0


def test_the_bare_ollama_literal_no_longer_buys_the_local_price():
    """No live producer sends `provider="ollama"` — the local seam is `ollama-local`."""
    class _Bare:
        tokens_in, tokens_out = 1_000, 500
        provider, model = "ollama", "gpt-4o"
        latency_ms, status = 900, "ok"

    event = event_for(_Bare(), trace_id="t")
    assert event.cost > 0.0


def test_an_unknown_local_model_is_tiered_rather_than_dropped():
    """A model with no price-book row still gets a tier — `cheap`, the permissive fallback."""
    event = event_for(ChatResult("", "some-new-model:4b", "ollama-local", 100, 50), trace_id="t")
    assert event.tier == "cheap"
    assert event.cost == 0.0


def test_the_price_book_says_when_it_was_last_verified():
    """The third source, and the one the other two cannot be."""
    from datetime import date

    assert metering.pricebook().get("updated"), 'the price book stopped saying when it was verified'
    age = metering.pricebook_age_days(today=date(2026, 9, 8))
    assert age is not None and age >= 0


def test_an_unstamped_price_book_counts_as_stale_and_an_unknown_age_does_not_lie():
    """The two answers point opposite ways ON PURPOSE."""
    import json
    from datetime import date

    original = metering.PRICEBOOK_PATH.read_text(encoding="utf-8")
    book = json.loads(original)
    book.pop("updated", None)
    try:
        metering.PRICEBOOK_PATH.write_text(json.dumps(book), encoding="utf-8")
        # `pricebook()` is `lru_cache(maxsize=1)` — the file is read once per process, which
        # is right for a price book and is exactly the trap a test that edits it walks into.
        metering.pricebook.cache_clear()
        assert metering.pricebook_age_days(today=date(2026, 9, 8)) is None
        assert metering.pricebook_is_stale(today=date(2026, 9, 8)) is True
    finally:
        metering.PRICEBOOK_PATH.write_text(original, encoding="utf-8")
        metering.pricebook.cache_clear()


def test_a_book_older_than_the_window_is_stale_and_one_inside_it_is_not():
    """The boundary itself, from both sides, so the threshold cannot drift to nothing."""
    from datetime import date, timedelta

    stamped = date.fromisoformat(str(metering.pricebook()["updated"]))
    inside = stamped + timedelta(days=metering.PRICEBOOK_STALE_DAYS)
    assert metering.pricebook_is_stale(today=inside) is False
    assert metering.pricebook_is_stale(today=inside + timedelta(days=1)) is True


def test_a_claude_code_slug_gets_no_special_rule():
    """Nothing stamps `claude_code`; it follows the generic rule, so unbillable means free."""
    result = ChatResult("", "claude-haiku-4-5", "claude_code", 1_000, 500, metered=False)
    assert event_for(result, trace_id="t").cost == 0.0


@pytest.mark.parametrize("model, rates", [
    ("claude-opus-5-5", (4.00, 20.00, 0.20, 5.00, 8.00)),
    ("claude-sonnet-5-5", (2.00, 10.00, 0.20, 2.50, 4.00)),
    ("claude-fable-5-1", (10.00, 50.00, 0.25, 12.50, 20.00)),
])
def test_the_newer_claude_models_are_priced_with_their_own_cache_rate(model, rates):
    row = metering.pricebook()["models"][model]
    assert (row["input"], row["output"], row["cache_read"],
            row["cache_write_5m"], row["cache_write_1h"]) == rates


OPENAI_MODELS = ("gpt-6-astra", "gpt-6.1-sol", "gpt-6-sol", "gpt-6-luna", "gpt-5.5", "gpt-5.5-pro", "gpt-5.4",
                 "gpt-5.4-pro", "gpt-5.4-mini", "gpt-5.4-nano", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o",
                 "gpt-4o-2024-05-13", "gpt-4o-mini")


@pytest.mark.parametrize("model", OPENAI_MODELS)
def test_a_billed_openai_call_is_not_refused_as_unpriced(model):
    """hostd's forward route reserves a billed call only for a model with a row."""
    from core.security.admission import assert_model_is_priced

    assert_model_is_priced(model)
    assert metering.estimate_cost(model, 1_000_000, 1_000_000) > 0


@pytest.mark.parametrize("pro, base", [("gpt-5.5-pro", "gpt-5.5"), ("gpt-5.4-pro", "gpt-5.4"),
                                       ("gpt-5.4-mini", "gpt-5.4"), ("gpt-4.1-mini", "gpt-4.1"),
                                       ("gpt-4.1-nano", "gpt-4.1"), ("gpt-4o-2024-05-13", "gpt-4o")])
def test_a_variant_is_priced_as_itself_and_not_as_the_model_whose_name_it_starts_with(pro, base):
    """Lookup is by longest prefix, so a variant with no row of its own would be reserved at its base model's rate."""
    assert metering.estimate_cost(pro, 1_000_000, 0) != metering.estimate_cost(base, 1_000_000, 0)


def test_a_chain_member_with_an_unpriced_model_is_refused_and_named():
    from core.security.admission import NotAdmitted, assert_provider_admitted
    with pytest.raises(NotAdmitted, match="claude-opus-9-9"):
        assert_provider_admitted("openai", model="claude-opus-9-9",
                                 budget_remaining_usd=10.0, enrolled=True, env={})
