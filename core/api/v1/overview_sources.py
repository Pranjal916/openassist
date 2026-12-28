"""What the Overview route reads that is slow, or changes rarely, kept between its refetches.

The page refetches whenever the `runs` revision moves, which is on every new event of every live run, so each read here is paid for once and then topped up:
the gateway's audit lines are parsed once, a line at a time, and only their new bytes after that (and kept whole for the hour and as `Slim` for the rest of the day), a plugin's spec is unsealed when its file changes, and a rooms broker that cannot be
asked (it can take its whole read timeout to fail) is not asked again for `ROOMS_TTL_S`. One `Sources` is built with the app (`core/api/door.py`, as
`app.state.overview_sources`) and holds the only state; it is thread safe, since a threadpool serves the route.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from core.plugins.adapters.policystore import PolicyStore
from core.workload.lan import Lan
from core.types import plugin_title

__all__ = ["AUDIT_LINES", "AuditTail", "FailureMemo", "PluginHosts", "Sources", "WINDOW_TTL_S", "Window"]

#: Gateway lines kept for the day's hosts and the hour's verdicts: the newest of them. A busier day than this is read from its newest lines, and the read says so.
AUDIT_LINES = 20_000
#: How long a broker that could not be asked is left alone, so one that hangs costs one wait in this long and not one for each refetch. A broker that answers is
#: asked every time: a room that stopped must not stay drawn as running.
ROOMS_TTL_S = 5.0
#: How long a window of the day that was answered is kept (`Window`): a refetch on every frame of a live run asks for the same day, and the broker and hostd are asked for it once in this long.
#: A call that has just returned reaches the page on the settle refetch the page makes a few seconds after a room changes, not on the next frame.
WINDOW_TTL_S = 2.0
#: The keys of a gateway line the Overview uses, and the decisions that are about a call (an outcome says what became of one that was allowed).
KEEP = ("trace_id", "span_id", "tool_use_id", "decision", "rule", "host", "ts_ms", "tool", "reason", "latency_us", "ticket")
#: A reason is a sentence of the gateway's, kept to this many characters: twenty thousand lines are held at once.
REASON_CUT = 240
#: The keys whose values come from a bounded vocabulary and repeat across lines, stored once each. Never `reason`: it is a free sentence of the gateway's, and an interned string
#: is never freed, so each distinct one would stay for the life of the console after its line is dropped.
_REPEATED = ("decision", "rule", "host", "tool")
DECISIONS = frozenset({"allow", "executed", "deny", "need_approval", "not_run"})
#: What the day's reads use of a line older than the hour: the hosts the gateway let a call reach, a silent call's verdict and what the day reached read the first seven, and a span
#: whose call began before the hour (its decision line is stamped at the start, the span by its end) and a mark of the day read the rest as the span of the hour does. `ticket` is kept because a line
#: that lost it would read as a ticket that did not go out; `latency_us` is one number. What is let go is the sentence it gave as its reason, the bulk of a line, and only for the lines that allowed or
#: performed a call (`_REASON_KEPT`): a refusal keeps the reason it gave. A reason a slim line lost reads as null, which is "not known". A line named by `tool_use_id` alone is joined by it as `span_id`.
SLIM = ("trace_id", "span_id", "decision", "rule", "host", "ts_ms", "tool", "ticket", "latency_us", "reason")
#: The decisions whose reason a slim line keeps: the ones that stopped, held or did not run a call, which are few. `allow` and `executed` are nearly every line of a day.
_REASON_KEPT = frozenset({"deny", "need_approval", "not_run"})
_SLIM = frozenset(SLIM)

T = TypeVar("T")


@dataclass
class _File:
    """One day's file as far as it has been read: the bytes consumed (to the last whole line), the stat it had then, and its kept lines oldest first."""

    offset: int = 0
    size: int = -1
    mtime: int = -1
    inode: int = -1
    cut: bool = False
    lines: list[Mapping[str, Any]] = field(default_factory=list)
    #: Where the lines not yet slimmed begin: those before it are `Slim` or newer than the hour was when they were looked at.
    whole_from: int = 0


class Slim(Mapping[str, Any]):
    """A line of the gateway's as the day keeps it once the hour has passed it: `SLIM`'s keys, as slots (a dict of seven keys is half the memory of twenty thousand lines). It reads as the dict
    it was cut from (`get`, `[]`, `in`, `len`), with no key it did not keep."""

    __slots__ = SLIM

    def __init__(self, line: Mapping[str, Any]) -> None:
        for key in SLIM:
            setattr(self, key, line.get(key))
        if self.span_id is None:
            self.span_id = line.get("tool_use_id")
        if self.decision not in _REASON_KEPT:
            self.reason = None

    def get(self, key: Any, default: Any = None) -> Any:
        value = getattr(self, key, None) if key in _SLIM else None
        return default if value is None else value

    def __getitem__(self, key: str) -> Any:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __iter__(self) -> Iterator[str]:
        return (key for key in SLIM if getattr(self, key) is not None)

    def __len__(self) -> int:
        return sum(1 for _ in self)


def _kept(raw: bytes) -> dict[str, Any] | None:
    """One line of a file as the page keeps it whole, or `None` for a line that is no decision."""
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("decision") not in DECISIONS:
        return None
    kept = {key: record[key] for key in KEEP if key in record}
    if isinstance(kept.get("reason"), str):
        kept["reason"] = kept["reason"][:REASON_CUT]
    for key in _REPEATED:
        if isinstance(kept.get(key), str):
            kept[key] = sys.intern(kept[key])
    return kept


def _stamp(record: Mapping[str, Any]) -> int | None:
    at = record.get("ts_ms")
    return at if isinstance(at, int) and not isinstance(at, bool) else None


def _slimmed(line: Mapping[str, Any], full_since_ms: int | None) -> Mapping[str, Any]:
    """`line` as `Slim` when it is older than `full_since_ms` (`None`: whole whatever its age), else as it is."""
    at = _stamp(line)
    return Slim(line) if full_since_ms is not None and not isinstance(line, Slim) and at is not None and at < full_since_ms else line


class AuditTail:
    """The gateway's lines, newest first, parsed once. The files are append-only, so a read takes the bytes that arrived since the last and keeps `limit` lines of a day."""

    def __init__(self, limit: int = AUDIT_LINES) -> None:
        self._limit = limit
        #: How far past `limit` a file's lines may run while it is read before the oldest are let go: a quarter more, so the cost of cutting is paid once in `limit // 4` lines.
        self._slack = max(1, limit // 4)
        self._days: dict[Path, _File] = {}
        self._lock = threading.Lock()

    def _read(self, path: Path, full_since_ms: int | None) -> _File | None:
        try:
            stat = path.stat()
            seen = self._days.get(path)
            if seen is None or stat.st_size < seen.size or stat.st_ino != seen.inode:
                seen = _File()
            if (stat.st_size, stat.st_mtime_ns) != (seen.size, seen.mtime):
                with path.open("rb") as handle:
                    handle.seek(seen.offset)
                    for raw in handle:      # a line at a time: the file is never held whole, and a line is slimmed as it is read if the hour has passed it
                        if not raw.endswith(b"\n"):
                            break
                        seen.offset += len(raw)
                        if (kept := _kept(raw)) is not None:
                            seen.lines.append(_slimmed(kept, full_since_ms))
                            if len(seen.lines) >= self._limit + self._slack:      # a day bigger than the cap is never held whole while it is read
                                self._trim(seen)
                seen.size, seen.mtime, seen.inode = stat.st_size, stat.st_mtime_ns, stat.st_ino
                if len(seen.lines) > self._limit:
                    self._trim(seen)
            self._age(seen, full_since_ms)
        except OSError:
            return None
        return seen

    def _trim(self, seen: _File) -> None:
        """Keep the newest `limit` lines, and say a read of the window may have left older ones out."""
        dropped = len(seen.lines) - self._limit
        seen.lines, seen.cut, seen.whole_from = seen.lines[dropped:], True, max(0, seen.whole_from - dropped)

    @staticmethod
    def _age(seen: _File, full_since_ms: int | None) -> None:
        """Slim the lines the hour has passed since the last read, from where the whole ones begin: lines are in the order the gateway wrote them, so the first newer than the hour ends it."""
        if full_since_ms is None:
            return
        while seen.whole_from < len(seen.lines):
            line = seen.lines[seen.whole_from]
            if not isinstance(line, Slim):
                at = _stamp(line)
                if at is None or at >= full_since_ms:
                    return
                seen.lines[seen.whole_from] = Slim(line)
            seen.whole_from += 1

    def lines(self, directory: Path, since_ms: int, *, full_since_ms: int | None = None) -> tuple[list[Mapping[str, Any]], bool]:
        """The newest `limit` kept lines stamped at or after `since_ms`, newest first, and whether older ones in the window were left out. A line with no time is outside any window. A line
        older than `full_since_ms` (the hour's start; `None`: none) is `Slim`, and stays so."""
        first = datetime.fromtimestamp(since_ms / 1000, UTC).strftime("%Y%m%d")
        out: list[Mapping[str, Any]] = []
        partial = False
        used: dict[Path, _File] = {}
        with self._lock:
            for path in sorted(directory.glob("gateway-*.jsonl"), reverse=True):
                if path.stem.removeprefix("gateway-").replace("-", "") < first:
                    break
                day = self._read(path, full_since_ms)
                if day is None:
                    continue
                used[path] = day
                reached_the_window_edge = False
                for record in reversed(day.lines):
                    at = _stamp(record)
                    if at is None:
                        continue
                    if at < since_ms:
                        reached_the_window_edge = True
                        break
                    if len(out) >= self._limit:
                        partial = True
                        break
                    out.append(record)
                # The whole day is in the window: lines the cap dropped from its start may be in it too.
                partial = partial or (day.cut and not reached_the_window_edge)
                if partial or reached_the_window_edge:
                    break
            self._days = used
        return out, partial


def _lan(entry: Lan) -> dict[str, Any]:
    """One host of the owner's own network a plugin is pinned to: where it is, how it is spoken to and what its certificate is pinned by (the leaf's or the CA's hash)."""
    try:
        pin = entry.pin or (entry.ca_pin if entry.ca else None)
    except ValueError:
        pin = None
    return {"host": entry.host, "address": entry.address, "port": entry.port, "scheme": entry.scheme,
            "tls": "leaf" if entry.pin else "ca" if entry.ca else None, "pin": pin}


class PluginHosts:
    """Each installed plugin with the hosts, the secret names and the LAN hosts its sealed spec names, unsealed again only when its `spec.json` changes. Names
    only: a spec never holds a value."""

    def __init__(self) -> None:
        self._seen: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def read(self, store: PolicyStore) -> list[dict[str, Any]]:
        names = store.names()
        rows = []
        with self._lock:
            for name in names:
                try:
                    stat = (store.root / name / "spec.json").stat()
                    stamp = (stat.st_mtime_ns, stat.st_size)
                except OSError:
                    stamp = None
                hit = self._seen.get(name)
                if stamp is None or hit is None or hit[0] != stamp:
                    spec = store.spec(name)
                    hit = (stamp or (-1, -1), {"name": name, "title": plugin_title(name), "hosts": list(spec.egress) if spec else [],
                                               "secrets": list(spec.secret_names) if spec else [], "lan": [_lan(entry) for entry in spec.lan] if spec else []})
                    if stamp is not None:
                        self._seen[name] = hit
                rows.append(hit[1])
            self._seen = {name: seen for name, seen in self._seen.items() if name in names}
        return rows


class FailureMemo:
    """What something slow or unreliable could not answer, remembered for `ttl` seconds: `make` returns `None` for a failure, which is then handed back
    without asking again. Any other answer is returned as it comes and never kept. `make` runs under the lock ON PURPOSE: a source that hangs holds the requests that arrive meanwhile for the
    wait its own timeout allows (three seconds for hostd) and they then read the failure, where without the lock each would make its own wait. Do not release it around the call."""

    def __init__(self, ttl: float) -> None:
        self._ttl = ttl
        self._failed_at: float | None = None
        self._lock = threading.Lock()

    def get(self, make: Callable[[], T | None]) -> T | None:
        with self._lock:
            if self._failed_at is not None and time.monotonic() - self._failed_at < self._ttl:
                return None
            value = make()
            self._failed_at = time.monotonic() if value is None else None
            return value


class Window:
    """One answer from the rooms broker or from hostd for a window of the day, kept for `ttl` seconds while it is the same window, and a failure to answer for `failure_ttl` (`FailureMemo`),
    so a dead source costs one wait in that time. `make` returns `None` for a failure; the key is what the answer is of (the window's start), so a new day asks again at once."""

    def __init__(self, ttl: float = WINDOW_TTL_S, failure_ttl: float = ROOMS_TTL_S) -> None:
        self._ttl = ttl
        self._failures = FailureMemo(failure_ttl)
        self._held: tuple[Any, float, Any] | None = None
        self._lock = threading.Lock()

    def get(self, key: Any, make: Callable[[], T | None]) -> T | None:
        with self._lock:
            held = self._held
        if held is not None and held[0] == key and time.monotonic() - held[1] < self._ttl:
            return held[2]
        value = self._failures.get(make)
        with self._lock:
            self._held = None if value is None else (key, time.monotonic(), value)
        return value


class Sources:
    def __init__(self) -> None:
        self.audit = AuditTail()
        self.plugins = PluginHosts()
        self.rooms = FailureMemo(ROOMS_TTL_S)
        self.egress = Window()
        self.forwards = Window()
