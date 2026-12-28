"""What the plugin applications need from outside: the plugin store, the rooms broker, the sentinel, the vault and the registry."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from core.plugins.domain.image import Image
from core.plugins.domain.secret import Secret
from core.workload.spec import RoomSpec

__all__ = ["Change", "Changes", "ClashError", "Connect", "ConflictError", "Consent", "FolderList", "FolderRefused", "Folders", "Grant", "Grants", "Health",
           "Held", "PluginHealth", "Read", "Reads", "Refusals", "Registry", "Room", "Rooms", "Runtimes", "Sentinel", "SettingsRefused", "SpaceRefused", "SpaceRoute", "Standing", "Staging", "StartRefusal", "Started", "StoreError", "Tickets", "Unavailable", "Vault", "VaultUnavailable"]


class StoreError(RuntimeError):
    """The store exists and cannot be read. Never an empty store: a spec that cannot be read admits nothing."""


class ConflictError(RuntimeError):
    """The plugin store's settings are not the ones the caller read: they were flipped or installed over since."""


class SettingsRefused(ValueError):  # noqa: N818
    """The plugin store refused these settings (a folder wider than declared, or read-write where folders are read-only).

    A `ValueError`; its message is the owner's sentence."""


class ClashError(ConflictError):
    """A first install would share what only one plugin may hold (a secret name, a plugin or room name).

    Raised under the store's write lock, so two installs cannot both pass. The message is the owner's sentence."""


class Unavailable(RuntimeError):  # noqa: N818
    """The rooms broker or the sentinel refused, or could not be asked. The message is a sentence for the owner."""


class VaultUnavailable(RuntimeError):  # noqa: N818
    """The vault could not be asked, for a check that must know: the plugin is refused, never let through on "I could not tell"."""


@dataclass(frozen=True)
class Started:
    """The broker's answer for a room it started, the only source of these facts: the image key, the tools the server
    listed at session open, and their pin. `summary` is the server's own one-line description."""

    room: str
    closure: str
    tools: tuple[Mapping[str, Any], ...]
    pin: str
    summary: str = ""


@dataclass(frozen=True)
class Held:
    """What the rooms broker answers for an image it now holds: for an npm package, the programs the closure holds (`bin`, by command name)."""

    bins: Mapping[str, str]


@dataclass(frozen=True)
class Room:
    """A live room of a plugin as the broker lists it: `busy` while a call of the plugin's is running in it."""

    id: str
    busy: bool


class Rooms(Protocol):
    """The console's door to the rooms broker."""

    def pull(self, image: Image) -> Held:
        """Have the broker hold the image: pulled by its digest, or built from its lock."""
    def progress(self, image: dict[str, Any]) -> dict[str, Any] | None: ...  # what the broker streamed for `image`, or None; never raises
    def package(self, url: str) -> bytes:
        """The tarball at `url` (https, one host, no redirects, at most 256 KiB), read by a broker room; the caller checks its hash.

        `Unavailable` when it could not be read."""

    def start(self, spec: RoomSpec, ticket: str, trace: str) -> Started:
        """Start `spec` on the sentinel's `ticket`, minted for the turn `trace`."""

    def stop(self, room: str) -> None: ...
    def of(self, plugin: str) -> tuple[Room, ...]:
        """The plugin's live rooms. `Unavailable` when the broker cannot be asked: not an empty answer."""

    def drop_image(self, key: str) -> bool:
        """Remove the image the broker holds under `key` (one it does not hold is fine): False when the broker kept it, having not made it itself."""
    def held(self) -> frozenset[str]:
        """The keys of the images the broker holds (`app/prepare.py`). `Unavailable` when it cannot be asked: not an empty answer."""


class Registry(Protocol):
    """The plugin registry's record of one server, read through the edge as the install's own principal."""

    def record(self, name: str) -> Mapping[str, Any] | None:
        """The registry's record for the exact `name`, decoded; `None` when it has none, `Unavailable` when unaskable or malformed."""


class Tickets(Protocol):
    """The sentinel's room-start ticket, asked for as the install's own principal and for a trace of its own."""

    def mint(self, spec: RoomSpec, trace: str) -> str: ...

    def release(self, trace: str) -> None:
        """End the principal's turn. Never raises."""


class Staging(Protocol):
    """Where the console writes the source an install room is admitted from while the room lists a server's tools (`adapters/pending.py`)."""

    def stage(self, name: str, raw: Mapping[str, Any]) -> None:
        """Write the entry `raw` as plugin `name`'s source. `ValueError` if it is not an entry of that name; `OSError` if it cannot be written."""

    def clear(self, name: str) -> None:
        """Remove it. Nothing staged is nothing to do."""


class Sentinel(Protocol):
    def reload(self) -> str:
        """Have the sentinel re-read the store: the empty string when it did, else the sentence saying why not. Never raises."""


@dataclass(frozen=True)
class PluginHealth:
    """What the sentinel says of one plugin it read: on, or off with the code that names why (`/healthz` `plugins[].code`) and its sentence."""

    on: bool
    code: str = ""
    reason: str = ""


class Health(Protocol):
    def plugins(self) -> Mapping[str, PluginHealth] | None:
        """The sentinel's account of each plugin of the store it loaded, or `None` when it could not be asked. Never raises."""


@dataclass(frozen=True)
class FolderList:
    """The folders a plugin may be given in a host directory: `path` listed, `root` the picker's floor; `truncated`,
    `pickable` (a start or Linux home is walked through, not given) and `home`."""

    path: str
    root: str
    folders: tuple[str, ...]
    truncated: bool
    pickable: bool
    home: bool


class FolderRefused(ValueError):  # noqa: N818
    """The broker will not give a plugin a folder there, in its own code and sentence (`mount_system`, `mount_outside_home`, ...)."""

    def __init__(self, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.code = code


class Folders(Protocol):
    def list(self, path: str) -> FolderList:
        """The folders in `path` (or the picker's start); `FolderRefused` where no plugin may be given a folder, `Unavailable` otherwise."""


@dataclass(frozen=True)
class StartRefusal:
    """The broker's last refusal to start a plugin: when (epoch ms), the policy's code and its sentence. A plugin whose starts keep failing is
    `resting` instead, with `until`, the epoch second its rest ends (the broker's wire says seconds), and its page offers Try now."""

    at_ms: int
    code: str
    sentence: str
    until: int | None = None


class Refusals(Protocol):
    def last(self, plugin: str) -> StartRefusal | None:
        """The broker's record of the plugin's last refused start since its last successful one, or `None` when it keeps none or could not be asked. Never raises."""


@dataclass(frozen=True)
class Change:
    """One thing the owner changed on a plugin, in the sentence the console wrote for its activity, and when (epoch milliseconds)."""

    at_ms: int
    says: str


class Changes(Protocol):
    def record(self, plugin: str, says: str) -> None:
        """Keep a line of the plugin's activity, stamped now. `StoreError` when it could not be kept."""

    def recent(self, plugin: str, limit: int) -> tuple[Change, ...]:
        """The plugin's newest lines first, at most `limit`."""


#: The runtimes the engine behind the rooms broker lists that a room may ask for, or `None` when it could not be asked. Never raises.
Runtimes = Callable[[], tuple[str, ...] | None]


class SpaceRefused(ValueError):  # noqa: N818
    """The space-only route would not take this source, and why, in a sentence for the owner."""


class SpaceRoute(Protocol):
    """The space-only route: a `checked:` space, or a package of a space and no server; nothing past the card applies."""

    def names(self) -> Collection[str]:
        """The spaces of the checked list. `StoreError` when the list cannot be read: not an empty answer."""

    def card(self, name: str) -> dict[str, Any]:
        """The install card for the checked space `name`. `SpaceRefused` when the name is taken, by an installed space or a plugin."""

    def keep(self, name: str, shown: Mapping[str, Any]) -> None:
        """Write the space `shown` is the card of, if the list and the name still make it: `SpaceRefused`, or `StoreError`, otherwise."""

    #: A package's space (`docs/specs/spaces.md`): `space.json` parsed closed, its card held at high tier (nobody reviewed it), written at the tap.
    def parse(self, raw: object) -> Any: ...
    def offered(self, space: Any, source: str) -> dict[str, Any]: ...
    def take(self, space: Any, source: str, shown: Mapping[str, Any]) -> None: ...


@dataclass(frozen=True)
class Standing:
    """Whether a tool may be read on a clock now: `on`, or off with `says`, the sentence for the owner."""

    on: bool
    says: str = ""


@dataclass(frozen=True)
class Read:
    """One unattended read: its structured content (or `{"text": ...}`), or `None` with `says`, and `outcome`
    (`refused`, `timed_out` or `failed`)."""

    data: Mapping[str, Any] | None
    says: str = ""
    outcome: str = ""


class Reads(Protocol):
    """A plugin's read tools, called on a clock for a space's watch rule; the sentinel decides each call as the
    `space-watch` job, whose scope admits only declared reads. `standing` is the first wall for "read only"."""

    def standing(self, plugin: str, tool: str) -> Standing:
        """Whether the tool may be read now: offered, sealed as a read, not labelled destructive, at Allow. Else off with
        the reason; never raises."""

    def read(self, plugin: str, tool: str, args: Mapping[str, Any], *, on_behalf: str) -> Read:
        """Call the tool once with `args`, rechecking `standing`, in a room for this call only; never raises (`Read(None, says)`)."""


class Vault(Protocol):
    """What hostd's vault keeps for plugins. A typed token is kept for a plugin's name and source (`origin`), so a
    same-named plugin from another source is another plugin."""

    def held(self, secrets: Sequence[Secret], plugin: str, origin: str) -> frozenset[str]:
        """The secret names the vault holds for `plugin` of `origin` (for the card's `held`); an unanswered one is left
        out as "not checked". Never raises, never returns a value."""

    def taken(self, secrets: Sequence[Secret], plugin: str, origin: str) -> frozenset[str]:
        """The typed tokens among `secrets` held for another plugin or none; `VaultUnavailable` when the vault cannot say.

        Never returns a value."""

    def kept(self, secrets: Sequence[Secret], plugin: str, origin: str) -> frozenset[str]:
        """The typed tokens among `secrets` held for exactly `plugin` of `origin`; empty when unanswered. Never raises or
        returns a value."""

    def forget(self, secrets: Sequence[Secret], plugin: str, origin: str) -> tuple[str, ...]:
        """Forget the typed tokens among `secrets` kept for exactly `plugin` of `origin`, answering their names, so a
        same-named plugin is never lent them. `VaultUnavailable` when unaskable."""

    def lapsed(self, secrets: Sequence[Secret]) -> frozenset[str]:
        """The `oauth` secrets not connected as the card showed (never, disconnected, below the floor or wider); empty when
        unanswered. Never raises."""

    def granted(self, secrets: Sequence[Secret]) -> frozenset[str] | None:
        """The scopes the held `oauth` secrets are granted together, or None (an unknown grant turns no tool off). Never raises."""

    def asked(self, secrets: Sequence[Secret]) -> frozenset[str] | None:
        """The scopes the held `oauth` sign-in asked for, or None when unknown, so a page never claims the owner chose a gap.

        Never raises."""


@dataclass(frozen=True)
class Consent:
    """A consent flow for an `oauth` secret: the link, or why not; `service` and `scopes` are the row it started for.

    `levels`, when the card offers them, instead of a link: the owner picks one on the card and the plugin's door starts that part (no link before a choice)."""

    name: str
    url: str = ""
    says: str = ""
    expires_in_s: int = 0
    service: str = ""
    scopes: tuple[str, ...] = ()
    levels: tuple[dict[str, Any], ...] = ()


class Connect(Protocol):
    def scopes(self, name: str) -> tuple[str, ...]:
        """What the consent named `name` asks the vendor for, and the flow asks for no other: empty for a name that has none."""

    def start(self, name: str, scopes: Sequence[str]) -> Consent:
        """Begin consent for `name`, returning a link only if it asks for exactly `scopes`; never raises (`says` explains)."""

    def levels(self, name: str, card: Sequence[str]) -> list[dict[str, Any]]:
        """The levels (`core.plugins.domain.levels.offered`) consent `name` offers `card`, narrowest first; none when there is no choice."""


@dataclass(frozen=True)
class Grant:
    """What withdrawing a consent does: `revokes` when it was the last holder of the grant, else `kept_for` still holds it."""

    connected: bool
    revokes: bool
    kept_for: tuple[str, ...] = ()


class Grants(Protocol):
    def plan(self, name: str) -> Grant:
        """What withdrawing the consent `name` would do, with nothing changed. `Unavailable` when hostd cannot say."""

    def withdraw(self, name: str) -> Grant:
        """Drop the consent's credential, revoking the grant only if no other consent on its account holds it."""
