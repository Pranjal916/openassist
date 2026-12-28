"""`contracts/policy.schema.json` against the shipped `config/policy.json` and the vectors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.contract.lockstep import Path as At, corpus, ids, sweep, sweep_ids
from tests.contract.schema_oracle import check, load

SCHEMA = "policy.schema.json"
SHIPPED = Path(__file__).resolve().parents[2] / "config" / "policy.json"
VECTORS = corpus("policy")
#: The blocks the struct keeps raw for the Python side, and the maps whose keys are tool names or paths rather than rails.
OPEN = {"boxes", "edge", "services", "egress", "security", "analyst", "agent", "ranges", "tool_hosts", "outbound_arguments", "private_arguments"}


def _free(at: At) -> bool:
    return bool(at) and at[0] in OPEN


#: Maps keyed by a name the owner picks, whose sibling's value an unknown key copies: the key alone is no rail, so Go takes it and so does the
#: schema. Only the map node is left out; the closed objects inside each entry are still swept.
NAMED_MAPS = {("namespaces",), ("scopes",)}
UNKNOWN = [case for case in sweep(VECTORS["accept"], _free) if case[1] not in NAMED_MAPS]


def test_the_shipped_policy_validates():
    assert check(json.loads(SHIPPED.read_text(encoding="utf-8")), SCHEMA) == []


def test_every_key_of_the_schema_says_what_it_does():
    schema = load(SCHEMA)

    def described(node: dict[str, Any]) -> bool:
        if node.get("description"):
            return True
        ref = node.get("$ref", "")
        return ref.startswith("#/$defs/") and bool(schema["$defs"][ref.removeprefix("#/$defs/")].get("description"))

    missing = [f"{name}" for name, node in schema["properties"].items() if not described(node)]
    missing += [f"$defs/{d}/{name}" for d, node in schema["$defs"].items() for name, sub in node.get("properties", {}).items() if not described(sub)]
    assert missing == []


@pytest.mark.parametrize("entry", VECTORS["accept"], ids=ids(VECTORS["accept"]))
def test_an_accept_vector_passes_the_schema(entry):
    assert check(entry["document"], SCHEMA) == []


@pytest.mark.parametrize("entry", VECTORS["refuse"], ids=ids(VECTORS["refuse"]))
def test_a_refuse_vector_fails_the_schema_unless_parser_only(entry):
    assert bool(check(entry["document"], SCHEMA)) is not entry.get("parser_only", False)


@pytest.mark.parametrize("entry", VECTORS["stricter"], ids=ids(VECTORS["stricter"]))
def test_a_document_only_the_reader_takes_fails_the_schema(entry):
    assert check(entry["document"], SCHEMA)


@pytest.mark.parametrize(("vector", "at", "document"), UNKNOWN, ids=sweep_ids(UNKNOWN))
def test_an_unknown_key_at_any_closed_object_fails_the_schema(vector, at, document):
    assert check(document, SCHEMA)
