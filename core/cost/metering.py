"""What a model call cost, computed at write time.

One number, `cost`: tokens times what the model that ran it charges. No subscription is modelled
(`docs/specs/1-model-lane.md`, "One cost number.").

`cost` is always estimated from the price book via `event_for`; no vendor figure is collected at runtime.
`tests/cost/test_cost_arithmetic.py` checks the book's arithmetic against one live capture only, so it does
not catch a book that drifts from vendor list rates. Historical rows are corrected by migration 030.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from core.types import Event, new_id

PRICEBOOK_PATH = Path(__file__).parent / "pricebook.json"

_MILLION = 1_000_000


@lru_cache(maxsize=1)
def pricebook() -> dict:
    return json.loads(PRICEBOOK_PATH.read_text())


#: How long a published price stays trustworthy without a re-check: not a vendor guarantee, the interval after
#: which "nobody has looked" is the likelier explanation.
PRICEBOOK_STALE_DAYS = 30


def pricebook_age_days(today: date | None = None) -> int | None:
    """How long since the price book was last verified. `None` when it does not say.

    Every cost figure is tokens times a price from this file, so a stale book makes every number wrong in the
    same direction (usually overstated, since prices fall). Two agreeing sources are no check if both are
    stale; the date checks whether anybody looked. `None`, not a large number, keeps "unstamped" distinct from
    "old".
    """
    stamped = str(pricebook().get("updated") or "").strip()
    try:
        was = date.fromisoformat(stamped)
    except ValueError:
        return None
    return max((today or date.today()) - was, timedelta(0)).days


def pricebook_is_stale(today: date | None = None) -> bool:
    """Whether the book is old enough to warn about. Unstamped counts as stale (fail closed)."""
    age = pricebook_age_days(today)
    return age is None or age > PRICEBOOK_STALE_DAYS


def _resolve(model: str) -> dict | None:
    """Look a model up in the price book; longest-prefix match tolerates dated suffixes
    (`claude-haiku-4-5-20251001` finds `claude-haiku-4-5`).
    """
    models = pricebook()["models"]
    if model in models:
        return models[model]
    candidates = [k for k in models if model.startswith(k)]
    return models[max(candidates, key=len)] if candidates else None


def estimate_cost(
    model: str,
    tokens_in: int,
    tokens_out: int,
    cache_read: int = 0,
    cache_write_5m: int = 0,
    cache_write_1h: int = 0,
) -> float | None:
    """Price a call from the reference book. None if the model is unknown.

    `tokens_in` is the uncached input only; cached tokens bill at the cache_read rate.
    """
    rates = _resolve(model)
    if rates is None:
        return None
    return (
        tokens_in * rates["input"]
        + tokens_out * rates["output"]
        + cache_read * rates["cache_read"]
        + cache_write_5m * rates["cache_write_5m"]
        + cache_write_1h * rates["cache_write_1h"]
    ) / _MILLION


def baseline_for_tier(tier: str, tokens_in: int, tokens_out: int, cache_read: int = 0) -> float:
    """Price work at the tier it *required*, whatever actually ran it.

    Prices no ordinary call: it is the admission gate's upper-bound estimate for a model not in the book
    (`core/security/admission.py`), and `event_for`'s price for a metered model that left the book.
    """
    model = pricebook()["tier_defaults"].get(tier)
    if model is None:
        raise ValueError(f"Unknown tier {tier!r}")
    return estimate_cost(model, tokens_in, tokens_out, cache_read=cache_read) or 0.0


def _local_entry(model: str) -> dict | None:
    """The local catalog row for a model, tolerating Ollama's tag suffixes."""
    catalog = pricebook().get("local_models", {})
    entry = catalog.get(model)
    if entry is None:
        base = model.split(":", 1)[0]
        entry = next((v for k, v in catalog.items() if k.split(":", 1)[0] == base), None)
    return entry if isinstance(entry, dict) else None


def tier_for_local_model(model: str) -> str:
    """Which tier a local model stands in for, so its work can be priced.

    Unknown local models fall to `cheap` rather than raising, so a call never vanishes from the ledger.
    """
    return (_local_entry(model) or {}).get("tier", "cheap")


def chat_capable(model: str) -> bool:
    """Whether a local model can hold a conversation at all.

    `capabilities.local_models` lists every installed model, embedders included; the pricebook row's
    `"chat": false` marks one that cannot chat. Unknown models default to capable, so a freshly pulled chat
    model is routable before anyone edits a JSON file.
    """
    return bool((_local_entry(model) or {}).get("chat", True))


#: What a cached read weighs against a fresh input token in the run's budget: ours, flat, so a budget does not
#: move with a provider's price.
CACHED_WEIGHT = 0.1


def units_of(result, *, prefix: int = 0) -> int:
    """What one call weighs against the run's budget: `tokens_out + fresh_in + 0.1 x cached_in` (a cache write
    is fresh input). `prefix`, the unchanged start of the prompt, stands in for the cached part only on an
    unbilled call (`metered` false) that reports no cache split; a paid provider that reports no split pays
    full weight."""
    tokens_in = max(0, int(getattr(result, "tokens_in", 0) or 0))
    cached = min(max(0, int(getattr(result, "cached_in", 0) or 0)), tokens_in)
    if not cached and prefix > 0 and not getattr(result, "metered", True):
        cached = min(prefix, tokens_in)
    return max(0, int(getattr(result, "tokens_out", 0) or 0)) + (tokens_in - cached) + int(round(cached * CACHED_WEIGHT))


def event_for(
    result,
    *,
    trace_id: str,
    parent_id: str | None = None,
    ns: str = "work",
    span_id: str | None = None,
    prefix: int = 0,
) -> Event:
    """Turn one `chat()` into an event row. `prefix` is the unchanged start of the prompt (`units_of`).

    `cost` is tokens times this model's own price, 0.00 for a call nobody billed. `result` is deliberately
    unannotated (naming `ChatResult` would import `core.inference.model` and its cycle); it needs `model`,
    `provider`, `tokens_in`, `tokens_out`, `latency_ms`, `status`, and `cached_in`, `metered` where known.

    `metered` means billable, not off-box: a provider slug says nothing about where its endpoint is, so free
    is read from `metered` (what `client_for` resolved), never from a name. A declared-free cloud row is
    written like a loopback row: cost 0.0 and a `tier` from `tier_for_local_model`; `on_machine` (migration
    136) says which zero. Not `core/security/metered.py`'s counter, which counts calls with no row.
    """
    # Missing means metered, so an unfamiliar producer is priced rather than silently zeroed.
    local = not getattr(result, "metered", True)
    tier = tier_for_local_model(result.model) if local else "cheap"
    # A metered model missing from the book (it left between admission and recording) is priced at the tier's
    # reference, not zero. `ChatResult.tokens_in` is everything read; the `events` table's `tokens_in` is
    # uncached input (`001_init.sql`), so the split happens once here, and `estimate_cost` prices the parts at
    # their own rates. `max(0, ...)` guards a cached count above the total; an older producer has no
    # `cached_in`.
    cached = max(0, int(getattr(result, "cached_in", 0) or 0))
    fresh_in = max(0, result.tokens_in - cached)
    if local:
        priced = 0.0
    else:
        book = estimate_cost(result.model, fresh_in, result.tokens_out, cached)
        priced = book if book is not None else baseline_for_tier(
            tier, fresh_in, result.tokens_out)
    return Event(
        trace_id=trace_id,
        span_id=span_id or new_id(),
        parent_id=parent_id,
        kind="model_call",
        provider=result.provider,
        model=result.model,
        tier=tier,
        tokens_in=fresh_in,
        tokens_out=result.tokens_out,
        cache_read=cached,
        cost=priced,
        ns=ns,
        latency_ms=result.latency_ms,
        status=result.status,
        # Empty for a producer that does not decompose its latency; the sink writes NULL, not `{}`.
        timings=dict(getattr(result, "timings", None) or {}),
        # Which of the two zeroes a free call is: the client's measure of its endpoint; None when not said.
        on_machine=getattr(result, "on_machine", None),
        units=units_of(result, prefix=prefix),
    )
