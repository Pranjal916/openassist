"""`@attack(id)` ties a pytest test to one row of `security/attacks/catalogue.json` — the registry
every lane's wall cites by id. Mirrors `gateway/internal/attacks.Check` on the Go side: both read
the same file and treat an id's status the same way.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: Read fresh inside `attack()`, never bound as a default, so a monkeypatch takes effect on the next
#: decoration (tests/security/test_attacks.py points it at a fixture).
DEFAULT_CATALOGUE = ROOT / "security" / "attacks" / "catalogue.json"

HOLE_CLOSED_MESSAGE = "the hole is closed: set the catalogue status to closed and keep the wall"

#: Statuses a wall may run against without decorating anything special on top.
_RUNS_NORMALLY = {"closed", "interim", "accepted"}


class AttackNotLanded(Exception):
    """`id` is `planned`, or missing from the catalogue altogether."""


def _load(catalogue: Path) -> dict[str, dict]:
    data = json.loads(catalogue.read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in data["attacks"]}


def attack(id: str) -> Callable:
    """Decorate a test with `id`'s catalogue status, read from `DEFAULT_CATALOGUE` at decoration time."""
    entry = _load(DEFAULT_CATALOGUE).get(id)
    if entry is None or entry["status"] == "planned":
        raise AttackNotLanded(
            f"@attack({id!r}): not in {DEFAULT_CATALOGUE}, or still 'planned' — this wall has "
            "no landed control to check yet"
        )
    status = entry["status"]
    if status not in _RUNS_NORMALLY and status != "hole":
        raise AttackNotLanded(f"@attack({id!r}): unknown status {status!r} in {DEFAULT_CATALOGUE}")

    def decorator(fn):
        if status == "hole":
            return pytest.mark.xfail(strict=True, reason=f"{id}: {HOLE_CLOSED_MESSAGE}")(fn)
        return fn  # closed / interim / accepted: run exactly as written.

    return decorator
