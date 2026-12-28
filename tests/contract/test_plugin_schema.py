"""`contracts/plugin.schema.json` held to its authority, `core.plugins.domain.package` (the manifest
a package's `plugin.json` is read by).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from core.plugins.domain import package
from core.plugins.domain.block import RESERVED
from core.workload.spec import NAME
from core.plugins.domain.workload_spec import VERSION
from tests.contract.lockstep import anchored, corpus, ids, rules, sweep, sweep_ids
from tests.contract.schema_oracle import check, load

SCHEMA = "plugin.schema.json"
VECTORS = corpus("plugin")
UNKNOWN = sweep(VECTORS["accept"], lambda at: False)


def parse(document: Any) -> Any:
    """The manifest through the whole package parser, beside a space so the package needs no server."""
    files = {"plugin.json": json.dumps(document).encode(), "io.openassist/space.json": b"{}"}
    return package.parse(files, space=lambda raw: raw)


def test_every_rule_of_the_schema_is_the_parsers_constant():
    assert rules(load(SCHEMA)) == {
        "/properties/name/pattern": anchored(NAME),
        "/properties/name/not/enum": sorted(RESERVED),
        "/properties/version/pattern": anchored(VERSION),
        "/properties/description/minLength": 1,
        "/properties/description/maxLength": package.DESCRIPTION_CHARS,
        "/properties/license/pattern": anchored(package.LICENSE),
        "/properties/keywords/maxItems": package.MAX_KEYWORDS,
        "/$defs/line/pattern": anchored(package.LINE),
        "/$defs/url/pattern": anchored(package.URL),
    }


def test_the_schema_names_exactly_the_keys_the_parser_reads():
    schema = load(SCHEMA)
    assert schema["required"] == ["name"]
    assert list(schema["properties"]) == ["name", *package.MANIFEST_KEYS]
    author = schema["properties"]["author"]
    assert author["required"] == ["name"] and list(author["properties"]) == ["name", *package.AUTHOR_KEYS]


@pytest.mark.parametrize("entry", VECTORS["accept"], ids=ids(VECTORS["accept"]))
def test_an_accept_vector_passes_the_parser_and_the_schema(entry):
    parse(entry["document"])
    assert check(entry["document"], SCHEMA) == []


@pytest.mark.parametrize("entry", VECTORS["refuse"], ids=ids(VECTORS["refuse"]))
def test_a_refuse_vector_fails_the_parser_and_the_schema_unless_parser_only(entry):
    with pytest.raises(ValueError, match=f"plugin.json: {entry['field']}"):
        parse(entry["document"])
    assert bool(check(entry["document"], SCHEMA)) is not entry.get("parser_only", False)


@pytest.mark.parametrize(("vector", "at", "document"), UNKNOWN, ids=sweep_ids(UNKNOWN))
def test_an_unknown_key_at_any_object_fails_both(vector, at, document):
    with pytest.raises(ValueError):
        parse(document)
    assert check(document, SCHEMA)
