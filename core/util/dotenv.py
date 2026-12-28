"""The `.env` loader, and the record of which keys came from it.

Precedence:

    real environment  >  profile  >  `.env` file

A real variable always wins, so nothing in a file can weaken a guard. But a file-provided
`OPENASSIST_DB` must lose to a profile, or `OPENASSIST_ENV=prod` would read dev's database; telling
a file's variable from an operator's is what `loaded_keys()` is for. Lives below both of its users.
"""

from __future__ import annotations

import os
from pathlib import Path

from core.datadir import checkout_root

__all__ = ["load", "loaded_keys", "forget", "reset"]

#: Keys this process set from a `.env` file; private, reached through three accessors.
_FROM_DOTENV: set[str] = set()


def load(path: str | Path | None = None) -> None:
    """Minimal `.env` loader: no dependency, and never overriding a set variable.

    The default file is anchored to the checkout (`checkout_root()`), not the cwd, so which instance
    a checkout describes does not depend on where the asker stands. A caller may name a file.
    Secrets belong in a secrets manager, not here.
    """
    f = Path(checkout_root() / ".env" if path is None else path)
    if not f.is_file():
        return
    for raw in f.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            _FROM_DOTENV.add(key)


def loaded_keys() -> frozenset[str]:
    """Which environment variables this process took from a file rather than an operator."""
    return frozenset(_FROM_DOTENV)


def forget(key: str) -> None:
    """Stop treating `key` as file-provided: an operator set it for real (`openassist serve --db`).
    Without this the next resolve would ignore the hard value."""
    _FROM_DOTENV.discard(key)


def reset() -> None:
    """Forget everything. For tests, which need a clean record per case."""
    _FROM_DOTENV.clear()
