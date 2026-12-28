"""The sentinel's parked calls, read (docs/specs/park-resume.md, "What is stored where").

`<audit>/parked/<id>.json` is written by the sentinel alone, read by the console through the guard's
read-only ledger volume, and absent from the agent. The file is the truth about what was asked; an
approval row is display, checked against it before anything acts. This module only reads, at the
bottom of the stack so `core.db` and `core.security.parks` read the same way, and never touches
`<id>.spent` (the sentinel's to say, `/parks/settle`). A file unreadable whole, or whose id is not
its name, is skipped and counted.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core import datadir

__all__ = ["Park", "Parks", "ID_SHAPE", "TASK_LEG_PREFIX", "parked_dir", "visible", "read_all", "read_one", "open_spans"]

#: A task occurrence's trace id prefix (`TaskLegPrefix` in `gateway/internal/policy/parks.go`): the
#: sentinel mints a task capability, and files a park, only for a trace so named.
TASK_LEG_PREFIX = "task-leg:"

#: What an id the sentinel makes looks like; it names a file, so nothing else is read.
ID_SHAPE = re.compile(r"^park-[0-9a-f]{20}$")


@dataclass(frozen=True)
class Park:
    """One parked call, as the file holds it."""

    id: str
    task: str
    trace_id: str
    span_id: str
    ns: str
    tool: str
    cwd: str
    input_sha256: str
    rule: str
    reason: str
    action: str
    preview_mac: str
    #: The call's arguments, or None when the sentinel could not carry them (oversized): such a card can be denied and not run.
    input: dict[str, Any] | None
    sources: tuple[str, ...]
    read_memory: bool
    read_internet: bool
    ts_ms: int
    expires_ms: int

    def read_anything(self) -> bool:
        """The run read something before it parked, even when the name of it was lost."""
        return bool(self.sources) or self.read_memory or self.read_internet

    @property
    def plugin(self) -> str:
        return _split(self.tool)[0]

    @property
    def bare_tool(self) -> str:
        return _split(self.tool)[1]


def _split(wire: str) -> tuple[str, str]:
    """`mcp__<plugin>__<tool>` as (plugin, tool); ("", wire) for a name that is no plugin tool's."""
    if not wire.startswith("mcp__"):
        return "", wire
    plugin, _, tool = wire[len("mcp__"):].partition("__")
    return plugin, tool


@dataclass(frozen=True)
class Parks:
    """The open parks, oldest first, and whether the directory could be read at all."""

    parks: tuple[Park, ...]
    #: Why the directory could not be read ("" when it could, or when it is simply not there yet): Today says the read failed and nothing runs.
    unreadable: str = ""
    #: Files that were there and opened nothing.
    skipped: int = 0


def parked_dir() -> Path:
    return datadir.derived("OPENASSIST_AUDIT_DIR", "audit") / "parked"


def visible() -> bool:
    """Whether this process can see the sentinel's ledger (the audit folder is mounted). The agent
    cannot, and there "no park files" means "cannot look": a caller acting on an empty set asks first."""
    try:
        return parked_dir().parent.is_dir()
    except OSError:
        return False


def _text(raw: dict, key: str) -> str | None:
    value = raw.get(key, "")
    return value if isinstance(value, str) else None


def _parse(path: Path, now_ms: int) -> Park | None:
    """The park this file holds, or None for a file that opens nothing (torn, not an object, an id that is not its name, a missing field)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("id") != path.stem or not ID_SHAPE.match(path.stem):
        return None
    fields = {key: _text(raw, key) for key in ("task", "trace_id", "span_id", "ns", "tool", "cwd", "input_sha256", "rule", "reason", "action",
                                              "preview_mac")}
    ts, expires = raw.get("ts_ms"), raw.get("expires_ms")
    if any(value is None for value in fields.values()) or not all(isinstance(n, int) and not isinstance(n, bool) for n in (ts, expires)):
        return None
    if not (fields["task"] and fields["trace_id"] and fields["span_id"] and fields["tool"] and fields["input_sha256"]):
        return None
    arguments = raw.get("input")
    sources = raw.get("sources")
    return Park(
        id=path.stem, input=arguments if isinstance(arguments, dict) else None,
        sources=tuple(s for s in sources if isinstance(s, str)) if isinstance(sources, list) else (),
        read_memory=raw.get("read_memory") is True, read_internet=raw.get("read_internet") is True,
        ts_ms=ts, expires_ms=expires, **fields)  # type: ignore[arg-type]


def read_all(*, now_ms: int | None = None) -> Parks:
    """Every open park: a file that opens and has not passed its lifetime. The sentinel closes an expired park too; this does not wait for it."""
    now = int(time.time() * 1000) if now_ms is None else now_ms
    directory = parked_dir()
    try:
        names = sorted(p for p in directory.iterdir() if p.suffix == ".json" and p.is_file())
    except FileNotFoundError:
        return Parks(())
    except OSError as exc:
        return Parks((), unreadable=f"{type(exc).__name__}: {exc.strerror or exc}")
    parks, skipped = [], 0
    for path in names:
        park = _parse(path, now)
        if park is None:
            skipped += 1
        elif now < park.expires_ms:
            parks.append(park)
    parks.sort(key=lambda p: (p.ts_ms, p.id))
    return Parks(tuple(parks), skipped=skipped)


def read_one(park_id: str, *, now_ms: int | None = None) -> Park | None:
    """The open park with this id, or None."""
    if not ID_SHAPE.match(park_id or ""):
        return None
    now = int(time.time() * 1000) if now_ms is None else now_ms
    park = _parse(parked_dir() / f"{park_id}.json", now)
    return park if park is not None and now < park.expires_ms else None


def open_spans(trace_id: str) -> frozenset[str]:
    """The spans of this trace that an open park is for: what the end of a run spares (`core.db.run_stop.withdraw_ended`)."""
    return frozenset(p.span_id for p in read_all().parks if p.trace_id == trace_id)
