
from __future__ import annotations

import os
import sys

from core.cli._base import (  # noqa: F401
    load_dotenv
)
from core.cli.parser import (  # noqa: F401
    build_parser
)
from core.agent import bash as bash_mod
from core.agent.loop import bootstrap as bootstrap_mod
from core import profile as profile_mod
from core import runtime as runtime_mod
from core.util import hops as hops_mod


def _share_files_with_the_group() -> None:
    """In a container, a file this process creates is readable and writable by the group.

    Each service has its own uid and all share one gid (`deploy/uids.table`); the volumes
    two services write (state, memory, memwrite) are setgid group directories, and a file
    created 0644 there, or a SQLite -wal/-shm beside it, would lock the other writer out.
    umask 0007 keeps them 0660 and gives the world nothing. Outside a container the
    operator's own umask stands.
    """
    if runtime_mod.in_container():
        # The vault and the rooms broker share no volume with anyone: nothing they write needs a group bit.
        role = (os.environ.get(runtime_mod.ROLE_ENV) or "").strip().lower()
        os.umask(0o077 if role in ("vault", "rooms") else 0o007)


#: The commands whose process runs the agent loop: each refuses to start on a sandbox or bash
#: setting that cannot be honoured (the agent does it again in its own lifespan).
RUNS_THE_LOOP = frozenset({"run", "resume", "serve", "cell"})


def _runs_the_loop(args) -> bool:
    """`schedule run` and `schedule daemon` await the loop in-process; `list` and `status` do not."""
    if args.command == "schedule":
        return getattr(args, "action", None) in ("run", "daemon")
    return args.command in RUNS_THE_LOOP


def main(argv: list[str] | None = None) -> int:
    _share_files_with_the_group()
    # Before any command makes a call: with OPENASSIST_HOP_DIR set, a call to a service that is
    # a socket callee in the hop table goes down its socket and never to the port.
    hops_mod.require_hop_dir()
    hops_mod.install_from_env()
    load_dotenv()
    # Resolve the instance before any command runs, so every path resolver in the process
    # reads one coherent answer rather than each reading its own half (ADR-001). There is
    # no profile NAME to refuse any more, so the resolve cannot fail: the three variables
    # it reads all have defaults, and an unnamed checkout gets a self-contained instance
    # rather than an unknown-profile error.

    profile_mod.apply()
    # EVERY `openassist` COMMAND IS THIS PROCESS (`docker-compose.yml` runs each service as
    # `python -m core.cli <command>`), so registering here — once, before any command
    # dispatches — covers `run`, `resume`, `approve`, `schedule` and `cell` alike, whichever
    # of them goes on to call a lower layer's registration hook.
    bootstrap_mod.register_hooks()
    try:
        args = build_parser().parse_args(argv)
        if _runs_the_loop(args):
            bootstrap_mod.validate_knobs()      # the commands that run the loop refuse a bad knob
            bash_mod.validate()
        return args.func(args)
    except (*bootstrap_mod.KNOB_ERRORS, bash_mod.BashConfigError, profile_mod.SchedulerDisabled) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
