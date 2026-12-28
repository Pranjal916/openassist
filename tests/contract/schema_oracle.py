"""A stdlib-only JSON Schema checker for the files in `contracts/`."""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
ANNOTATIONS = {"$schema", "$id", "$comment", "$defs", "title", "description"}
TYPES: dict[str, Callable[[Any], bool]] = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


#: A `$ref` names a sibling file of `contracts/` by its bare name, the way every `$id` there is written. A URL, a path or a scheme is refused, so
#: checking a document never reaches the network or a file outside `contracts/`.
SIBLING = re.compile(r"[a-z0-9][a-z0-9-]*\.schema\.json")


def load(name: str) -> dict[str, Any]:
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


@functools.cache
def _sibling(name: str) -> dict[str, Any]:
    if not SIBLING.fullmatch(name):
        raise ValueError(f"schema_oracle follows a $ref only to a sibling file of contracts/, not {name!r}")
    return load(name)


def violations(value: Any, schema: Any, root: dict[str, Any], at: str = "$") -> list[str]:
    if schema is True:
        return []
    if schema is False:
        return [f"{at}: nothing is allowed here"]
    found: list[str] = []
    for keyword, rule in schema.items():
        if keyword in ANNOTATIONS:
            continue
        check = KEYWORDS.get(keyword)
        if check is None:
            raise NotImplementedError(f"schema_oracle does not implement {keyword!r}")
        found += check(value, rule, schema, root, at)
    return found


def _ok(value: Any, schema: Any, root: dict[str, Any], at: str) -> bool:
    return not violations(value, schema, root, at)


def _ref(value: Any, rule: str, _s: Any, root: dict[str, Any], at: str) -> list[str]:
    """`#/a/b` inside this schema, or `<sibling>.schema.json#/a/b` inside that file, whose own `#` refs then resolve against it."""
    name, _, pointer = rule.partition("#")
    if name:
        root = _sibling(name)
    node: Any = root
    for part in filter(None, pointer.removeprefix("/").split("/")):
        node = node[part]
    return violations(value, node, root, at)


def _type(value: Any, rule: Any, _s: Any, _r: Any, at: str) -> list[str]:
    names = [rule] if isinstance(rule, str) else rule
    return [] if any(TYPES[n](value) for n in names) else [f"{at}: not {rule}"]


def _properties(value: Any, rule: dict[str, Any], _s: Any, root: Any, at: str) -> list[str]:
    if not isinstance(value, dict):
        return []
    return [m for key, sub in rule.items() if key in value for m in violations(value[key], sub, root, f"{at}.{key}")]


def _additional(value: Any, rule: Any, schema: Any, root: Any, at: str) -> list[str]:
    if not isinstance(value, dict):
        return []
    named = schema.get("properties", {})
    return [m for key in value if key not in named for m in violations(value[key], rule, root, f"{at}.{key}")]


def _bound(compare: Callable[[Any, Any], bool], word: str) -> Callable[..., list[str]]:
    def check(value: Any, rule: Any, _s: Any, _r: Any, at: str) -> list[str]:
        numeric = TYPES["number"](value)
        return [] if not numeric or compare(value, rule) else [f"{at}: {value} is not {word} {rule}"]
    return check


def _length(value: Any, rule: int, _s: Any, _r: Any, at: str) -> list[str]:
    return [] if not isinstance(value, str) or len(value) >= rule else [f"{at}: shorter than {rule}"]


def _max_length(value: Any, rule: int, _s: Any, _r: Any, at: str) -> list[str]:
    return [] if not isinstance(value, str) or len(value) <= rule else [f"{at}: longer than {rule}"]


def _property_count(compare: Callable[[int, int], bool], word: str) -> Callable[..., list[str]]:
    def check(value: Any, rule: int, _s: Any, _r: Any, at: str) -> list[str]:
        return [] if not isinstance(value, dict) or compare(len(value), rule) else [f"{at}: {word} {rule} properties"]
    return check


def _property_names(value: Any, rule: Any, _s: Any, root: Any, at: str) -> list[str]:
    if not isinstance(value, dict):
        return []
    return [m for key in value for m in violations(key, rule, root, f"{at}.{key}")]


def _items(value: Any, rule: Any, _s: Any, root: Any, at: str) -> list[str]:
    if not isinstance(value, list):
        return []
    return [m for i, v in enumerate(value) for m in violations(v, rule, root, f"{at}[{i}]")]


def _min_items(value: Any, rule: int, _s: Any, _r: Any, at: str) -> list[str]:
    return [] if not isinstance(value, list) or len(value) >= rule else [f"{at}: fewer than {rule} items"]


def _max_items(value: Any, rule: int, _s: Any, _r: Any, at: str) -> list[str]:
    return [] if not isinstance(value, list) or len(value) <= rule else [f"{at}: more than {rule} items"]


def _unique_items(value: Any, rule: bool, _s: Any, _r: Any, at: str) -> list[str]:
    if not rule or not isinstance(value, list):
        return []
    seen = [json.dumps(item, sort_keys=True) for item in value]
    return [] if len(set(seen)) == len(seen) else [f"{at}: repeats an item"]


def _required(value: Any, rule: list[str], _s: Any, _r: Any, at: str) -> list[str]:
    return [f"{at}: missing {k!r}" for k in rule if isinstance(value, dict) and k not in value]


@functools.cache
def _ecma(rule: str) -> re.Pattern[str]:
    """`rule` as an editor's ECMA engine reads it: a `$` outside a class ends the text, where Python's would also match before a last newline."""
    out, escaped, in_class = [], False, False
    for char in rule:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "[":
            in_class = True
        elif char == "]":
            in_class = False
        elif char == "$" and not in_class:
            out.append(r"\Z")
            continue
        out.append(char)
    return re.compile("".join(out))


def _pattern(value: Any, rule: str, _s: Any, _r: Any, at: str) -> list[str]:
    return [] if not isinstance(value, str) or _ecma(rule).search(value) else [f"{at}: {value!r} !~ {rule}"]


def _all_of(value: Any, rule: list[Any], _s: Any, root: Any, at: str) -> list[str]:
    return [m for sub in rule for m in violations(value, sub, root, at)]


def _any_of(value: Any, rule: list[Any], _s: Any, root: Any, at: str) -> list[str]:
    return [] if any(_ok(value, sub, root, at) for sub in rule) else [f"{at}: matches none of anyOf"]


def _one_of(value: Any, rule: list[Any], _s: Any, root: Any, at: str) -> list[str]:
    hits = sum(_ok(value, sub, root, at) for sub in rule)
    return [] if hits == 1 else [f"{at}: matches {hits} of oneOf, not exactly one"]


def _not(value: Any, rule: Any, _s: Any, root: Any, at: str) -> list[str]:
    return [f"{at}: matches a schema it must not"] if _ok(value, rule, root, at) else []


def _if(value: Any, rule: Any, schema: Any, root: Any, at: str) -> list[str]:
    branch = "then" if _ok(value, rule, root, at) else "else"
    return violations(value, schema[branch], root, at) if branch in schema else []


KEYWORDS: dict[str, Callable[..., list[str]]] = {
    "$ref": _ref, "type": _type, "properties": _properties, "required": _required,
    "additionalProperties": _additional,
    "enum": lambda v, r, _s, _r, at: [] if v in r else [f"{at}: {v!r} not in {r}"],
    "const": lambda v, r, _s, _r, at: [] if v == r and type(v) is type(r) else [f"{at}: not {r!r}"],
    "pattern": _pattern, "minLength": _length, "maxLength": _max_length, "propertyNames": _property_names,
    "minProperties": _property_count(lambda n, r: n >= r, "fewer than"),
    "maxProperties": _property_count(lambda n, r: n <= r, "more than"), "items": _items, "minItems": _min_items,
    "maxItems": _max_items, "uniqueItems": _unique_items,
    "minimum": _bound(lambda v, r: v >= r, "at least"), "maximum": _bound(lambda v, r: v <= r, "at most"),
    "exclusiveMinimum": _bound(lambda v, r: v > r, "above"),
    "allOf": _all_of, "anyOf": _any_of, "oneOf": _one_of, "not": _not,
    "if": _if, "then": lambda *_: [], "else": lambda *_: [],  # applied by `if`
}


def check(value: Any, name: str) -> list[str]:
    """Violations of `value` against `contracts/<name>`."""
    schema = load(name)
    return violations(value, schema, schema)
