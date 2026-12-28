"""The numbers that measure curation, read from the routing file (`memory.quality`).

The shipped file `config/routing.json` carries them and the data directory's overlay may
change them, key by key. There is no default in code: a key that is missing, not a number or
out of range raises `QualityConfigError` naming the key, so a limit cannot go missing quietly.
"""

from __future__ import annotations

import json

from core.config import routing as routing_mod

__all__ = ["QualityConfigError", "agreement_days", "evidence_cover"]


class QualityConfigError(RuntimeError):
    """A `memory.quality` key that is missing or invalid, named in the message."""


def _section(path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    memory = raw.get("memory") if isinstance(raw, dict) else None
    quality = memory.get("quality") if isinstance(memory, dict) else None
    return quality if isinstance(quality, dict) else {}


def _value(key: str):
    held = {**_section(routing_mod.config_path()), **_section(routing_mod.overlay_path())}
    if key not in held:
        raise QualityConfigError(f"routing.json memory.quality.{key} is not set")
    return held[key]


def _number(key: str, *, whole: bool, low: float, high: float | None = None) -> float:
    value = _value(key)
    ok = isinstance(value, int) if whole else isinstance(value, (int, float))
    if isinstance(value, bool) or not ok or value < low or (high is not None and value > high):
        bound = f"between {low} and {high}" if high is not None else f"at least {low}"
        raise QualityConfigError(
            f"routing.json memory.quality.{key} must be a "
            f"{'whole number' if whole else 'number'} {bound}, not {value!r}")
    return value


def agreement_days() -> int:
    """The window, in days, of the agreement line."""
    return int(_number("agreement_days", whole=True, low=1))


def evidence_cover() -> float:
    """How much of a day line an owner append must cover to count as the same claim, 0..1."""
    return float(_number("agreement_evidence_cover", whole=False, low=0, high=1))
