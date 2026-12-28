"""An argument the room fills with the owner's account: offered to no model and drawn in no Test form.

A server defaulting an argument to `{{account}}` lists the placeholder (the install room had no grant); a model would
copy it in and the server would find no such mailbox. So a property whose default is exactly the placeholder is
dropped from the schema and `required`; the pinned list is never rewritten (`test_account_arg.py`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.workload.toolspin import ACCOUNT

__all__ = ["filled_by_room", "without_account"]


def filled_by_room(schema: Mapping[str, Any]) -> tuple[str, ...]:
    """The names of `schema`'s properties whose default is the account placeholder, in the schema's order."""
    props = schema.get("properties")
    if not isinstance(props, Mapping):
        return ()
    return tuple(str(name) for name, prop in props.items() if isinstance(prop, Mapping) and prop.get("default") == ACCOUNT)


def without_account(schema: Mapping[str, Any]) -> Mapping[str, Any]:
    """`schema` with the properties the room fills (`filled_by_room`) left out of `properties` and `required`; `schema` itself when it has none."""
    filled = set(filled_by_room(schema))
    if not filled:
        return schema
    props = {name: prop for name, prop in schema["properties"].items() if name not in filled}
    out = {**schema, "properties": props}
    named = schema.get("required")
    if isinstance(named, list):
        out["required"] = [name for name in named if name not in filled]
    return out
