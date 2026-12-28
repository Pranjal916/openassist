"""`openassist update busy|copy|restore`: the database steps `./install.sh update` runs in a one-shot console container
(`core.db.update`). Each prints one line `install.sh` reads; a refusal exits 1 with its reason on stderr."""

from __future__ import annotations

import argparse
import contextlib
import sys

from core.db import migrate as migrations
from core.db import update as update_mod

__all__ = ["_cmd_update"]


def _cmd_update(args: argparse.Namespace) -> int:
    db = migrations.db_path()
    directory = db.parent / "update"
    try:
        if args.action == "busy":
            with contextlib.closing(migrations.connect(db)) as conn:
                print(update_mod.busy(conn))
        elif args.action == "copy":
            _, digest = update_mod.copy(db, directory)
            print(digest)
        else:
            if not args.sha256:
                print("restore needs --sha256, the digest the copy printed", file=sys.stderr)
                return 1
            print(update_mod.restore(db, directory, args.sha256))
    except (update_mod.UpdateRefused, OSError) as exc:
        print(f"update {args.action}: {exc}", file=sys.stderr)
        return 1
    return 0
