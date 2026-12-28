"""The `roomgate` volume: the busybox a shell-less image's gate runs under, and the one-shot that fills it.

Mounted read-only at `GATE_DIR`, only into a shell-less room with secret files. Named per busybox pin digest, so
a pin bump is a new volume. Its label (`GATE_LABEL`) says which pin made it, not that it is filled; a failed fill
leaves no binary (it is renamed in whole) and the room fails at exec, closed. The fill is the broker's one-shot,
the one spec `Policy.check_own` lets mount a volume.
"""

from __future__ import annotations

import re

from core.workload.spec import READ_WRITE, Mount, RoomSpec

__all__ = ["BUSYBOX", "FILL_COMMAND", "FILL_DIR", "GATE_DIR", "GATE_LABEL", "VOLUME_PREFIX", "fill", "is_fill", "volume"]

VOLUME_PREFIX = "roomgate-"
GATE_DIR = "/gate"
BUSYBOX = f"{GATE_DIR}/busybox"
#: On the volume: the pinned image its busybox was copied from, whole. A volume of the right name without it was not filled from this pin.
GATE_LABEL = "openassist.roomgate"
#: The fill's mount point: the busybox image's 1777 `/tmp`, whose mode an empty volume takes, so uid 65520 can write it.
FILL_DIR = "/tmp"
#: Copied under a unique name and renamed in, so no room reads a partial binary and two fills never collide.
FILL_COMMAND = ("sh", "-c", f't=$(mktemp {FILL_DIR}/.busybox.XXXXXX) && cp /bin/busybox "$t" && chmod 755 "$t" && mv -f "$t" {FILL_DIR}/busybox'
                ' || { rm -f "$t"; exit 1; }')
_DIGEST = re.compile(r"[0-9a-f]{64}")


def volume(image: str) -> str:
    """The busybox volume of `image`: `roomgate-` plus twelve hex of its pinned digest."""
    digest = image.rpartition("@sha256:")[2] if "@sha256:" in image else ""
    if not _DIGEST.fullmatch(digest):
        raise ValueError("a gate image is pinned by @sha256:<64 hex>")
    return VOLUME_PREFIX + digest[:12]


def fill(image: str) -> RoomSpec:
    """The one-shot that puts the busybox of `image` (pinned by digest) in its volume: no network, no environment."""
    return RoomSpec(image=image, command=FILL_COMMAND, mounts=(Mount(volume(image), FILL_DIR, READ_WRITE),))


def is_fill(spec: RoomSpec, image: str) -> bool:
    """Whether `spec` is `fill(image)` for the pinned busybox, the one own room that may mount a volume."""
    return (bool(image) and spec.image == image and spec.mounts == fill(image).mounts and spec.command == FILL_COMMAND
            and not spec.hosts and not spec.lan and not spec.env)
