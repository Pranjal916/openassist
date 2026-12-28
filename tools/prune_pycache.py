"""Bound the bytecode cache under PYTHONPYCACHEPREFIX: delete `.pyc` files older than N days, then empty directories.

Python mirrors each source file's full path under the prefix, so every throwaway path (a pytest tmp path, a temporary
worktree, a CI workspace) leaves a tree there that is never reused or removed, so on a busy CI machine the cache grows without bound. `make check` and `make test` call this first; it never fails them.

Safety: it refuses a prefix whose last component is not `pycache` or that has no `.cache` directory above it, so a wrong
environment value can never point it at source. It never follows a symlink (a linked file or directory is left alone, and
nothing outside the prefix is touched); os.walk's check-then-enter window means a directory swapped for a symlink by a
concurrent writer mid-walk could be entered, which CPython never does in its own cache. It stops after a time box and says how much it left, so a huge cache never stalls
a check; the next run continues. A missing prefix is a no-op. Standard library only; prints one summary line.
"""

from __future__ import annotations

import argparse
import os
import stat
import sys
import time
from pathlib import Path

#: How many files between two looks at the clock inside one directory.
CHECK_EVERY = 1000


def refusal(prefix: Path) -> str | None:
    """Why `prefix` is not a cache this tool may prune, or None when it is."""
    if prefix.name != "pycache":
        return f"refusing {prefix}: the last component is not named 'pycache'"
    if ".cache" not in prefix.parent.parts:
        return f"refusing {prefix}: it is not under a '.cache' directory"
    return None


def prune(prefix: Path, days: float = 7.0, budget_s: float = 20.0, now: float | None = None) -> dict:
    """Prune `prefix` in place; return counts. Raises ValueError on a prefix `refusal` names."""
    why = refusal(prefix)
    if why:
        raise ValueError(why)
    counts = {"files": 0, "dirs": 0, "kept": 0, "timed_out": False, "missing": False}
    try:
        if not stat.S_ISDIR(os.lstat(prefix).st_mode):         # a symlinked or non-directory prefix is not walked
            counts["missing"] = True
            return counts
    except FileNotFoundError:
        counts["missing"] = True
        return counts
    cutoff = (time.time() if now is None else now) - days * 86400
    deadline = time.monotonic() + budget_s
    # Bottom-up so a directory emptied of its files can go in the same pass; followlinks=False never leaves the prefix.
    for root, dirnames, filenames in os.walk(prefix, topdown=False, followlinks=False):
        if time.monotonic() > deadline:
            counts["timed_out"] = True
            break
        for i, name in enumerate(filenames):
            # Checked every CHECK_EVERY files too, so one directory with millions of entries cannot run past the box.
            if i % CHECK_EVERY == CHECK_EVERY - 1 and time.monotonic() > deadline:
                counts["timed_out"] = True
                return counts
            path = os.path.join(root, name)
            try:
                st = os.lstat(path)
                if stat.S_ISREG(st.st_mode) and name.endswith(".pyc") and st.st_mtime < cutoff:
                    os.unlink(path)
                    counts["files"] += 1
                else:
                    counts["kept"] += 1
            except OSError:
                counts["kept"] += 1
        for name in dirnames:
            path = os.path.join(root, name)
            try:
                if stat.S_ISDIR(os.lstat(path).st_mode):        # a symlink to a directory is never removed or entered
                    os.rmdir(path)                              # only succeeds when empty
                    counts["dirs"] += 1
            except OSError:
                pass
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("prefix", nargs="?", default=os.environ.get("PYTHONPYCACHEPREFIX", ""),
                    help="the cache prefix (default: $PYTHONPYCACHEPREFIX)")
    ap.add_argument("--days", type=float, default=7.0, help="delete .pyc files not modified for this many days (default 7)")
    ap.add_argument("--budget", type=float, default=20.0, help="stop after this many seconds (default 20)")
    args = ap.parse_args(argv)
    if not args.prefix:
        print("prune_pycache: no prefix given and PYTHONPYCACHEPREFIX is unset; nothing to do")
        return 0
    prefix = Path(os.path.abspath(os.path.expanduser(args.prefix)))
    try:
        c = prune(prefix, args.days, args.budget)
    except ValueError as e:
        print(f"prune_pycache: {e}", file=sys.stderr)
        return 2
    if c["missing"]:
        print(f"prune_pycache: {prefix} does not exist; nothing to do")
        return 0
    tail = "; stopped at the time box, the rest is left for the next run" if c["timed_out"] else ""
    print(f"prune_pycache: removed {c['files']} .pyc files older than {args.days:g} days and {c['dirs']} empty "
          f"directories, kept {c['kept']} files{tail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
