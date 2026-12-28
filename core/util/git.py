"""Running `git`, with two named contracts:

* `read()` never raises: `""` means "could not tell" (non-zero exit, missing binary, timeout alike),
  which a poller needs (git absent from launchd's PATH must mean "no releases", not a traceback).
  30s timeout.
* `run()` raises `GitFailed` with git's stderr, which a release cut needs (a half-made tag is worse
  than a refusal). 120s, since `git push` and `git gc` are slow for legitimate reasons.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from core.datadir import checkout_root

__all__ = ["read", "run", "GitFailed", "READ_TIMEOUT", "RUN_TIMEOUT"]

#: Interrogation: long enough for `git log` on a cold cache, short enough that a wedged git frees a poller.
READ_TIMEOUT = 30.0

#: Mutation. `git tag`, `git commit`, a checkout in a worktree with a large object store.
RUN_TIMEOUT = 120.0


class GitFailed(RuntimeError):
    """A git command that was required to succeed did not; carries the command and git's stderr."""


def read(*args: str, cwd: Path | str | None = None,
         timeout: float = READ_TIMEOUT) -> str:
    """Ask git something. Returns stripped stdout, or `""` when it could not be answered: no output,
    non-zero exit, no git on the PATH and timeout all mean the field is absent."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd or checkout_root()),
            capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def run(*args: str, cwd: Path | str | None = None, stdin: str | None = None,
        check: bool = True, timeout: float = RUN_TIMEOUT,
        env: dict[str, str] | None = None) -> str:
    """Make git do something, and raise `GitFailed` if it did not.

    `check=False` is for commands whose non-zero exit is the answer (`git diff --exit-code`).
    `env` replaces the environment, as in `subprocess.run`; it exists for `GIT_INDEX_FILE`
    (`gatepaths.tree_sha()` hashes through a throwaway index so the real one is not staged).
    The quality ratchet counts a git argv launched anywhere else as a copy.
    """
    result = subprocess.run(
        ["git", *args], cwd=str(cwd or checkout_root()), env=env,
        input=stdin, capture_output=True, text=True, timeout=timeout)
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise GitFailed(f"git {' '.join(args)} failed: {detail}")
    return result.stdout.strip()
