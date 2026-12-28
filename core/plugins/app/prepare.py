"""An installed plugin whose image is gone is made ready again, by the same `Rooms.pull` an install uses.

An image can go while its plugin stays (another install, an engine prune), and every start is then refused.
`Prepare.check` asks the broker which images it holds and pulls or builds the missing ones by their pins; it
runs at start, on a clock, and when a plugin's page opens.

State is in this process only: `preparing` (claimed before the pull starts, so the page says it) or `failed`
with what to do; any error ends in `failed`. Failures back off (`BACKOFF_S`: 10 min, 30 min, then 2 h), and a
page read within `RECENT_S` asks nothing; the owner's Try again (`force`) resets it. A build yielding another
image than the accepted one is said, never adopted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import logging
import threading
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass

from core.plugins.domain.image import Image
from core.plugins.domain.imagekey import image_key
from core.plugins.ports import Rooms, StoreError, Unavailable
from core.types import plugin_title

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

__all__ = ["BACKOFF_S", "FAILED", "GLANCE_S", "PREPARING", "RECENT_S", "Prepare", "Preparing"]

log = logging.getLogger(__name__)

PREPARING, FAILED = "preparing", "failed"
#: How long a plugin that failed waits before it is tried again: after its first failure, its second, and every one after.
BACKOFF_S = (600.0, 1800.0, 7200.0)
#: A page read this soon after the last check of a plugin asks the broker nothing.
RECENT_S = 5.0
#: How long a page read waits on its check (`glance`): the broker lists its images by reading each from the engine, which a busy engine takes seconds over.
GLANCE_S = 0.1


@dataclass(frozen=True)
class Preparing:
    """What a plugin's page says of its image: `preparing`, or `failed` with the sentence for the owner."""

    state: str
    says: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"state": self.state, **({"says": self.says} if self.says else {})}


def _failed(title: str, why: str) -> str:
    return (f"{title} could not be made ready again: {why}. Check that this computer is online and press Try again. "
            f"If it still fails, remove {title} and add it again.")


Spawn = Callable[[Callable[[], None]], None]


def _thread(name: str) -> Spawn:
    return lambda job: threading.Thread(target=job, name=f"prepare-{name}", daemon=True).start()


def _inline(job: Callable[[], None]) -> None:
    job()


class Prepare:
    def __init__(self, store: PolicyStore | Callable[[], PolicyStore], rooms: Rooms, clock: Callable[[], float] = time.monotonic) -> None:
        """`store` may be a factory, read at each check: the console's plugin store is where the environment says at that moment."""
        self._store_of = store if callable(store) else (lambda: store)
        self._rooms, self._clock = rooms, clock
        self._lock = threading.Lock()
        self._states: dict[str, Preparing] = {}
        #: name -> (failures in a row, when it may be tried again)
        self._failures: dict[str, tuple[int, float]] = {}
        self._checked: dict[str, float] = {}

    def state(self, name: str) -> Preparing | None:
        with self._lock:
            return self._states.get(name)

    def check(self, names: Iterable[str] | None = None) -> None:
        """Pull again the missing image of each plugin of `names` (all when None), except those backing off; an unaskable
        broker changes nothing."""
        held = self._held()
        if held is None:
            return
        every = names is None
        names = list(names if names is not None else self._store_of().names())
        if every:
            with self._lock:                                            # a plugin that went keeps no failure of an image it no longer has
                for gone in set(self._states) - set(names):
                    self._states.pop(gone, None)
                    self._failures.pop(gone, None)
        for name in names:
            self._consider(name, held, force=False, run=_inline)

    def kick(self, name: str, *, force: bool = False, spawn: Spawn | None = None) -> None:
        """Check one plugin for a page; a missing image is claimed `preparing` before its pull starts on `spawn`.

        Without `force`, nothing within `RECENT_S` and nothing backing off; `force` asks at once and resets the backoff."""
        now = self._clock()
        with self._lock:
            if not force and now - self._checked.get(name, float("-inf")) < RECENT_S:
                return
            self._checked[name] = now
            if force:
                self._failures.pop(name, None)
        held = self._held()
        if held is not None:
            self._consider(name, held, force=force, run=spawn or _thread(name))

    def glance(self, name: str) -> None:
        """`kick` for a page read, on its own thread: the page waits `GLANCE_S` at most, and a check still running says `preparing` at the page's next read."""
        checking = threading.Thread(target=self.kick, args=(name,), name=f"glance-{name}", daemon=True)
        checking.start()
        checking.join(GLANCE_S)

    def _held(self) -> Collection[str] | None:
        try:
            return self._rooms.held()
        except Exception:                                               # noqa: BLE001 -- any way the broker could not answer is "ask again later"
            log.info("plugins: the rooms broker could not be asked which images it holds; the next check asks again")
            return None

    def _consider(self, name: str, held: Collection[str], *, force: bool, run: Spawn) -> None:
        try:
            plugin = self._store_of().read(name)
        except StoreError:
            return
        key = image_key(plugin.spec) if plugin is not None else None
        if plugin is None or plugin.spec.image is None or key is None or key in held:
            self._ok(name)                                              # no image to make ready (or it is held): a failure from before no longer applies
            return
        image = plugin.spec.image
        with self._lock:
            now = self._states.get(name)
            if now is not None and now.state == PREPARING:
                return
            if not force and now is not None and now.state == FAILED and self._clock() < self._failures.get(name, (0, 0.0))[1]:
                return
            self._states[name] = Preparing(PREPARING)
        try:
            run(lambda: self._pull(name, image, key))
        except Exception as exc:                                        # noqa: BLE001 -- a thread that would not start is a failure like any other
            self._fail(name, f"it could not be started ({type(exc).__name__})")

    def _pull(self, name: str, image: Image, key: str) -> None:
        try:
            self._rooms.pull(image)
            again = self._rooms.held()
        except Unavailable as exc:
            self._fail(name, str(exc).rstrip("."))
            return
        except Exception as exc:                                        # noqa: BLE001 -- never left `preparing`: whatever failed, the page says so
            log.warning("plugins: making the image of %s ready again failed", name, exc_info=True)
            self._fail(name, f"something went wrong while getting it ({type(exc).__name__})")
            return
        if key in again:
            self._ok(name)
        else:
            self._fail(name, "it came out different from the version you accepted")

    def _ok(self, name: str) -> None:
        with self._lock:
            self._states.pop(name, None)
            self._failures.pop(name, None)

    def _fail(self, name: str, why: str) -> None:
        with self._lock:
            count = self._failures.get(name, (0, 0.0))[0] + 1
            self._failures[name] = (count, self._clock() + BACKOFF_S[min(count, len(BACKOFF_S)) - 1])
            self._states[name] = Preparing(FAILED, _failed(plugin_title(name), why))
