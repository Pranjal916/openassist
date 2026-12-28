"""The `Sandbox` declaration: what `bash` asks of wherever it runs.

`BoxKind` is the closed set of kinds a scheduled job's `box` may name (`core.jobs.scheduler.schedule`).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, runtime_checkable

from core.sandbox.runner.unpack import Unpacked

__all__ = ["BoxKind", "OnOutput", "Sandbox", "SandboxResult", "Unpacked"]

#: A live snapshot of a running command: its last bytes, and how many bytes and lines it has printed in all.
OnOutput = Callable[[bytes, int, int], None]


class BoxKind(str, enum.Enum):
    SESSION = "session"
    READER = "reader"
    WEB = "web"
    MCP = "mcp"
    JOB = "job"


@dataclass(frozen=True)
class SandboxResult:
    exit: int | None
    #: Already decoded text: the caller reads text, never bytes.
    output: str
    status: str  # "ok" | "timeout" | "exception" | "runner_unavailable" | "refused"
    #: The refusal code on `refused`, the failure text on `exception`; empty otherwise.
    reason: str = ""
    #: The ticket nonce the outcome report is spent against; empty on a refusal.
    nonce: str = ""
    #: Whether the command ran inside a real isolation boundary; stated on every result, never True for
    #: compose.
    isolated: bool = False
    #: The box that ran the command; no driver sets it now, and it stays so that a recorded `tool_outputs.box` (migration 099) reads back.
    box: str | None = None


@runtime_checkable
class Sandbox(Protocol):
    name: str

    def run(self, command: str, *, cwd: str | Path, timeout_s: float, trace_id: str,
            ticket: str = "", on_output: OnOutput | None = None) -> SandboxResult:
        """One already-authorised command. `on_output(tail, total_bytes, total_lines)`, given, is handed a snapshot of the last
        4 KiB the command printed at most twice a second while it runs (`core.sandbox.runner.protocol.Snapshots`); the result is the same."""
        ...

    def boot_id(self, *, refresh: bool = False, trace_id: str = "") -> str:
        """The executor's own boot id, which a ticket binds to; empty if unreachable.
        `trace_id` names the turn asking; the compose driver ignores it."""
        ...

    def cancel(self, trace_id: str) -> int:
        """Kill every command this run has going and answer how many it took (0 when there were none, or nowhere to ask). A Stop
        reaches a command in flight through here; it never raises."""
        ...

    def put(self, path: str | Path, data: bytes, *, trace_id: str = "", offset: int = 0, drop: bool = False) -> str:
        """Write one piece of a `fetch_source` download into a workspace `sources/` folder: `offset` 0 starts
        the file, any other appends at its end; `drop` removes it. Runs nothing. "" when done, else why; never
        raises."""
        ...

    def unpack(self, path: str | Path, *, trace_id: str = "", name: str = "", keep: bool = False) -> Unpacked:
        """Unpack the repo or npm tarball `fetch_source` wrote at `path` (in a `sources/` folder) into a new folder beside that `sources/`
        (`name`, else the archive's top folder; `keep` leaves the archive), on the disk the shell runs on, link-safe (`core.sandbox.runner.unpack`). It runs nothing and never raises; a failure says why in `error`."""
        ...
