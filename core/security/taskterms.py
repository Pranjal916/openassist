"""The terms of the standing tasks the owner agreed to, written for the sentinel (`docs/specs/3-gateway.md`, "Task terms").

A task the owner wrote is a line in `authored-tasks.json`, on the policy volume beside this file. What a
task may run as, and what counts as the owner's words while it does, is this file, `task-terms.json` on the `policy` volume that only the console
mounts read-write. The sentinel reads it at mint (`/turns/begin` naming the task) and mints `task:<name>` only against an entry here; a task with no
entry mints nothing, and an entry that names a hard line fails to load (`gateway/internal/policy/taskterms.go`).

The entry is written when the owner switches the task on (`core.api.v1.owner.set_job_enabled`, the tap on the card that shows its instructions) and
removed when the owner switches it off or deletes it. Nothing else writes here: `tests/security/test_task_terms.py` holds that the owner's routes are the
only callers. The instructions are the words the owner agreed to, copied as they stood at the tap, so an edit of the task's text afterwards
is not the owner's words.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from core.util import shape
from core import datadir
from core.tools import overlay

__all__ = ["FILE", "PRE_ALLOWS", "path", "read", "agree", "switched_on_ms", "withdraw"]

FILE = "task-terms.json"
#: The classes of private mark a task's terms may pre-allow for that task; nothing else is pre-allowable (the hard lines never load).
PRE_ALLOWS = ("name", "email", "phrase", "number")


def path() -> Path:
    return datadir.policy_dir() / FILE


def read() -> dict[str, dict]:
    """The entries on file by task name; a file that is missing or unreadable holds none."""
    try:
        found = json.loads(path().read_text(encoding="utf-8")).get("tasks")
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(e.get("name")): e for e in found or [] if isinstance(e, dict) and e.get("name")}


def switched_on_ms(name: str) -> int | None:
    """When the owner last switched the task on (ms), or None. Kept beside `tasks`, never in an entry: the sentinel reads entries strictly."""
    try:
        when = json.loads(path().read_text(encoding="utf-8")).get("agreed", {}).get(name)
    except (OSError, ValueError, AttributeError):
        return None
    return when if isinstance(when, int) else None


def _write(entries: dict[str, dict], *, agreed: str = "") -> None:
    where = path()
    try:
        times = {k: v for k, v in json.loads(where.read_text(encoding="utf-8")).get("agreed", {}).items() if k in entries}
    except (OSError, ValueError, AttributeError):
        times = {}
    if agreed:
        times[agreed] = int(time.time() * 1000)
    shape.ensure_folder(where.parent)
    overlay.atomic_write_bytes(where, json.dumps({"tasks": [entries[k] for k in sorted(entries)], "agreed": times}, indent=1).encode())


def _schedule_words(task: dict) -> str:
    cadence = str(task.get("every") or "day")
    if task.get("on"):
        cadence = f"{cadence} on {task['on']}"
    return " ".join(part for part in (cadence, f"at {task['at']}" if task.get("at") else "", str(task.get("tz") or "")) if part)


def agree(task: dict, *, pre_allows: tuple[str, ...] = (), budget_usd: float | None = None) -> dict:
    """Write the terms the owner just agreed to for one authored task (a dict as `authored.entries()` returns it) and return the entry."""
    allowed = [p for p in pre_allows if p in PRE_ALLOWS]
    entry: dict = {"name": str(task["name"]), "instructions": str(task.get("task") or "").strip(),
                   "schedule": _schedule_words(task), "pre_allows": [{"mark": p} for p in allowed]}
    if budget_usd is not None:
        entry["budget_usd"] = float(budget_usd)
    entries = read()
    entries[entry["name"]] = entry
    _write(entries, agreed=entry["name"])
    return entry


def withdraw(name: str) -> bool:
    """Take a task's terms away: the task mints nothing from the next run. False when there were none."""
    entries = read()
    if entries.pop(name, None) is None:
        return False
    _write(entries)
    return True
