"""Which run a log line belongs to.

Small on purpose: timestamps are stamped at the stream, which catches `print()` and library output too. What
lives here is the trace: a `ContextVar` that `logstamp` reads, so every writer (ours, uvicorn's, any other)
gets the run's id and a log line can be joined to the events table.

A `ContextVar`, not a global: a run's work crosses threads and async tasks, and a global would bleed one run's
id into a concurrent run's lines; a wrong join looks like an answer. A `ContextVar` is copied into each task
at creation and restored on exit, so the binding follows the work.
"""
from __future__ import annotations

import contextlib
from contextvars import ContextVar
from typing import Iterator

__all__ = ["bound_trace", "bind", "current_trace", "tag"]

#: The run this thread of work belongs to, or "" outside a run.
_TRACE: ContextVar[str] = ContextVar("openassist_trace_id", default="")

#: How many characters of the trace go into a log line: unique enough for one instance and short. A handle for
#: `grep`; the full id is in the events table.
TAG_CHARS = 12


def current_trace() -> str:
    return _TRACE.get()


def bind(trace_id: str) -> object:
    """Bind a trace to this context. Returns the token needed to restore it.

    A caller that binds without restoring leaks the id into whatever runs next on that task. Prefer
    `bound_trace`.
    """
    return _TRACE.set(trace_id or "")


@contextlib.contextmanager
def bound_trace(trace_id: str) -> Iterator[None]:
    """Every log line written inside this block carries `trace_id`."""
    token = _TRACE.set(trace_id or "")
    try:
        yield
    finally:
        _TRACE.reset(token)


def tag() -> str:
    """The bracketed handle for a log line, or "" when there is no run.

    Empty rather than a placeholder outside a run. Runs on every stamped write, so it stays a plain, cheap
    function.
    """
    trace = _TRACE.get()
    return f"[{trace[:TAG_CHARS]}] " if trace else ""
