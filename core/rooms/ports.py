"""What the broker's use cases need from outside: the container engine, the bridge, the plugin store and the vault."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from core.workload.layout import NOTHING, Delivery, Place
from core.rooms.domain.mounts import Grant, Places
from core.rooms.domain.record import EngineState
from core.workload.spec import RoomSpec

__all__ = ["Accepted", "Bridge", "BridgeFailed", "BridgeRoom", "Built", "Checked", "Engine", "EngineError", "Handover", "ImageEngine", 
           "NoSuchRoomError", "Plugins", "SecretsUnavailable", "Vault"]


class EngineError(Exception):
    """The engine could not do what was asked; the message is its own."""


class NoSuchRoomError(LookupError):
    """No live room has this id."""


class SecretsUnavailable(Exception):  # noqa: N818
    """The vault could not be asked, or failed. A refusal is `Refused`, not this."""


@dataclass(frozen=True)
class Handover:
    """hostd's answer to a start it re-derived: values of exactly the spec's secrets, the tools the accepted spec offers
    (calls are held to them), and the secrets' layout (none: raw files at `/run/secrets/<name>`)."""

    secrets: Mapping[str, str]
    tools: tuple[str, ...]
    layout: tuple[Place, ...] = ()


class Vault(Protocol):
    def hand_over(self, room: str, spec: RoomSpec, ticket: str, trace: str) -> Handover:
        """Asked at every start: hostd spends the sentinel's `ticket` (on `trace` and the spec digest), re-derives the room
        and answers only if it matches. `Refused` when it says no, `SecretsUnavailable` when it cannot say."""
        ...


@dataclass(frozen=True)
class Accepted:
    """An accepted plugin: its spec digest (the start's `workload`), its tools pin, and its image key (`openassist-image:<key>`)."""

    workload: str
    pin: str
    image: str
    #: The files the spec declares, each beside the owner's setting for its path, read in the same start as the rest.
    files: tuple[Grant, ...] = ()
    #: Where the spec lays its secrets out in the room, which no folder may cover.
    secret_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Checked:
    """A checked plugin's install room: the source digest, its command and environment, and the pinned image (an `oci`
    digest's hex, or for `pypi` the journal's `request`)."""

    workload: str
    command: tuple[str, ...]
    env: Mapping[str, str]
    key: str = ""
    request: str = ""


class Plugins(Protocol):
    def accepted(self, plugin: str) -> Accepted | None:
        """None when the store has no such plugin, or has one that is off (a file missing, torn or off its hash) or not intact."""
        ...

    def checked(self, plugin: str) -> Checked | None:
        """None when the list does not hold the plugin, or cannot be read."""
        ...

    def folders(self) -> Mapping[str, tuple[str, ...]]:
        """Every plugin that is on, and the host folders its settings give its declared files: what a new room's folders may not hold."""
        ...


class BridgeFailed(Exception):  # noqa: N818
    """The bridge refused or the session ended; `code` is the bridge's, or `unavailable`."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


class BridgeRoom(Protocol):
    #: The tools the server listed at session open, and their sha256 (`toolspin`'s encoding).
    tools: list[dict[str, Any]]
    pin: str
    #: What the server said it is for when it initialised (`instructions`, which the bridge cuts): the plugin's own words, untrusted, empty when it said none.
    instructions: str

    def call(self, tool: str, arguments: dict[str, Any], *, deadline_s: float, max_bytes: int | None = None) -> dict[str, Any]:
        """The result as the server sent it. `BridgeFailed` ends the session unless its code is `bad_request` or `server_error`."""
        ...

    def close(self) -> None:
        """End the session and free the bridge's slot for it."""
        ...


class Bridge(Protocol):
    #: How many rooms the bridge serves at once.
    capacity: int

    def open(self, room: str, stream_fd: int, *, deadline_s: float, max_bytes: int | None = None) -> BridgeRoom:
        """Run `initialize` and `tools/list` on the room's stream; the descriptor stays the caller's."""
        ...


class Engine(Protocol):
    def start(self, room: str, spec: RoomSpec, delivery: Delivery = NOTHING) -> None:
        """Create and start the room (and its network and smokescreen when it names hosts) with its rendered `delivery`.

        With an egress log, smokescreen's log is followed before the room exists, or the start is refused. Nothing is
        left on failure; no error carries a value."""
        ...

    def attach(self, room: str) -> int:
        """A descriptor of the running room's stdin and output (the engine's attach stream), the caller's to close."""
        ...

    def state(self, room: str) -> EngineState | None:
        """None when the engine has no container for the room."""
        ...

    def memory(self, room: str) -> int | None:
        """The room's memory without page cache, or None; a read only."""
        ...

    def remove(self, room: str) -> int | None:
        """Stop and remove the container, then stop its smokescreen gently, drain its log to the egress log, and remove it
        and the network; the exit code or None. Safe to repeat."""
        ...

    def held(self) -> set[str]:
        """Every room id the engine holds a container or a network for, found by label."""
        ...

    def wait(self, room: str, timeout_s: float) -> int | None:
        """The room's exit code once it has exited; None if it has not within `timeout_s`."""
        ...

    def logs(self, room: str, limit: int) -> tuple[bytes, bytes]:
        """At most `limit` bytes of the room's stdout, and the tail of its stderr."""
        ...

    def places(self) -> Places:
        """The engine's own host places, and on Desktop the home a folder must be inside; `Refused` where Desktop does not say."""
        ...

    def pull(self, reference: str) -> Built:
        """`repository@sha256:...` into the engine's store, which verifies it against the digest. `EngineError` when it cannot."""
        ...

    def holds(self, reference: str) -> bool:
        """Whether the engine holds an image under this exact reference, `openassist-image:<key>`: the tag the broker put there."""
        ...

    def reachable(self) -> bool: ...

    def log_begins(self, room: str) -> bool:
        """Whether the proxy log still starts with smokescreen's first line (nothing rotated away); True with no proxy,
        False when unknown."""
        ...

    def on_unwitnessed(self, handler: Callable[[str], None]) -> None:
        """Register `handler(room)` for a live room's lost proxy log; without a handler the engine removes the room itself."""
        ...

    def runtimes(self) -> frozenset[str]:
        """The runtimes the engine lists (`docker info`'s `Runtimes`); `EngineError` when it cannot answer."""
        ...


@dataclass(frozen=True)
class Built:
    """An engine image: id, architecture, the broker's tag key, and for a build its base and lock sha256."""

    id: str
    arch: str
    key: str = ""
    base: str = ""
    lock: str = ""


class ImageEngine(Protocol):
    """The engine's half that pulls, builds and removes images. Every image the broker holds carries a tag `openassist-image:<key>`."""

    def pull(self, reference: str, progress: Callable[[Mapping[str, Any]], None] | None = None) -> Built:
        """`repository@sha256:...`, which the engine verifies against the digest. `progress` is handed each event the engine streams (a layer's bytes)."""
        ...

    def build(self, context: bytes, args: Mapping[str, str], labels: Mapping[str, str],
              progress: Callable[[Mapping[str, Any]], None] | None = None) -> Built:
        """Build the tar `context` with no cache on the native architecture; `progress` gets each streamed event."""
        ...

    def closure(self, image: str, path: str) -> Generator[bytes, None, None]:
        """The tar of `path` in `image`, streamed from a container made and never started; it is removed at the end."""
        ...

    def tag(self, image: str, key: str) -> None: ...

    def has_shell(self, image: str) -> bool:
        """Whether the image has an executable `/bin/sh`, checked in a never-started container; `EngineError` if unknown."""
        ...

    def images(self) -> list[Built]:
        """Every image that carries a tag of the broker's, one entry per key."""
        ...

    def remove_image(self, reference: str) -> bool:
        """Untag the image and remove it unless the owner tagged it too; False when absent."""
        ...
