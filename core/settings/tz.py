"""The owner's timezone: the one function every reader of "the owner's day" or "local time" asks.

`assistant.tz` lives in the routing overlay on the policy volume, so every process reads it without a
database.

Order: the setting; else `OPENASSIST_TZ` when it names a real zone; else the `curate` job's `tz`; else UTC.
The last two are the lever's default. Never raises: a bad value falls to the next source, since unattended
jobs must not crash on a zone. The schedule read is cached per process behind the files' stamps
(`_schedule_stamp`).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

from core.jobs.scheduler import job as job_mod
from core.tools import overlay as overlay_mod

__all__ = ["KEY", "NEST", "FIELD", "OWNER", "ENV", "zones", "chosen", "fallback_name", "owner_zone", "zone_of", "now"]

KEY = "assistant.tz"
#: Where the lever lives in the routing overlay (`{"assistant": {"tz": ...}}`).
NEST, FIELD = "assistant", "tz"
#: A job's `tz` that means "the owner's zone, whatever it is now" (`core.jobs.scheduler.job.Job.zone`).
OWNER = "owner"
ENV = "OPENASSIST_TZ"
#: The job whose `tz` names the owner's zone when nothing else does.
_CURATE_JOB = "curate"
_TZ_CACHE: dict[str, object] = {}


@lru_cache(maxsize=1)
def zones() -> tuple[str, ...]:
    """Every IANA zone a person picks from: `Area/City` names and UTC, sorted; `posix/`, `right/` and legacy
    aliases are left out of the list but still accepted from the environment."""
    keep = {name for name in available_timezones()
            if "/" in name and not name.startswith(("posix/", "right/", "Etc/", "SystemV/"))}
    return tuple(sorted(keep | {"UTC"}))


def _valid(name: object) -> ZoneInfo | None:
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        return ZoneInfo(name.strip())
    except Exception:                                                    # noqa: BLE001
        return None


#: `chosen()`'s process cache: `{"stamp": (path, inode, mtime_ns, size), "zone": ...}`; the overlay is parsed
#: again only when the file moves.
_CHOSEN: dict[str, object] = {}


def _overlay_stamp() -> tuple[str, int, int, int]:
    """The file's identity: a write is a new file (`overlay.atomic_write` replaces it), so the inode moves even inside one clock tick."""
    target = overlay_mod.path_for("routing")
    try:
        seen = target.stat()
        return str(target), seen.st_ino, seen.st_mtime_ns, seen.st_size
    except OSError:
        return str(target), 0, 0, 0


def chosen() -> str:
    """The zone the owner picked in Settings, or "" when none (or one the system no longer knows)."""
    stamp = _overlay_stamp()
    if _CHOSEN.get("stamp") != stamp:
        holder = overlay_mod.read("routing").get(NEST)
        value = holder.get(FIELD) if isinstance(holder, dict) else None
        _CHOSEN["stamp"], _CHOSEN["zone"] = stamp, value.strip() if _valid(value) else ""
    return str(_CHOSEN["zone"])


def _schedule_stamp() -> tuple[str, float, str, float]:
    """`(schedule path, its mtime, overlay path, its mtime)`: the two files the curate fallback reads."""
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    schedule = job_mod.schedule_path()
    overlay = overlay_mod.path_for("schedule")
    return (str(schedule), _mtime(schedule), str(overlay), _mtime(overlay))


def _read_curate_tz() -> str:
    """The curate job's `tz`: the shipped entry, under the cadence overlay's. Read from the two files
    directly, not through the schedule loader, which reaches most of the tree."""
    try:
        shipped = json.loads(job_mod.schedule_path().read_text(encoding="utf-8"))
        entry = next((e for e in shipped.get("jobs") or [] if isinstance(e, dict) and e.get("name") == _CURATE_JOB), {})
        cadence = overlay_mod.read("schedule").get("cadence") or {}
        moved = cadence.get(_CURATE_JOB) if isinstance(cadence, dict) else None
        named = (moved or {}).get("tz") if isinstance(moved, dict) else None
        named = named or entry.get("tz")
    except Exception:                                                    # noqa: BLE001
        return "UTC"
    return named if named != OWNER and _valid(named) else "UTC"


def _curate_tz() -> str:
    stamp = _schedule_stamp()
    if _TZ_CACHE.get("stamp") != stamp:
        _TZ_CACHE["stamp"], _TZ_CACHE["tz"] = stamp, _read_curate_tz()
    return str(_TZ_CACHE["tz"])


def fallback_name() -> str:
    """The zone in force while the owner has chosen none: `OPENASSIST_TZ`, else the curate job's, else UTC."""
    named = os.environ.get(ENV, "").strip()
    if _valid(named):
        return named
    return _curate_tz()


def owner_zone() -> ZoneInfo:
    """THE OWNER'S ZONE. Every reader of the owner's day, quiet hours or a local clock asks this."""
    return _valid(chosen()) or _valid(fallback_name()) or ZoneInfo("UTC")


def zone_of(name: str | None) -> ZoneInfo:
    """A job's or a request's zone: `owner` (or nothing) is the owner's, any other name is itself."""
    if not name or name == OWNER:
        return owner_zone()
    return ZoneInfo(name)


def now() -> datetime:
    """This moment on the owner's wall clock."""
    return datetime.now(owner_zone())


# The job leaf imports no settings; it asks this for `tz: "owner"`.
job_mod.owner_zone = owner_zone
