"""The analyst's five knobs, read from `analyst` in `config/policy.json` and from nowhere else.

No default lives in code: a missing or out-of-bounds value is `PolicyKeyError` naming `analyst.<key>`, so
the job stops rather than run on a number nobody wrote. Bounds sit beside the values
(`analyst.bounds.<key>` is `[lowest, highest]`). `window_hours` is also held to `jobs.analyst.reads`, how
many UTC days back the sentinel lets `audit_read` answer.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.security import rails as rails_mod

__all__ = ["KEYS", "Knobs", "load"]

KEYS = ("silent_days", "pages_per_night", "digest_rows_max", "window_hours", "model_rows_max")


@dataclass(frozen=True)
class Knobs:
    silent_days: int
    pages_per_night: int
    digest_rows_max: int
    window_hours: int
    model_rows_max: int        # rows of each log the model's digest carries, the newest kept


def _int(block: dict, key: str, low: int, high: int) -> int:
    value = block.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise rails_mod.PolicyKeyError(
            f"analyst.{key} is required in {rails_mod.policy_path()} and must be a whole number from "
            f"{low} to {high} (analyst.bounds.{key}), got {value!r}")
    return value


def _bounds(block: dict, key: str) -> tuple[int, int]:
    pair = (block.get("bounds") or {}).get(key) if isinstance(block.get("bounds"), dict) else None
    ok = (isinstance(pair, list) and len(pair) == 2
          and all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in pair)
          and pair[0] <= pair[1])
    if not ok:
        raise rails_mod.PolicyKeyError(
            f"analyst.bounds.{key} is required in {rails_mod.policy_path()} and must be [lowest, highest], "
            f"two positive whole numbers, got {pair!r}")
    return pair[0], pair[1]


def load(policy: dict | None = None) -> Knobs:
    """The five knobs of the policy in force (or of `policy`), or `PolicyKeyError`."""
    doc = rails_mod.effective()[0] if policy is None else policy
    block = doc.get("analyst") if isinstance(doc, dict) else None
    if not isinstance(block, dict):
        raise rails_mod.PolicyKeyError(
            f"analyst is required in {rails_mod.policy_path()} and must be an object of the analyst's five knobs")
    got = {key: _int(block, key, *_bounds(block, key)) for key in KEYS}
    reach = max((r.get("days_back_max", 0) for r in ((doc.get("jobs") or {}).get("analyst") or {}).get("reads", [])
                 if isinstance(r, dict)), default=0)
    if got["window_hours"] * 3_600_000 > reach * 86_400_000:
        raise rails_mod.PolicyKeyError(
            f"analyst.window_hours is {got['window_hours']}, past the {24 * reach} hours "
            f"jobs.analyst.reads.days_back_max ({reach}) lets the sentinel answer")
    return Knobs(**got)
