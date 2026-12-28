"""`config/plugins/known-hosts.json`: the API hosts of the services a registry entry with no host list is known to talk to
(`infer.KnownHosts`). It ships in the console's image and changes with a release. A file that is missing, unreadable or not whole is
`StoreError`, never an empty list: a reader of "no host is known" would infer nothing for a server the list was meant to cover."""

from __future__ import annotations

import json
from pathlib import Path

from core import datadir
from core.plugins.domain.infer import KnownHosts
from core.plugins.ports import StoreError

__all__ = ["load", "path"]


def path() -> Path:
    return datadir.shipped_root() / "config" / "plugins" / "known-hosts.json"


def load(file: Path | None = None) -> KnownHosts:
    try:
        return KnownHosts.from_dict(json.loads((file or path()).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise StoreError(f"the known hosts could not be read ({exc if isinstance(exc, ValueError) else type(exc).__name__})") from None
