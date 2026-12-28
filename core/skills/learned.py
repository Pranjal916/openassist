"""Accepting a learned skill: the one place a `skill` proposal becomes a registry skill.

`install` copies the staged draft in, registers it as `authored`, switches it on and pins exactly its bytes
(`grants`); the daily review still gates it. The draft is read once by handle (no links) and must hash to what the
proposal recorded and to the card's text as shown and sent back, so the installed bytes are the bytes the owner
read. The staging folder is on the console-only `documents` volume; older drafts on `state` are moved once (`adopt`).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3

from core.proposals import proposals as proposals_mod
from core.skills import bundled as bundled_mod
from core.skills import grants
from core.skills import learn as learn_mod
from core.skills import registry
from core.util import rootfd, shape

__all__ = ["NotInstallable", "install", "uninstall", "adopt", "shown_digest", "CHANGED"]

log = logging.getLogger(__name__)

#: Written on the documents volume when the one pass of `adopt` is done.
ADOPTED = ".legacy-drafts-adopted"


class NotInstallable(RuntimeError):
    """The draft cannot be added; the message says why, in words the owner reads."""


#: What `install` answers for a draft whose card showed other bytes than the ones it would add.
CHANGED = "This draft changed since you looked at it, so it was not added. Look at it again."


def shown_digest(text: str) -> str:
    """The digest of a draft's card text as the one `SKILL.md` of a bundle: what the card sends back with Add it (`inbox.item`'s `sha256`)."""
    return bundled_mod.digest_of({"SKILL.md": text.encode("utf-8")})


def install(conn: sqlite3.Connection, proposal: proposals_mod.Proposal, shown_sha256: str) -> registry.Skill:
    """Install the proposal's draft only if it is the bytes the card showed (`shown_sha256`); `NotInstallable` leaves nothing."""
    name, sha = str(proposal.payload.get("name") or ""), str(proposal.payload.get("sha256") or "")
    if proposal.kind != learn_mod.KIND or not registry.NAME_OK.match(name) or not sha:
        raise NotInstallable("This is not a skill draft, so there is nothing to add.")
    shown = proposal.payload.get("text")
    if not isinstance(shown, str) or not shown.strip():
        raise NotInstallable("This draft has no text to show you, so it cannot be added. Dismiss it; a fresh one is proposed if the task keeps repeating.")
    if shown_digest(shown) != shown_sha256 or shown_sha256 != sha:
        raise NotInstallable(CHANGED)
    if registry.is_reserved(name):
        raise NotInstallable("A built-in skill already has this name.")
    try:
        files = rootfd.read_folder(proposals_mod.proposals_dir(), (learn_mod.JOB, name))
    except OSError:
        raise NotInstallable("The draft is gone from disk, so it cannot be added. Dismiss it.") from None
    if bundled_mod.digest_of(files) != sha:
        raise NotInstallable("The draft changed after it was proposed, so it was not added. Dismiss it; a fresh one is proposed if the task keeps repeating.")
    folder = registry.root()
    shape.ensure_folder(folder)
    try:
        with rootfd.opened(folder) as fd:
            if fd is None:
                raise OSError("the skills folder is not a plain folder")
            rootfd.make(fd, name)
            added: str | None = None
            try:
                rootfd.fill(fd, name, files)
                skill = registry.register(conn, registry.read_skill(folder / name, source="authored"), installed_by="owner",
                                          source_ref=learn_mod.JOB, origin_note="learned from a task you repeat")
                added = skill.bundle_sha256
                registry.record_review(conn, skill, files)
                registry.set_enabled(conn, added, True)
                grants.accept(name, added, owner=grants.AUTHORED, loads=True)
                skill = registry.get(conn, skill.bundle_sha256) or skill
            except (OSError, ValueError, sqlite3.Error):
                if added is not None:
                    with contextlib.suppress(OSError, ValueError):
                        grants.withdraw(name, added)
                    with contextlib.suppress(sqlite3.Error):
                        registry.unregister(conn, added)
                rootfd.remove(fd, name)
                raise
    except FileExistsError:
        raise NotInstallable("A skill with this name is already installed.") from None
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise NotInstallable(f"The skill could not be added ({type(exc).__name__}).") from None
    return skill


def uninstall(conn: sqlite3.Connection, skill: registry.Skill) -> None:
    """Take back an `install` whose decision could not be recorded (the proposal was dismissed in between): the grant, the registry row and the folder it was copied to."""
    with contextlib.suppress(OSError):
        grants.withdraw(skill.name, skill.bundle_sha256)
    registry.unregister(conn, skill.bundle_sha256)
    with contextlib.suppress(OSError), rootfd.opened(registry.root()) as fd:
        if fd is not None:
            rootfd.remove(fd, skill.name)


def adopt(conn: sqlite3.Connection) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """`(moved, left)`: drafts staged on the agent-writable `state` before the `documents` volume, copied over once.

    Only drafts a pending proposal names, read by handle and matching its `sha256`; anything else is `left`, nothing
    is deleted. Once is a marker (`.legacy-drafts-adopted`), so later agent-planted drafts never cross. Without a
    volume there is nothing to move."""
    legacy, root = proposals_mod.legacy_proposals_dir(), proposals_mod.proposals_dir()
    marker = root.parent / ADOPTED
    if legacy == root or os.path.lexists(marker):
        return (), ()
    try:
        pending = proposals_mod.pending(conn, limit=1000)
    except sqlite3.Error:
        return (), ()
    moved: list[str] = []
    left: list[str] = []
    for proposal in pending:
        name, sha = str(proposal.payload.get("name") or ""), str(proposal.payload.get("sha256") or "")
        if proposal.kind != learn_mod.KIND or not registry.NAME_OK.match(name) or not sha:
            continue
        try:
            files = rootfd.read_folder(legacy, (learn_mod.JOB, name))
            if bundled_mod.digest_of(files) != sha:
                raise OSError("it is no longer the draft its proposal names")
            learn_mod.stage_new(name, files)
        except (OSError, ValueError):
            left.append(name)
        else:
            moved.append(name)
    try:
        shape.ensure_folder(marker.parent)
        with rootfd.opened(marker.parent) as fd:
            if fd is None:
                raise OSError(f"{marker.parent} is not a plain folder")
            out = rootfd.open_file(fd, [ADOPTED], os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(out, "w", encoding="utf-8") as handle:
                json.dump({"moved": moved, "left": left}, handle)
    except OSError as exc:
        log.warning("skill drafts: the marker that says the move is done could not be written (%s); the next start looks again", exc)
    return tuple(moved), tuple(left)
