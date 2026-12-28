"""Runs check-full's and journey-full's "the ref is on a branch of origin" step in a real repository laid out as
actions/checkout leaves it with `fetch-depth: 0`: origin's branches under refs/remotes/origin/, and a pull ref the
dispatch named (refs/pull/7/head) under refs/remotes/pull/7/head."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GH_", "GITHUB_"))}
_ENV.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t.invalid",
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=_ENV, check=True, capture_output=True, text=True).stdout.strip()


def guard_exits(script: str, tmp_path: Path) -> dict[str, int]:
    """The step's exit code with HEAD on: an origin branch's commit, a fork's pull ref only, a bare unreachable sha."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/master", base)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "the fork's")
    fork = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/pull/7/head", fork)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "on no ref")
    bare = _git(repo, "rev-parse", "HEAD")
    got = {}
    for name, sha in (("origin", base), ("pull", fork), ("bare", bare)):
        _git(repo, "checkout", "-q", "--detach", sha)
        got[name] = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script], cwd=repo, env=_ENV,
                                   capture_output=True, text=True).returncode
    return got
