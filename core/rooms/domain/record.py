"""What the audit log keeps of a room, and what the engine says of its container."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["EngineState", "Ran", "Refusal", "RoomRecord", "state_of"]


@dataclass(frozen=True)
class EngineState:
    #: The engine's word: created, running, exited, dead.
    status: str
    exit_code: int | None


@dataclass(frozen=True)
class Ran:
    """What a one-shot room of the broker's own left: its exit code, its stdout cut at the caller's limit, and its stderr's tail."""

    exit_code: int
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True)
class RoomRecord:
    """One audit row: written at start, completed at stop."""

    room: str
    digest: str
    image: str
    #: Each mount as `src:dst:mode`.
    mounts: tuple[str, ...]
    network: str | None
    #: What the room could reach: the names its smokescreen listed. Empty is no network.
    hosts: tuple[str, ...]
    started: float
    stopped: float | None = None
    exit_code: int | None = None
    #: The names of the secrets the room was asked to be handed, never their values.
    secrets: tuple[str, ...] = ()
    #: The plugin the room runs for, and the trace of the turn whose start ticket bought it: the sentinel bound the ticket to
    #: that trace and hostd spent it for this start, so what is here is the ticket's, never the caller's say.
    plugin: str = ""
    trace: str = ""
    #: The runtime the room was started under, by the name the engine was given.
    runtime: str = "runc"
    #: Each host of the owner's own network the room was allowed to reach, as `lan.Lan.line` says it: the name, the address and port it was pinned to
    #: and how it is spoken to. A room that had none, and a file from before the column, have none.
    lan: tuple[str, ...] = ()


@dataclass(frozen=True)
class Refusal:
    """Why a plugin's last start was refused: when (the broker's clock), the policy's code and its sentence. The sentence is the owner's to
    read, so it carries the folder the owner gave and nothing a secret could be in."""

    plugin: str
    at: float
    code: str
    sentence: str


def state_of(record: RoomRecord, engine: EngineState | None) -> str:
    """`stopped` once the broker removed it, else the engine's word, `gone` if the engine lost it."""
    if record.stopped is not None:
        return "stopped"
    return engine.status if engine is not None else "gone"
