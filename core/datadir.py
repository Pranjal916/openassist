"""One place that knows how a path under the data directory is resolved.

The rule (`core/profile.py`): a named variable wins (`OPENASSIST_AUDIT_DIR`), and an explicit
`OPENASSIST_DATA_DIR` re-derives everything under it. Resolvers with their own `./data/...` fallback
once broke the second half silently, so the rule lives in a function. This module imports nothing
from `core`: the migration runner loads before a profile is resolved. `default_data_dir()` is the one
definition of the unnamed default, which `core.profile` calls rather than copies.
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["derived", "data_root", "skills_dir", "documents_dir", "DEFAULT_DATA_DIR", "default_data_dir",
           "checkout_root", "dev_root", "shipped_root", "SHIPPED", "packaged"]

#: Where this instance keeps its state when nobody names a directory: a subpath of `_relative_base()`,
#: so the full default is `~/.openassist/data`. Not `./data`: the checkout is source only.
DEFAULT_DATA_DIR = "data"


def data_root() -> Path:
    """The data directory itself, the thing `derived()` hangs subpaths off.

    Use this, never `Path(os.environ.get("OPENASSIST_DATA_DIR", "./data"))`, which honours a blank variable
    and resolves against the current directory. It is `derived()`'s chain, by a call rather than a copy.
    """
    named = os.environ.get("OPENASSIST_DATA_DIR")
    if named:
        return Path(named)
    # A subpath's parent, not `derived(..., "")`, whose `Path / ""` differs by version.
    return derived("OPENASSIST_DATA_DIR", "x").parent


#: Where the wheel puts the top-level data directories (`config/`, `deploy/`): force-included inside
#: the package, since an installed venv has no repository root.
SHIPPED = "_shipped"


def dev_root() -> Path:
    """The checkout this code belongs to, only meaningful inside one: the git tree, `.env`, `.venv`,
    `frontend/src`. Outside a checkout it answers `site-packages`; callers that may run installed want
    `shipped_root()`."""
    return Path(__file__).resolve().parents[1]


def packaged() -> bool:
    """True when this code is running from an installed wheel: asked by the force-included data, not
    `.git` (a worktree or archive export has none)."""
    return (Path(__file__).resolve().parent / SHIPPED).is_dir()


def shipped_root() -> Path:
    """Where the files that ship with the code live: `config/`, `deploy/`.

    In a checkout, the repository root; in a wheel, `core/_shipped/`
    (`[tool.hatch.build.targets.wheel.force-include]`). Runtime data such as `config/policy.json` must be
    read through this, not `dev_root()`, or an installed wheel finds nothing.
    """
    inside = Path(__file__).resolve().parent / SHIPPED
    return inside if inside.is_dir() else dev_root()


def _relative_base() -> Path:
    """What a relative data directory (the default `data`) hangs off: `~/.openassist`, unconditionally.

    Not the checkout (which `git clean` may touch) and not `site-packages` (replaced by the next install):
    the application is replaceable, the data is not.
    """
    return Path(os.path.expanduser("~/.openassist"))


def checkout_root() -> Path:
    """The checkout this code belongs to, not the directory someone is standing in.

    Anchored to this file, so a process's data resolves to the tree it runs whatever the cwd. An explicit
    `OPENASSIST_DATA_DIR` still wins. Kept as a name delegating to `dev_root()`; callers that want shipped
    data call `shipped_root()`.
    """
    return dev_root()


def derived(var: str, subpath: str) -> Path:
    """Resolve one path under the data directory, honouring both knobs.

    `var` is the specific override (`OPENASSIST_AUDIT_DIR`); `subpath` is where the thing lives beneath a data
    directory (`audit`). Precedence: the named variable, the data directory, the default. Empty is unset: a
    blank variable would resolve the installation to the filesystem root.
    """
    named = os.environ.get(var)
    if named:
        return Path(named)
    data_dir = os.environ.get("OPENASSIST_DATA_DIR")
    if data_dir:
        # An explicit variable is honoured exactly as given, relative forms included.
        return Path(data_dir) / subpath
    # Neither knob is set. The default is anchored to the checkout, never to the caller's
    # cwd, and it is the same function `core.profile.resolve` falls back to.
    return default_data_dir() / subpath


def policy_dir() -> Path:
    """Where the runtime-writable policy surfaces live: a volume of their own in compose.

    Directly in the data directory (not `derived()`), so a host's `policy-overlay.json` does not move.
    A separate volume because the cell mounts state read-write and must not reach these:
    `provider-endpoints.json` (a rail: credentials sends the owner's key to the hosts it names),
    `schedule-overrides.json` (which jobs run unattended; written by the console, `core/tools/overlay.py`),
    `job-ledger.json` (`core/security/jobledger.py`: which Run-now presses and occurrences were taken) and
    `authored-tasks.json` (`core/jobs/scheduler/authored.py`: standing tasks the owner switches on by name; the
    agent asks the console for a new, switched-off one via `POST /courier/task`). Caches such as
    `capabilities.json` and `provider-models.json` are not here.
    """
    named = os.environ.get("OPENASSIST_POLICY_DIR")
    if named:
        return Path(named)
    return data_root()


def fileindex_dir() -> Path:
    """Where the file index lives (`fileindex.db`, `core.fileindex`) — a volume of its own in compose, mounted in the console alone.

    NOT ON THE STATE VOLUME, which the agent mounts read-write. The index holds the text of files in folders the owner gave a plugin, and the owner's list of what is never
    indexed; a process that can read that volume reads every one of those files without a room, and one that can write it can empty the list and have the console index what the
    owner excluded. Nothing the agent, a room or hostd runs opens this directory: the index is read and written by the console's API and by the scheduler, which is a child of the
    console (`core.cli.childprocs`).
    """
    return derived("OPENASSIST_FILEINDEX_DIR", "fileindex")


def skills_dir(part: str, unnamed: str) -> Path:
    """`registry` (the installed bundles) or `staging` (a package's skills before the owner's tap) of the skills volume: in compose a volume of its own, mounted
    read-write in the console and read-only in the agent, named by `OPENASSIST_SKILLS_DIR`. Unset, the places under the data directory they have always been
    (`unnamed`: `skills`, `plugin-skills`), so a host instance does not move.

    NOT ON THE STATE VOLUME, which the agent mounts read-write: a name there is one the agent can turn into a link or swap between the console reading a bundle and acting on it.
    The console is the only writer here, and it still reads and writes by a handle that follows no link (`core.util.rootfd`).
    """
    named = os.environ.get("OPENASSIST_SKILLS_DIR")
    return Path(named) / part if named else data_root() / unnamed


def documents_dir(var: str, part: str) -> Path:
    """`proposals` or `reports`, the documents the console writes for the owner: in compose a volume of its own, mounted in the console alone and named by
    `OPENASSIST_DOCUMENTS_DIR`. `var` (`OPENASSIST_PROPOSALS_DIR`, `OPENASSIST_REPORTS_DIR`) still wins when set; unset, the place under the data directory they have
    always been, so a host instance does not move.

    NOT ON THE STATE VOLUME, which the agent mounts read-write: a name there is one it can turn into a link, and the console writes a document into it. The agent
    mounts this volume nowhere. What it has to say to it (a report for a run's answer) goes through the console (`POST /courier/report`), which writes it.
    """
    named, root = os.environ.get(var), os.environ.get("OPENASSIST_DOCUMENTS_DIR")
    return Path(root) / part if root and not named else derived(var, part)


def default_data_dir() -> Path:
    """The data directory of an instance that names none — the unnamed default, resolved.

    THIS USED TO BE A CHAIN WITH TWO ANSWERS IN IT. `derived()` consulted
    `config/profiles/<OPENASSIST_ENV>.json` first and fell back to `<checkout>/data`, while
    `core/profile.py` read the same files and applied its own fallback. They agreed for as
    long as every profile carried `./data` and stopped agreeing the day two of them moved
    to `~/data/openassist/<env>`: the migration runner asks for a database path BEFORE a
    profile is resolved, and in that window both instances created a fully-migrated,
    completely EMPTY database inside their own checkout and then served from it. Health
    was `ok`, a real turn answered, the ledger reported a cost, and the suite was green,
    because the suite resolves profiles directly and never travels this path.

    There is one profile now and no files to read, so the chain collapses into this
    function — one definition, called from both sides, with nothing left to drift.
    """
    return _relative_base() / DEFAULT_DATA_DIR
