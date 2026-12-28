"""A link on the way to a folder, found on the host before a room starts with it.

`mounts.py` judges spelling; a room given a folder can plant a link in it, and the engine binds wherever a link
points. So a start with folders first has the engine look: a broker one-shot on the pinned busybox, no network,
read-only root, the room's uid, with each directory on the way bound read-only at `/probe/<i>`, printing one word
per name. A folder is given only when no name on its way is a link (`[ -L ]`, never followed), so its spelling is
its real path; an owner's own link is refused too (give the real folder).

Words: `ok`, `link`, `none` (not there), `own` (an unsearchable directory our uid owns: refused, since a room could
`chmod 0` over a planted link) and `blind` (another uid's, where no room could plant). On Desktop everything looks
ours, so unsearchable is always `own`. Anything malformed gives no folder (`app/hostlinks.py`).

Not covered: a Linux path's first name, a Desktop home and above it, a link made between look and bind, and a
security module that blinds every directory.
"""

from __future__ import annotations

import posixpath
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from core.workload.spec import READ_ONLY, Mount, RoomSpec

__all__ = ["COMMAND", "PROBE_DIR", "SCRIPT", "WORDS", "Step", "is_probe", "plan", "probe"]

#: Where the look has the directories on the way, one each, as `/probe/0`, `/probe/1`: the busybox image's own tree has nothing there.
PROBE_DIR = "/probe"
#: The look's script over `"$@"`: `link` for any link, `ok` if present, else `none`, `own` or `blind` by search and owner.
SCRIPT = ('for p; do d=${p%/*}; if [ -L "$p" ]; then echo link; elif [ -e "$p" ]; then echo ok; '
          'elif [ -x "$d" ]; then echo none; elif [ -O "$d" ]; then echo own; else echo blind; fi; done')
COMMAND = ("sh", "-c", SCRIPT, "probe")
WORDS = ("ok", "link", "none", "own", "blind")


@dataclass(frozen=True)
class Step:
    """One name on the way to a folder, and the directory (as the folder spells it) whose entry it is."""

    dir: str
    name: str

    @property
    def path(self) -> str:
        return posixpath.join(self.dir, self.name)


def _names(path: str) -> list[str]:
    return [name for name in posixpath.normpath(path).split("/") if name]


def plan(folders: Iterable[str], within: Sequence[str] = ()) -> tuple[Step, ...]:
    """The names to look at for `folders`, each once: from a path's second name, or from below the home in `within`."""
    first = min((len(_names(home)) for home in within), default=1)
    found = {Step("/" + "/".join(names[:at]), names[at]) for names in map(_names, folders) for at in range(first, len(names))}
    return tuple(sorted(found, key=lambda step: (step.dir, step.name)))


def probe(image: str, steps: Sequence[Step]) -> RoomSpec:
    """The one-shot that tells, for each step, what it is: each directory once, bound read-only at `/probe/<i>`."""
    dirs = sorted({step.dir for step in steps})
    where = {name: f"{PROBE_DIR}/{at}" for at, name in enumerate(dirs)}
    return RoomSpec(image=image, command=(*COMMAND, *(f"{where[step.dir]}/{step.name}" for step in steps)),
                    mounts=tuple(Mount(name, where[name], READ_ONLY) for name in dirs))


def _is_directory(src: str) -> bool:
    return src.startswith("/") and src != "/" and posixpath.normpath(src) == src


def is_probe(spec: RoomSpec, image: str) -> bool:
    """Whether `spec` is exactly `probe(image, steps)` for some steps, rebuilt from its mounts and paths, so any extra
    mount, non-directory, script, mode, host, environment or runtime makes another spec. No `image`, no look."""
    asked = spec.command[len(COMMAND):]
    if not image or spec.image != image or spec.command[:len(COMMAND)] != COMMAND or not asked:
        return False
    steps = []
    for path in asked:
        head, _, name = path.rpartition("/")
        at = head.removeprefix(PROBE_DIR + "/")
        if at == head or not at.isdecimal() or int(at) >= len(spec.mounts) or name in ("", ".", ".."):
            return False
        steps.append(Step(spec.mounts[int(at)].src, name))
    return all(_is_directory(m.src) for m in spec.mounts) and spec == probe(image, steps)
