"""`contracts/space.schema.json` held to its authority, `core.spaces.domain.manifest.parse` (a
package's `io.openassist/space.json`, and the space of a template or a checked entry).
"""

from __future__ import annotations

import re

import pytest

from core.spaces.domain import manifest as m
from tests.contract import derived
from tests.contract.lockstep import Path, anchored, corpus, ids, rules, sweep, sweep_ids
from tests.contract.schema_oracle import check, load

SCHEMA = "space.schema.json"
VECTORS = corpus("space")


def _args(at: Path) -> bool:
    return len(at) == 3 and at[0] == "watch" and at[2] == "args"


UNKNOWN = sweep(VECTORS["accept"], _args)


def test_every_rule_of_the_schema_is_the_parsers_constant():
    app, waits = "/$defs/appBlock/properties/app/properties", "/$defs/waitsBlock/properties/waits/properties"
    assert rules(load(SCHEMA)) == {
        "/properties/icon/pattern": anchored(m.ICON),
        "/properties/memory/properties/area/pattern": anchored(m.AREA),
        "/properties/plugins/maxItems": m.MAX_PLUGINS,
        "/properties/plugins/items/pattern": anchored(f"(?:{m.SOURCE})"),
        "/properties/watch/maxItems": m.MAX_WATCH,
        "/properties/blocks/maxItems": m.MAX_BLOCKS,
        "/properties/asks/maxItems": m.MAX_ASKS,
        "/properties/asks/items/minLength": 1,
        "/properties/asks/items/maxLength": m.ASK_CHARS,
        "/properties/asks/items/pattern": derived.PRINTED_LINE,
        "/properties/plugins/uniqueItems": True,
        # `parse` reads an empty hue as none.
        "/properties/hue/enum": ["", *m.HUES],
        "/then/properties/blocks/items/not/properties/feed/enum": sorted(m.FILE_FEEDS),
        "/$defs/name/pattern": anchored(m.NAME),
        "/$defs/title/minLength": 1,
        "/$defs/title/maxLength": m.TITLE_CHARS,
        "/$defs/title/pattern": derived.PRINTED_LINE,
        "/$defs/kind/enum": [k.value for k in m.Kind],
        "/$defs/columns/minItems": 1,
        "/$defs/columns/maxItems": m.MAX_COLUMNS,
        "/$defs/columns/uniqueItems": True,
        "/$defs/columns/items/pattern": anchored(m.COLUMN),
        "/$defs/watch/properties/tool/pattern": anchored(m.TOOL),
        "/$defs/watch/properties/every/pattern": anchored(m.EVERY),
        "/$defs/watch/properties/every/allOf/0/pattern": derived.EVERY_RANGE,
        "/$defs/feedBlock/properties/feed/enum": [f.value for f in m.Feed],
        "/$defs/feedBlock/if/properties/feed/enum": sorted(m.DATA_FEEDS),
        f"{waits}/says/minLength": 1,
        f"{waits}/says/maxLength": m.WAITS_CHARS,
        f"{waits}/says/pattern": derived.PRINTED_LINE,
        f"{app}/open/pattern": anchored(m.OPEN),
        f"{app}/says/minLength": 1,
        f"{app}/says/maxLength": m.WAITS_CHARS,
        f"{app}/says/pattern": derived.PRINTED_LINE,
    }


def _every_allowed(every: str) -> bool:
    try:
        m.parse({"name": "a", "title": "A", "icon": "a", "memory": {"area": "a"},
                 "watch": [{"id": "w", "plugin": "p", "tool": "t", "args": {}, "every": every}]})
    except ValueError:
        return False
    return True


def test_the_every_range_is_exactly_the_parsers_for_every_spelling_the_grammar_takes():
    """`EVERY_RANGE` says 5m to 24h as a pattern; every string `EVERY` matches is checked against the parser's own range."""
    spellings = [f"{n}{unit}" for n in range(1, 1000) for unit in "mh"]
    assert all(re.fullmatch(m.EVERY, every) for every in spellings)
    wrong = [every for every in spellings if bool(re.search(derived.EVERY_RANGE, every)) != _every_allowed(every)]
    assert wrong == []


def _line(text: str) -> bool:
    try:
        m.parse({"name": "a", "title": text, "icon": "a", "memory": {"area": "a"}})
    except ValueError:
        return False
    return True


def test_the_printed_line_pattern_refuses_no_character_the_parser_takes():
    """Over the whole BMP, alone and between letters: the pattern is the parser's rule or stricter only where the parser refuses too."""
    line = re.compile(derived.PRINTED_LINE)
    for code in range(0x10000):
        char = chr(code)
        for text in (char, f"a{char}a"):
            if not line.search(text):
                assert not _line(text), f"U+{code:04X}"


def test_every_key_the_schema_names_is_one_an_accept_vector_writes():
    """The closed parser refuses a key it does not name, so a key the schema names and no accept vector writes could be one the parser refuses."""
    schema, written = load(SCHEMA), set()

    def keys(document: object, at: str) -> None:
        if isinstance(document, dict):
            for key, value in document.items():
                written.add(f"{at}.{key}")
                keys(value, f"{at}.{key}")
        elif isinstance(document, list):
            for value in document:
                keys(value, f"{at}[]")
    for entry in VECTORS["accept"]:
        keys(entry["document"], "")
    defs = schema["$defs"]
    named = {f".{key}" for key in schema["properties"]} | {".memory.area"}
    named |= {f".watch[].{key}" for key in defs["watch"]["properties"]}
    for family in ("ruleBlock", "feedBlock", "waitsBlock", "appBlock"):
        named |= {f".blocks[].{key}" for key in defs[family]["properties"]}
    named |= {f".blocks[].waits.{key}" for key in defs["waitsBlock"]["properties"]["waits"]["properties"]}
    named |= {f".blocks[].app.{key}" for key in defs["appBlock"]["properties"]["app"]["properties"]}
    assert named - written == set()


@pytest.mark.parametrize("entry", VECTORS["accept"], ids=ids(VECTORS["accept"]))
def test_an_accept_vector_passes_the_parser_and_the_schema(entry):
    m.parse(entry["document"])
    assert check(entry["document"], SCHEMA) == []


@pytest.mark.parametrize("entry", VECTORS["refuse"], ids=ids(VECTORS["refuse"]))
def test_a_refuse_vector_fails_the_parser_and_the_schema_unless_parser_only(entry):
    with pytest.raises(ValueError, match=re.escape(entry["field"])):
        m.parse(entry["document"])
    assert bool(check(entry["document"], SCHEMA)) is not entry.get("parser_only", False)


@pytest.mark.parametrize(("vector", "at", "document"), UNKNOWN, ids=sweep_ids(UNKNOWN))
def test_an_unknown_key_at_any_object_fails_both(vector, at, document):
    with pytest.raises(ValueError):
        m.parse(document)
    assert check(document, SCHEMA)
