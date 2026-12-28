"""Asking whether a process is still running, in a way that gives the same answer on Linux and on macOS."""

from __future__ import annotations

import os
import re
import subprocess
import time

__all__ = ["gone"]


#: What an extended regular expression reads as syntax.
_ERE_SYNTAX = re.compile(r"[.\[\](){}*+?|^$\\]")


def _anchored(marker: str) -> str:
    """The marker as an extended regular expression that matches it as written."""
    literal = _ERE_SYNTAX.sub(lambda found: "\\" + found.group(), marker)
    return f"(^|[^[:alnum:]]){literal}($|[^[:alnum:]])"


def gone(marker: str, within_s: float = 3.0) -> bool:
    """True once no process but this one has `marker` in its command line, polled for at most `within_s` seconds so the kernel has time to reap what was killed.

    `pgrep` runs WITHOUT A SHELL. Under `os.popen` it sits beneath `sh -c "pgrep -f '<marker>'"`, and where `sh` is dash (Linux) that shell stays alive beside pgrep with
    the marker in its own command line, which `pgrep -f` then reports as the process that is still running: the check failed on every Linux run and passed on macOS, whose
    `sh` replaces itself with pgrep. A killed process waiting for its parent to reap it has no command line left to match, so it reads as gone.

    Give each run its own marker (a duration with the test process's pid in it, `sleep 71.<pid>`): the match is across the whole machine, and a check running beside this one
    on a shared host has the same command in flight."""
    deadline = time.monotonic() + within_s
    while True:
        found = subprocess.run(["pgrep", "-f", _anchored(marker)], capture_output=True, text=True, check=False).stdout.split()
        if not [pid for pid in found if int(pid) != os.getpid()]:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
