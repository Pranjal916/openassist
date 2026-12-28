"""The model roles the Models page draws, each read off the lever that already holds it.

`chat` is `models.chain`, `background` is `models.background` (work nobody is watching), `reader` is
`models.reader_class` and `utility` is `models.utility`. A role keeps no state of its own: the page writes
through `PUT /settings` and reads the result back. `auto_means` is what an unset role answers with
(`core.inference.resolve`).

`choices` are the models an enrolled provider lists now (`rolelevers.choices`), narrower than the lever's own,
which keep a dropped value so Settings can re-save it. `value` includes gone members so the page can say so. A
`read_only` lever is `editable: false` with that sentence as `reason`; the store enforces it on every write.
"""

from __future__ import annotations

import sqlite3

from core.inference import resolve as resolve_mod
from core.settings import store as settings_mod
from core.tools import rolelevers

__all__ = ["roles"]

#: Each role's lever, in the order the page draws them.
KEYS = {"chat": "models.chain", "background": "models.background", "reader": resolve_mod.READER_KEY, "utility": "models.utility", "summariser": resolve_mod.SUMMARISER_KEY}


def roles(conn: sqlite3.Connection | None) -> list[dict]:
    """`[{role, key, value, choices, auto_means, editable, reason?}]` for the five roles, in `resolve.ROLES` order."""
    held = settings_mod.effective(conn)
    levers = settings_mod.registry()
    listed = list(rolelevers.choices())
    choices = {
        "chat": listed,
        "background": listed,
        "reader": [*resolve_mod.READER_CLASSES, *listed],
        "utility": listed,
        "summariser": listed,
    }
    out = []
    for role in resolve_mod.ROLES:
        key = KEYS[role]
        why = levers[key].read_only
        out.append({"role": role, "key": key, "value": held[key]["value"],
                    "choices": choices[role], "auto_means": resolve_mod.resolve(role).auto_means,
                    "editable": why is None,
                    **({"reason": why} if why else {})})
    return out
