"""The one shape every author-format schema test takes (`test_plugin_schema.py`,
`test_permissions_schema.py`, `test_space_schema.py`).
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterator
from typing import Any

from tests.contract.schema_oracle import CONTRACTS

#: A key no format names and no name pattern admits (it starts with `$` and holds a space), so a map keyed by names refuses it as well.
#: Its value is a copy of a sibling's (`with_unknown`).
UNKNOWN = "$unknown key"
RULES = ("pattern", "enum", "const", "minLength", "maxLength", "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties", "minimum", "maximum")

Path = tuple[str | int, ...]


def corpus(name: str) -> dict[str, list[dict[str, Any]]]:
    return json.loads((CONTRACTS / "vectors" / f"{name}.json").read_text(encoding="utf-8"))


def ids(entries: list[dict[str, Any]]) -> list[str]:
    return [entry["name"] for entry in entries]


def rules(schema: Any, at: str = "") -> dict[str, Any]:
    """`{"<pointer>/<keyword>": value}` for each rule keyword the schema writes, wherever it is."""
    found: dict[str, Any] = {}
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in RULES:
                found[f"{at}/{key}"] = value
            else:
                found.update(rules(value, f"{at}/{key}"))
    elif isinstance(schema, list):
        for i, value in enumerate(schema):
            found.update(rules(value, f"{at}/{i}"))
    return found


def anchored(pattern: str) -> str:
    """The parser's `re.fullmatch` pattern as the schema writes it. A pattern with a top-level `|` is wrapped in `(?:...)` by its caller."""
    return f"^{pattern}$"


def nodes(document: Any, free: Callable[[Path], bool], at: Path = ()) -> Iterator[Path]:
    """The path of each object in `document`, the root included, leaving out a free-form object (`free`) and everything inside it."""
    if isinstance(document, dict):
        if free(at):
            return
        yield at
        for key, value in document.items():
            yield from nodes(value, free, (*at, key))
    elif isinstance(document, list):
        for i, value in enumerate(document):
            yield from nodes(value, free, (*at, i))


def with_unknown(document: Any, at: Path) -> Any:
    found = copy.deepcopy(document)
    node = found
    for part in at:
        node = node[part]
    # A sibling's own value, so that at a map keyed by names (`servers`, `tools`) only the key can be what fails, never its value.
    node[UNKNOWN] = copy.deepcopy(next(iter(node.values()), {}))
    return found


def sweep(accept: list[dict[str, Any]], free: Callable[[Path], bool]) -> list[tuple[str, Path, Any]]:
    """(vector, path, document) for every unknown key the sweep adds."""
    return [(entry["name"], at, with_unknown(entry["document"], at)) for entry in accept for at in nodes(entry["document"], free)]


def sweep_ids(cases: list[tuple[str, Path, Any]]) -> list[str]:
    return [f"{vector} at /{'/'.join(map(str, at))}" for vector, at, _ in cases]
