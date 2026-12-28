"""The files and variables a room starts with: its secrets laid out, and behind the gate volume when its image has no shell (`domain/gate.py`)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from core.workload.layout import Delivery, Place, render

__all__ = ["deliver"]


def deliver(layout: Sequence[Place], secrets: Mapping[str, str], env: Mapping[str, str], shell: bool | None,
            *, trust: Callable[[Delivery], Delivery] = lambda delivery: delivery) -> Delivery:
    """`render`'s delivery, with `trust` (the pinned certificate's file, which the broker adds) applied to it, and then started under the busybox of the gate volume when
    there are files for the gate to wait on and the broker found no `/bin/sh` in the image (`shell` is `SqliteJournal.has_shell`: `None` for an image it never looked in, which is
    not gated). The gate is decided last, because a trust file alone is a file the gate waits on. The broker's start and the journey's room call this one."""
    delivery = trust(render(layout, secrets, env))
    return replace(delivery, busybox=True) if delivery.files and shell is False else delivery
