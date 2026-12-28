"""The checks a parsed document makes before it trusts a field: the object has exactly the keys it names, and a string is of
the form its pattern says. The plugin spec and the space manifest both read untrusted files through these."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = ["exact", "text"]


def exact(raw: object, required: tuple[str, ...], where: str,
          optional: tuple[str, ...] = ()) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{where}: not an object")
    missing = [k for k in required if k not in raw]
    unknown = [str(k) for k in raw if k not in required and k not in optional]
    if missing or unknown:
        raise ValueError(f"{where}: missing {missing}, unknown {_shown(unknown)}")
    return raw


def _shown(keys: list[str]) -> str:
    """The unknown keys a refusal names: at most three, each cut at 40 characters and printed so that it cannot carry a control character or
    a bidi mark into a log or a card. A document is untrusted, and its keys are its words."""
    more = f" and {len(keys) - 3} more" if len(keys) > 3 else ""
    return "[" + ", ".join(ascii(key[:40]) + ("…" if len(key) > 40 else "") for key in keys[:3]) + "]" + more


def text(value: object, pattern: str, where: str) -> str:
    """The value is never echoed: a field that should have held a name may hold a secret."""
    if isinstance(value, str) and re.fullmatch(pattern, value, re.DOTALL):
        return value
    raise ValueError(f"{where}: not a string of the form {pattern}")
