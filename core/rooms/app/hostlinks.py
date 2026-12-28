"""Looking at the host's folders before a room starts with them: the broker's own one-shot (`Broker.run_once`) on the busybox pinned in
`config/plugins/bases.json`, asked what is a link on the way to each folder (`domain/links.py` says what is asked, and why a path with no link
in it is its own real path). One look for all of a start's folders, and none for a start with none (or with nothing before a folder's last
name to look through)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from core.rooms.domain import links
from core.workload.spec import Refused, RoomSpec
from core.rooms.domain.record import Ran
from core.rooms.ports import EngineError

__all__ = ["HostLinks", "LOOK_TIMEOUT_S", "judge"]

#: A busybox that is held answers in well under a second; this bounds a look that hangs on a share that does not answer, twice at most (the
#: start's caller allows 180 seconds, and the room's own start still follows).
LOOK_TIMEOUT_S = 10.0
#: The longest word and its newline, with room to see a look that said more than it was asked.
WORD_BYTES = 8


def _unchecked(plugin: str, why: str) -> Refused:
    return Refused("mount_unchecked", f"{plugin}: OpenAssist could not look at the folders on this computer ({why}), so none is given")


def _through(folder: str, step: links.Step) -> str:
    return (f"{folder!r} is a link" if folder == step.path else f"{folder!r} goes through {step.path!r}, which is a link") + \
        ", and a link can lead anywhere on this computer; give the real folder, by its real path, not the link"


def judge(plugin: str, folders: Sequence[str], steps: Sequence[links.Step], ran: Ran) -> None:
    """`Refused` for a link on the way to a folder (`mount_link`), for a directory the rooms' uid owns and closed (`mount_closed`), for a folder
    that is not there (`mount_missing`), and for a look that did not exit 0 saying one of the five words for every step (`mount_unchecked`).
    A word `blind` passes: another uid owns the directory, so no room planted a link there."""
    said = ran.stdout.decode("utf-8", "replace").splitlines()
    if ran.exit_code != 0 or len(said) != len(steps) or any(word not in links.WORDS for word in said):
        raise _unchecked(plugin, f"the look ended with exit {ran.exit_code} and said {len(said)} of the {len(steps)} words it owed")
    for step, word in zip(steps, said, strict=True):
        if word == "link":
            folder = next((f for f in folders if f == step.path or f.startswith(step.path + "/")), step.path)
            raise Refused("mount_link", f"{plugin}: {_through(folder, step)}")
    for step, word in zip(steps, said, strict=True):
        if word == "own":
            folder = next((f for f in folders if f.startswith(step.dir + "/")), step.dir)
            raise Refused("mount_closed", f"{plugin}: {folder!r} goes through {step.dir!r}, a directory a room made and closed (nobody can search it), "
                                          "so a link in it cannot be seen; open it (chmod u+rx) or give another folder")
    for step, word in zip(steps, said, strict=True):
        if word == "none":
            raise Refused("mount_missing", f"{plugin}: {step.path!r} is not there, so no folder is given at it")


class HostLinks:
    """`run` is `Broker.run_once` and `pull` the engine's, for a busybox that is not held yet; `image` is the pinned busybox, none for a broker
    that was given none (and which then gives no folder, and admits no look at `check_own`)."""

    def __init__(self, run: Callable[[RoomSpec, float, int], Ran], pull: Callable[[str], object], image: str) -> None:
        self._run, self._pull, self.image = run, pull, image

    def __call__(self, plugin: str, folders: Sequence[str], within: Sequence[str] = ()) -> None:
        """Returns when no folder of `folders` is, or lies below, a link; `Refused` otherwise, and when the look cannot be had."""
        steps = links.plan(folders, within)
        if not steps:
            return
        if not self.image:
            raise _unchecked(plugin, "the broker was given no image to look with")
        try:
            ran = self._ask(links.probe(self.image, steps), WORD_BYTES * len(steps) + WORD_BYTES)
        except EngineError as exc:
            raise _unchecked(plugin, str(exc)) from None
        judge(plugin, folders, steps, ran)

    def _ask(self, spec: RoomSpec, limit: int) -> Ran:
        """A look that cannot start is asked again once after the pull of its image: a plugin whose image has a shell never needed the
        busybox, so nothing has pulled it. By digest a held image costs the registry a round trip, so it is pulled only after a failure."""
        try:
            return self._run(spec, LOOK_TIMEOUT_S, limit)
        except EngineError:
            self._pull(self.image)
            return self._run(spec, LOOK_TIMEOUT_S, limit)
