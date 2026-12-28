"""Progress: long work stops being silent.

Libraries emit data, reporters decide formatting (`p.step(..., done=, total=)`). Sinks never raise.
Stdout is the answer and stderr the narration, so pipes keep working.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from core import runtime
from core.types import now_ms

__all__ = [
    "Step", "Reporter", "Sink",
    "null", "terminal", "db", "tee", "operation", "open_operations", "sweep_stale",
    "abandoned",
    "alive",
]

# How often a sink may render: a few updates a second is all a human can use.
_TERMINAL_MIN_INTERVAL_S = 0.1
_DB_MIN_INTERVAL_S = 0.5


@dataclass(frozen=True)
class Step:
    phase: str = ""
    message: str = ""
    done: int = 0
    total: int | None = None
    level: str = "info"          # info | warn | error
    ts: int = 0
    flush: bool = False          # bypass rate limits: first step, phase end, final step

    @property
    def fraction(self) -> float | None:
        if not self.total:
            return None
        return max(0.0, min(1.0, self.done / self.total))

    def render(self) -> str:
        head = f"{self.phase}: " if self.phase else ""
        if self.total:
            return f"{head}[{self.done}/{self.total}] {self.message}".rstrip()
        if self.done:
            return f"{head}[{self.done}] {self.message}".rstrip()
        return f"{head}{self.message}".rstrip()


Sink = Callable[[Step], None]


@dataclass
class _Shared:
    sink: Sink
    cancelled: bool = False


@dataclass
class Reporter:
    shared: _Shared
    name: str = ""
    total: int | None = None
    done: int = 0
    _started: bool = field(default=False, repr=False)

    @property
    def cancelled(self) -> bool:
        return self.shared.cancelled

    def step(self, message: str = "", *, done: int | None = None,
             total: int | None = None, level: str = "info") -> None:
        if total is not None:
            self.total = total
        self.done = self.done + 1 if done is None else done
        first, self._started = not self._started, True
        self._emit(message, level=level, flush=first)

    def phase(self, name: str, total: int | None = None) -> "Reporter":
        if self._started:
            self._emit("", flush=True)
        return Reporter(shared=self.shared, name=name, total=total)

    def _emit(self, message: str, *, level: str = "info", flush: bool = False) -> None:
        step = Step(phase=self.name, message=message, done=self.done, total=self.total,
                    level=level, ts=now_ms(), flush=flush)
        try:
            self.shared.sink(step)
        except Exception:  # a sink is decoration; it may not break the work
            pass

    def cancel(self) -> None:
        """Ask the work to stop. Cooperative — the library must check `.cancelled`."""
        self.shared.cancelled = True

    def done_now(self, message: str = "", *, level: str = "info") -> None:
        self._emit(message, level=level, flush=True)


def reporter(sink: Sink | None = None) -> Reporter:
    return Reporter(shared=_Shared(sink=sink or null()))


def null() -> Sink:
    def _sink(_step: Step) -> None:
        return None

    return _sink


def terminal(stream=None) -> Sink:
    """Narrate to a human: one rewritten line on a TTY, whole throttled lines elsewhere."""
    out = stream if stream is not None else sys.stderr
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    state = {"last": 0.0, "phase": None, "dirty": False}

    def _sink(step: Step) -> None:
        now = time.monotonic()
        new_phase = step.phase != state["phase"]
        if not step.flush and not new_phase and now - state["last"] < (
                _TERMINAL_MIN_INTERVAL_S if is_tty else 1.0):
            return

        if is_tty:
            # The close signal is no line: rendering it would redraw over the line it closes.
            if step.flush and step.message == "":
                if state["dirty"]:
                    out.write("\n")
                state["dirty"] = False
                with contextlib.suppress(Exception):
                    out.flush()
                state["last"] = now
                state["phase"] = step.phase
                return
            if new_phase and state["dirty"]:
                out.write("\n")
                state["dirty"] = False
            line = step.render()
            out.write("\r  " + line[:110].ljust(110))
            state["dirty"] = True
        else:
            line = step.render()
            if line:
                out.write("  " + line + "\n")

        with contextlib.suppress(Exception):
            out.flush()
        state["last"] = now
        state["phase"] = step.phase

    return _sink


def db(conn: sqlite3.Connection, operation_id: int) -> Sink:
    """Update one `operations` row in place for a browser; not `events`, which is append-only evidence.

    Throttled to twice a second, except flush steps, which always land.
    """
    state = {"last": 0.0}

    def _sink(step: Step) -> None:
        now = time.monotonic()
        if not step.flush and now - state["last"] < _DB_MIN_INTERVAL_S:
            return
        state["last"] = now
        conn.execute(
            "UPDATE operations SET phase = ?, message = ?, done = ?, total = ?, "
            "updated_ms = ? WHERE id = ?",
            (step.phase or None, step.message or None, step.done, step.total,
             step.ts or now_ms(), operation_id),
        )
        conn.commit()

    return _sink


def tee(*sinks: Sink) -> Sink:
    live = [s for s in sinks if s is not None]

    def _sink(step: Step) -> None:
        for one in live:
            try:
                one(step)
            except Exception:
                continue

    return _sink


@contextlib.contextmanager
def operation(conn: sqlite3.Connection, kind: str, label: str, *,
              trace_id: str | None = None, narrate: bool = True):
    """Run something long with a row saying so, closed in `finally`; a crash leaves it for `sweep_stale`."""
    env = None

    started = now_ms()
    cursor = conn.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, host_env, "
        "updated_ms, trace_id, writer) VALUES (?,?,?,?,?,?,?,?,?)",
        (kind, label, started, "running", os.getpid(), env, started, trace_id,
         runtime.service_role()),
    )
    conn.commit()
    operation_id = int(cursor.lastrowid)

    sinks = [db(conn, operation_id)]
    if narrate:
        sinks.insert(0, terminal())
    report = Reporter(shared=_Shared(sink=tee(*sinks)))
    report.operation_id = operation_id  # type: ignore[attr-defined]

    status, detail = "ok", None
    try:
        yield report
    except Exception as exc:
        status = "refused" if type(exc).__name__.endswith("Refused") else "failed"
        detail = json.dumps({"error": type(exc).__name__, "detail": str(exc)[:2000]})
        raise
    except BaseException as exc:          # Ctrl-C / SystemExit: not "ok", and still propagates
        status, detail = "failed", json.dumps({"error": type(exc).__name__})
        raise
    finally:
        conn.execute(
            "UPDATE operations SET ended_ms = ?, status = ?, updated_ms = ?, "
            "detail = COALESCE(?, detail) WHERE id = ?",
            (now_ms(), status, now_ms(), detail, operation_id),
        )
        conn.commit()


def open_operations(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM operations WHERE ended_ms IS NULL ORDER BY started_ms DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def recent(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM operations ORDER BY started_ms DESC LIMIT ?",
        (max(1, limit),)).fetchall()
    return [dict(r) for r in rows]


#: Roles before the service rename, so old rows still match today's `service_role()`.
_RETIRED_WRITER_ROLES = {"cell": "agent", "web": "console"}


def abandoned(row: Mapping[str, Any]) -> str | None:
    """Why nobody is still working on this open operations row, or None if somebody might be.

    A pid is no evidence when each service is a container's pid 1: a row with my role older than me is
    dead; another role's is not mine to judge. An unstamped row rests on its pid.
    """
    writer = row.get("writer")
    writer = _RETIRED_WRITER_ROLES.get(writer, writer)
    role = runtime.service_role()
    if writer and writer != role:
        return None
    started = int(row.get("started_ms") or 0)
    pid = row.get("pid")
    mine = writer == role if writer else pid == os.getpid()
    if mine and started and started < runtime.process_started_ms():
        return (f"opened by a previous {writer or 'process'} (pid {pid}) that ended before "
                f"this one started")
    if alive(pid):
        return None
    return f"pid {pid} exited without finishing it"


def alive(pid: int | None) -> bool:
    """Does this process still exist? Errs toward alive, so `abandoned()` never invents a failure."""
    if not pid:
        return True          # unknown owner: assume alive, never invent a failure
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True          # someone else's process — it exists, which is the question
    except (OSError, ValueError):
        return True


def _closed_detail(prior: str | None, why: str) -> str:
    ours = {"error": "process_gone", "detail": f"{why}; closed by the startup sweep"}
    return json.dumps({**ours, "prior": prior} if prior else ours)


def sweep_stale(conn: sqlite3.Connection) -> int:
    """Close operations whose process is gone as `failed`, never another service's or this process's own."""
    closed = 0
    for row in open_operations(conn):
        why = abandoned(row)
        if why is None:
            continue
        conn.execute(
            "UPDATE operations SET ended_ms = ?, status = 'failed', updated_ms = ?, "
            "detail = ? WHERE id = ?",
            (now_ms(), now_ms(), _closed_detail(row["detail"], why), row["id"]),
        )
        closed += 1
    if closed:
        conn.commit()
    return closed
