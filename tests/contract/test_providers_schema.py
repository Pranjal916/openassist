"""`contracts/providers.schema.json` held to its authority, `core.security.admission.catalog()`, the
reader of `config/providers.json`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from core.config import routing
from core.security import admission
from core.security.admission import NotAdmitted
from tests.contract.lockstep import Path as At, anchored, corpus, ids, rules, sweep, sweep_ids
from tests.contract.schema_oracle import check, load

SCHEMA = "providers.schema.json"
SHIPPED = Path(__file__).resolve().parents[2] / "config" / "providers.json"
VECTORS = corpus("providers")


def _free(at: At) -> bool:
    """Inside a rule's `send`: the request fields' own values, which the provider reads and this file does not shape."""
    return "send" in at and at.index("send") < len(at) - 1


UNKNOWN = sweep(VECTORS["accept"], _free)


@pytest.fixture
def read(tmp_path, monkeypatch):
    path = tmp_path / "providers.json"
    monkeypatch.setattr(admission, "catalog_path", lambda: path)

    def reader(document: Any) -> tuple[dict, ...]:
        path.write_text(json.dumps(document), encoding="utf-8")
        return admission.catalog()
    return reader


def test_every_rule_of_the_schema_is_the_readers_constant():
    row, rule, level = "/$defs/row/properties", "/$defs/thinkRule/properties", "/$defs/thinkLevelRule/properties"
    assert rules(load(SCHEMA)) == {
        "/properties/schema_version/const": admission.CATALOG_VERSION,
        f"{row}/slug/pattern": anchored(admission.SLUG),
        f"{row}/group/enum": list(admission.GROUPS),
        f"{row}/kind/enum": list(admission.KINDS),
        f"{row}/wire/enum": list(admission.WIRES),
        f"{row}/env_key/anyOf/1/pattern": anchored(admission.ENV_KEY),
        "/$defs/thinkControl/properties/off/minItems": 1,
        f"{rule}/send/anyOf/1/minProperties": 1,
        f"{rule}/send/anyOf/1/propertyNames/enum": sorted(admission.THINK_FIELDS),
        "/$defs/thinkControl/properties/levels/minItems": 1,
        f"{level}/send/anyOf/1/minProperties": 1,
        f"{level}/send/anyOf/1/propertyNames/enum": sorted(routing.LEVELS),
        f"{level}/send/anyOf/1/additionalProperties/minProperties": 1,
        f"{level}/send/anyOf/1/additionalProperties/propertyNames/enum": sorted(admission.THINK_FIELDS),
    }


def test_the_schema_names_exactly_the_keys_the_reader_reads():
    schema = load(SCHEMA)
    assert list(schema["properties"]) == list(admission.CATALOG_KEYS) and schema["required"] == ["providers"]
    row = schema["$defs"]["row"]
    assert list(row["properties"]) == list(admission.ROW_KEYS) and row["required"] == list(admission.ROW_REQUIRED)


def test_the_shipped_catalog_validates_and_carries_no_comment_key():
    shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
    assert check(shipped, SCHEMA) == []
    assert admission.catalog(), "the shipped catalog reads"
    assert not [key for row in [shipped, *shipped["providers"]] for key in row if key.startswith("_")], (
        "a comment key is refused: what a key means is the schema's description")


@pytest.mark.parametrize("entry", VECTORS["accept"], ids=ids(VECTORS["accept"]))
def test_an_accept_vector_passes_the_reader_and_the_schema(entry, read):
    read(entry["document"])
    assert check(entry["document"], SCHEMA) == []


@pytest.mark.parametrize("entry", VECTORS["refuse"], ids=ids(VECTORS["refuse"]))
def test_a_refuse_vector_fails_the_reader_and_the_schema_unless_parser_only(entry, read):
    with pytest.raises(NotAdmitted, match=re.escape(entry["field"])):
        read(entry["document"])
    assert bool(check(entry["document"], SCHEMA)) is not entry.get("parser_only", False)


@pytest.mark.parametrize(("vector", "at", "document"), UNKNOWN, ids=sweep_ids(UNKNOWN))
def test_an_unknown_key_at_any_object_fails_both(vector, at, document, read):
    with pytest.raises(NotAdmitted):
        read(document)
    assert check(document, SCHEMA)
