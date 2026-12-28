"""The checks every shape of a plugin's spec and block makes before it trusts a field: the object has exactly the keys it
names, a string is of the form its pattern says, a list is a list."""

from __future__ import annotations

from enum import StrEnum
from typing import TypeVar

from core.util.fields import exact, text

__all__ = ["choice", "exact", "text", "texts"]

E = TypeVar("E", bound=StrEnum)


def texts(value: object, pattern: str, where: str) -> tuple[str, ...]:
    """A list or nothing: a bare string would otherwise walk through as one claim per character."""
    if not isinstance(value, list):
        raise ValueError(f"{where}: not a list")
    return tuple(text(v, pattern, where) for v in value)


def choice(options: type[E], value: object, where: str) -> E:
    """One of the enum's values. The refusal names the field and the allowed values, never the value, as `text` keeps."""
    if isinstance(value, str) and value in {o.value for o in options}:
        return options(value)
    raise ValueError(f"{where}: not one of {', '.join(o.value for o in options)}")
