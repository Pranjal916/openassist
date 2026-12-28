# core.cost

What a call costs, independent of who made it or why.

- `metering.py` — turns a provider's usage numbers into money, by model, at write time
- `pricestate.py` — whether a figure of dollars is a price: `local`, `priced`, or `unpriced` for a call that left and recorded none (the rule every cost screen and `system_state` share)

**Tests:** `tests/cost/test_cost_arithmetic.py`, `tests/cost/test_cached_tokens_and_timings.py`, `tests/agent/test_self_state.py` (the price rule, against `frontend/tests/fixtures/price-rule.json`).

**Longer narrative:** none dedicated.
