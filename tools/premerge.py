#!/usr/bin/env python3
"""`make premerge PR=<n>`: the maintainer's identity sweep of a pull request, with the local private term list.

pr-text.yml does this in CI, but GitHub gives a fork's PR no secrets, so there the list is not applied and the check fails
saying so. Before merging such a PR the maintainer runs this: the PR's title and body (what the squash commit is made
from), each commit's message, and the PR's files, swept by THIS checkout's `deploy/no-identity.py`. The PR's files are
fetched and read, never run. Exit 0 only when every part is clean and the list was applied.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SWEEP = REPO / "deploy" / "no-identity.py"


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout


def _sweep(text: str, what: str, env: dict[str, str]) -> bool:
    ok = subprocess.run([sys.executable, str(SWEEP), "--message"], input=text, text=True, env=env).returncode == 0
    if not ok:
        print(f"  ^ in {what}")
    return ok


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print("usage: make premerge PR=<number>", file=sys.stderr)
        return 2
    pr = sys.argv[1]
    listed = Path(os.environ.get("OPENASSIST_SCRUB_DENYLIST") or REPO / "scrub-denylist.txt")
    if not listed.is_file() or not listed.read_text(encoding="utf-8").strip():
        print(f"premerge: no private term list at {listed}; nothing was checked", file=sys.stderr)
        return 1
    env = {**os.environ, "OPENASSIST_SCRUB_DENYLIST": str(listed)}
    view = json.loads(_gh("pr", "view", pr, "--json", "title,body"))
    ok = _sweep(f"{view['title']}\n\n{view['body']}\n", "the PR's title or body", env)
    commits = json.loads(_gh("api", "--paginate", "--slurp", f"repos/{{owner}}/{{repo}}/pulls/{pr}/commits"))
    for n, commit in enumerate((c for page in commits for c in page), 1):
        ok &= _sweep(commit["commit"]["message"], f"commit {n} of the PR", env)
    with tempfile.TemporaryDirectory(prefix="premerge.") as work:
        head = Path(work) / "head"
        subprocess.run(["git", "-C", str(REPO), "fetch", "-q", "origin", f"pull/{pr}/head"], check=True)
        subprocess.run(["git", "-C", str(REPO), "worktree", "add", "-q", "--detach", str(head), "FETCH_HEAD"], check=True)
        try:
            ok &= subprocess.run([sys.executable, str(SWEEP)], env={**env, "OPENASSIST_IDENTITY_TREE": str(head)}).returncode == 0
        finally:
            subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(head)], check=False)
    print(f"premerge: PR #{pr} is {'clean' if ok else 'NOT clean'}, with the private list applied")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
