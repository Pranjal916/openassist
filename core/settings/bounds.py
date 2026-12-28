"""The bounds the Limits page draws: the `limit` rows of `core/settings/surface.TABLE`, read out of
`config/policy.json`.

Read only. `GET /policy` answers one row per bound (value, range, whose word, floor, `group`, `file`, and the
page's words `label`, `unit`, `display`, `range_display`). It serves exactly the keys in `SERVED`, never the
document, so nothing else in the file can reach the page by being added to it; `tests/settings/test_parity.py`
classifies the rest.

`source` is `the file`, or `you` when the owner's overlay carries the key in kind and range. A row whose value
in force is set by another service's environment carries `running` (`surface.Running`); this process never
reads that knob from its own environment. An `env:` row's value is the default, `source` `environment`. A
missing key is left out, not invented. Ranges are the file's `ranges` map or the row's `range_at`, else
`range: null`. A `routing:` row reads `config/routing.json` with its data-dir overlay.
"""

from __future__ import annotations

import json
from typing import Any

from core.config import routing
from core.security import rails
from core.settings import surface

__all__ = ["SERVED", "FLOORS", "FILE", "YOU", "ENVIRONMENT", "LABELS", "GROUPS", "POLICY_FILE", "ROUTING_FILE", "say", "rows"]

_LIMITS = surface.limits()
#: The bounds the page draws, in its order (grouped). Dotted keys name nested sections.
SERVED: tuple[str, ...] = tuple(key for key, _ in _LIMITS)
#: A bound in plain words: `(label, unit, note)`, from the surface table.
LABELS: dict[str, tuple[str, str, str]] = {key: (row.label, row.unit, row.note) for key, row in _LIMITS}
GROUPS: dict[str, str] = {key: row.group for key, row in _LIMITS}
#: A hard line: shown with its lock, and no setting moves it.
FLOORS = frozenset({"pause_irreversible"})
FILE, YOU, ENVIRONMENT = "the file", "you", "environment"
POLICY_FILE, ROUTING_FILE = "config/policy.json", "config/routing.json"
_ROUTING, _ENV = "routing:", "env:"
#: How a `mode` row reads.
_MODES = {"decide": "Enforcing", "observe": "Watching only", "ask": "Asks first", "deny": "Refuses"}


def _num(value: float) -> str:
    return f"{value:,}" if float(value).is_integer() else f"{value:,.4g}"


def say(unit: str, value: Any) -> str:
    """A value as a person reads it: `3600` seconds is "1 hour", `600` is "10 min", `2048` tokens is "about 1,500 words"."""
    if isinstance(value, bool):
        return "On" if value else "Off"
    if unit == "mode":
        return _MODES.get(str(value), str(value))
    if not isinstance(value, (int, float)):
        return str(value)
    if unit == "seconds":
        if value < 60:
            return f"{value:g} s"
        if value >= 3600:
            hours = value / 3600
            return f"{hours:g} hour{'' if hours == 1 else 's'}"
        mins = value / 60
        return f"{mins:g} min"
    if unit == "words":
        return f"about {round(value * 0.75 / 50) * 50:,} words"
    if unit == "levels":
        return "Never" if value == 0 else f"{value:g} level{'' if value == 1 else 's'}"
    if unit in ("days", "hours"):
        return f"{value:g} {unit[:-1] if value == 1 else unit}"
    if unit == "share":
        return f"{value * 100:g}%"
    if unit == "percent":
        return f"{value:g}%"
    if unit == "characters":
        return f"{_num(value)} characters"
    if unit == "bytes":
        for size, name in ((10**9, "GB"), (10**6, "MB"), (10**3, "KB")):
            if value >= size:
                return f"{value / size:.3g} {name}"
        return f"{value:g} bytes"
    return _num(value) if isinstance(value, int) else f"{value:g}"


def _dig(doc: Any, dotted: str) -> tuple[Any, bool]:
    for part in dotted.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return None, False
        doc = doc[part]
    return doc, True


def _kind(value: Any) -> str | None:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "text", list: "list"}.get(type(value))


def _pair(got: Any) -> list[int | float] | None:
    ok = (isinstance(got, list) and len(got) == 2
          and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in got))
    return list(got) if ok and got[0] <= got[1] else None


def _overlay() -> dict:
    try:
        doc = json.loads(rails.overlay_path().read_bytes().decode("utf-8") or "{}")
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _policy_row(key: str, document: dict, over: dict, range_at: str | None) -> tuple | None:
    value, found = _dig(document, key)
    kind = _kind(value) if found else None
    if kind is None:
        return None
    if kind != "number":
        bounds = None
    elif range_at:
        bounds = _pair(_dig(document, range_at)[0])
    else:
        ranges = document.get("ranges")
        bounds = _pair(ranges.get(key) if isinstance(ranges, dict) else None)
    mine, has = _dig(over, key)
    has = has and key.split(".")[0] in rails.OVERLAY_KEYS
    source = FILE
    if (has and key not in FLOORS and _kind(mine) == kind
            and (bounds is None or bounds[0] <= mine <= bounds[1])):
        value, source = mine, YOU
    return value, kind, bounds, source, POLICY_FILE


def _routing_row(key: str) -> tuple | None:
    dotted = key.removeprefix(_ROUTING)
    head, _, leaf = dotted.partition(".")
    if head != "interactive_caps":
        return None
    value = routing.current().interactive_caps().get(leaf)
    if value is None:
        return None
    try:
        mine = json.loads(routing.overlay_path().read_text(encoding="utf-8") or "{}")
    except (OSError, UnicodeDecodeError, ValueError):
        mine = {}
    source = YOU if isinstance(mine, dict) and isinstance(mine.get(head), dict) else FILE
    return value, "number", None, source, ROUTING_FILE


def _row(key: str, limit: surface.Limit, document: dict, over: dict) -> tuple | None:
    if key.startswith(_ROUTING):
        return _routing_row(key)
    if key.startswith(_ENV):
        default = limit.running.default if limit.running else None
        return None if default is None else (default, "number", None, ENVIRONMENT, "")
    return _policy_row(key, document, over, limit.range_at)


def rows() -> list[dict]:
    """Every served bound its file carries, with the owner's overlay applied and, where a service picks the running value, its default."""
    document, _ = rails.effective()
    over = _overlay()
    out = []
    for key, limit in _LIMITS:
        got = _row(key, limit, document, over)
        if got is None:
            continue
        value, kind, bounds, source, file = got
        running = None
        if limit.running is not None and not key.startswith(_ENV):
            running = {"display": say(limit.unit, limit.running.default), "service": limit.running.service}
        elif limit.running is not None:
            running = {"display": say(limit.unit, value), "service": limit.running.service}
        out.append({"key": key, "value": value, "kind": kind, "range": bounds,
                    "source": source, "floor": key in FLOORS, "group": limit.group, "file": file, "running": running,
                    "label": limit.label, "unit": limit.unit, "display": say(limit.unit, value), "note": limit.note,
                    "range_display": None if bounds is None else {"low": say(limit.unit, bounds[0]), "high": say(limit.unit, bounds[1])}})
    return out
