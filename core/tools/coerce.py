"""A call's arguments held to the shape its schema declares.

- `unwrapped`: `{"arguments": {...}}` is the object inside when that key is alone (or beside the tool's own
  `name`), undeclared, and holds an object (or its JSON text, or nothing).
- `lists`: JSON text of a list, where the schema says `array` and not string, is that list.
- A plain number as text, where the schema says `integer`/`number` and not string, is that number.
- `refs`: a page snapshot's whole line (`link "Go" [ref=e39]`) in a declared `*target`/`*ref` property is its ref (`e39`).

It never makes a call the ticket cannot fingerprint (`core.util.fingerprint`): a number only below 2**53 that
prints back as written (no exponent, leading zero or plus, `-0`); text over `MAX_TEXT` is never parsed.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

__all__ = ["MAX_TEXT", "WRAPPER", "lists", "numbers", "refs", "unwrapped"]

#: The key a model wraps a whole call in.
WRAPPER = "arguments"

#: The longest text read as a number. Below `2**53` an integer is 16 digits and a float's shortest spelling about 25 characters, so 30 holds every one a ticket can carry.
MAX_TEXT = 30
_EXACT = 1 << 53
_INTEGER = re.compile(r"-?\d+")
_NUMBER = re.compile(r"-?(?:\d+\.\d+|\d+|\.\d+)")
#: A snapshot line that ends in its ref; the ref alone is what a ref-taking argument means.
_REF = re.compile(r"[^\]\s\[]+")
_SNAPSHOT_MAX = 2000  # a snapshot line is short; anything longer is left as written


def _kinds(declared: Any) -> set[str]:
    return {declared} if isinstance(declared, str) else {k for k in declared if isinstance(k, str)} if isinstance(declared, list) else set()


def _integer(text: str) -> int | None:
    made = int(text)
    return made if abs(made) < _EXACT and str(made) == text else None


def _number(text: str) -> int | float | None:
    if "." not in text:
        return _integer(text)
    made = float(text)
    sound = math.isfinite(made) and abs(made) < _EXACT and repr(made) == text and "e" not in text and not (made == 0 and math.copysign(1, made) < 0)
    return made if sound else None


def unwrapped(arguments: Any, schema: Any, tool: str = "") -> Any:
    """`arguments`, or the object wrapped under an undeclared `arguments` key: alone, or beside a `name` that
    is `tool`. Never raises; anything else leaves the call as it came, for the sentinel to judge."""
    if not isinstance(arguments, Mapping) or not isinstance(schema, Mapping):
        return arguments
    named = bool(tool) and set(arguments) == {WRAPPER, "name"} and arguments.get("name") == tool
    if list(arguments) != [WRAPPER] and not named:
        return arguments
    properties = schema.get("properties")
    if isinstance(properties, Mapping) and (WRAPPER in properties or (named and "name" in properties)):
        return arguments
    inner = arguments[WRAPPER]
    if isinstance(inner, str):
        if not inner.strip():
            return {}
        try:
            inner = json.loads(inner)
        except ValueError:
            return arguments
    if inner is None:
        return {}
    return dict(inner) if isinstance(inner, Mapping) else arguments


def numbers(arguments: Any, schema: Any) -> Any:
    """`arguments`, with each number written as text turned into the number its property's schema declares. Never raises: a schema is a server's and
    arguments are a model's, so either may be anything, and what is not an object leaves the call as it came."""
    if not isinstance(arguments, Mapping) or not isinstance(schema, Mapping):
        return arguments
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return dict(arguments)
    out = dict(arguments)
    for key, value in arguments.items():
        declared = properties.get(key)
        if not isinstance(value, str) or len(value) > MAX_TEXT or not isinstance(declared, Mapping):
            continue
        kinds = _kinds(declared.get("type"))
        if "string" in kinds:
            continue
        made: int | float | None
        try:
            if "integer" in kinds and _INTEGER.fullmatch(value):
                made = _integer(value)
            elif "number" in kinds and _NUMBER.fullmatch(value):
                made = _number(value)
            else:
                continue
        except (ValueError, OverflowError):
            continue
        if made is not None:
            out[key] = made
    return out


def lists(arguments: Any, schema: Any) -> Any:
    """`arguments`, with each list written as JSON text made the list, in a property whose schema says `array` and does not allow a string. Never raises:
    text that is not a JSON list, and anything that is not an object, stays as it came."""
    if not isinstance(arguments, Mapping) or not isinstance(schema, Mapping):
        return arguments
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return dict(arguments)
    out = dict(arguments)
    for key, value in arguments.items():
        declared = properties.get(key)
        if not isinstance(value, str) or not isinstance(declared, Mapping) or not value.strip().startswith("["):
            continue
        kinds = _kinds(declared.get("type"))
        if "array" not in kinds or "string" in kinds:
            continue
        try:
            made = json.loads(value)
        except ValueError:
            continue
        if isinstance(made, list):
            out[key] = made
    return out


def refs(arguments: Any, schema: Any) -> Any:
    """`arguments`, with a snapshot line ending in `[ref=…]` made that ref, in each property the schema declares whose name ends `target` or `ref`. Never raises."""
    if not isinstance(arguments, Mapping) or not isinstance(schema, Mapping) or not isinstance(schema.get("properties"), Mapping):
        return arguments
    out = dict(arguments)
    for key, value in arguments.items():
        name = key.lower()
        if (key in schema["properties"] and name.endswith(("target", "ref")) and not name.endswith("href")
                and isinstance(value, str) and (ref := _snapshot_ref(value))):
            out[key] = ref
    return out


def _snapshot_ref(value: str) -> str | None:
    """The ref a snapshot line ends with (`link "X" [ref=e39]` → `e39`); linear time, bounded length."""
    if len(value) > _SNAPSHOT_MAX:
        return None
    line = value.rstrip()
    start = line.rfind("[ref=")
    if start < 0 or not line.endswith("]"):
        return None
    ref = line[start + 5:-1]
    return ref if _REF.fullmatch(ref) else None
