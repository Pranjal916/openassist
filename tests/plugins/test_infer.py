"""Inference (`docs/specs/plugins.md`, "What a plugin declares")."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.plugins.adapters import knownhosts
from core.plugins.domain import infer
from core.plugins.domain.canonical import SpecError
from core.plugins.ports import StoreError

HERE = Path(__file__).parent
VECTORS = sorted((HERE / "vectors").glob("*.json"))
KNOWN = knownhosts.load()


def described(raw: dict) -> infer.Described:
    return infer.Described(raw["identity"], tuple(infer.Variable(v["name"], v["secret"]) for v in raw["variables"]),
                           None if raw["allow_hosts"] is None else tuple(raw["allow_hosts"]), tuple(raw["secret_variables"]))


def made(**fields) -> infer.Inference:
    return infer.infer(infer.Described("example/widgets", **fields), KNOWN)


def test_the_three_snapshots_are_all_here():
    assert [v.stem for v in VECTORS] == ["filesystem", "github", "workspace-mcp"]


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: v.stem)
def test_a_server_is_inferred_as_its_snapshot_says(vector):
    raw = json.loads(vector.read_text(encoding="utf-8"))
    got, want = infer.infer(described(raw["described"]), KNOWN), raw["expect"]
    assert (list(got.hosts), got.hosts_from, got.open_hosts) == (want["hosts"], want["hosts_from"], want["open_hosts"])
    assert [row.to_dict() for row in got.secrets] == want["secrets"]
    assert list(got.marks) == want["marks"]


def test_the_catalogs_host_list_is_the_answer_and_the_known_hosts_are_not_added_to_it():
    got = infer.infer(infer.Described("ghcr.io/github/github-mcp-server", allow_hosts=("uploads.github.com:443",)), KNOWN)
    assert (got.hosts, got.hosts_from) == (("uploads.github.com",), "catalog")


def test_a_catalog_that_says_there_is_no_host_is_believed_over_the_known_hosts():
    got = infer.infer(infer.Described("ghcr.io/github/github-mcp-server", allow_hosts=()), KNOWN)
    assert (got.hosts, got.hosts_from) == ((), "catalog")


def test_a_server_nobody_knows_is_given_no_host_and_the_owner_may_name_one():
    assert (made().hosts, made().hosts_from) == ((), "none")


@pytest.mark.parametrize("identity", ["ghcr.io/github/github-mcp-server-fork", "github-mcp-server", "GHCR.IO/GITHUB/GITHUB-MCP-SERVER", ""])
def test_the_known_hosts_are_matched_on_the_whole_identity_and_never_on_a_part_of_it(identity):
    assert infer.infer(infer.Described(identity), KNOWN).hosts == ()


def test_a_port_is_dropped_only_when_it_is_the_one_the_proxy_serves():
    assert made(allow_hosts=("API.Example.org:443", "example.org:443/tcp")).hosts == ("api.example.org", "example.org")
    with pytest.raises(SpecError, match="port"):
        made(allow_hosts=("api.example.org:8443",))


@pytest.mark.parametrize("pattern", ["*.example.org", ".example.org"])
def test_a_host_pattern_is_not_a_host_and_makes_the_plugin_open(pattern):
    got = made(allow_hosts=("api.example.org", pattern))
    assert got.hosts == ("api.example.org",) and got.open_hosts


@pytest.mark.parametrize("host", ["203.0.113.7", "127.0.0.1", "intranet.internal", "bad host"])
def test_an_address_or_a_private_name_is_refused_and_not_dropped(host):
    with pytest.raises(SpecError):
        made(allow_hosts=(host,))


def test_a_secret_is_a_variable_the_registry_flags_the_catalog_lists_or_the_name_gives_away():
    got = made(variables=(infer.Variable("PLAIN_NAME", True), infer.Variable("SERVICE_API_KEY"), infer.Variable("DB_PASSWORD"),
                          infer.Variable("REGION"), infer.Variable("KEYBOARD_LAYOUT"), infer.Variable("CREDENTIALS_DIR")),
               secret_variables=("FROM_THE_CATALOG",))
    assert [row.var for row in got.secrets] == ["DB_PASSWORD", "FROM_THE_CATALOG", "PLAIN_NAME", "SERVICE_API_KEY"]
    assert {row.kind.value for row in got.secrets} == {"token"}


def test_a_variable_named_twice_is_one_secret():
    got = made(variables=(infer.Variable("SERVICE_TOKEN", True), infer.Variable("SERVICE_TOKEN", True)), secret_variables=("SERVICE_TOKEN",))
    assert [row.name for row in got.secrets] == ["service-token"]


def test_a_variable_whose_name_cannot_be_a_secrets_is_refused():
    with pytest.raises(SpecError, match="secret"):
        made(variables=(infer.Variable("A_VERY_LONG_VARIABLE_NAME_FOR_A_SERVICE_TOKEN"),))


@pytest.mark.parametrize("fields", [{}, {"allow_hosts": ()}, {"variables": (infer.Variable("X_TOKEN"),)}])
def test_every_field_inference_fills_is_marked_inferred_whatever_it_found(fields):
    """Inference never claims a field is declared: a plugin with no block is floored at high however little it asked for."""
    assert made(**fields).marks == ("directions", "hosts", "scopes", "secrets")


def test_the_known_hosts_that_ship_name_hosts_a_room_can_be_given_and_each_server_once():
    again = infer.KnownHosts.from_dict(json.loads(knownhosts.path().read_text(encoding="utf-8")))
    assert again == KNOWN
    seen = [server for hosts in KNOWN.services for server in hosts.servers]
    assert len(seen) == len(set(seen)) and KNOWN.services


@pytest.mark.parametrize("why, change", {
    "a key it does not name": lambda body: body.update(extra=1),
    "another version": lambda body: body.update(version=2),
    "a suffix": lambda body: body["services"]["github"].update(hosts=["*.github.com"]),
    "an address": lambda body: body["services"]["github"].update(hosts=["203.0.113.7"]),
    "no host": lambda body: body["services"]["github"].update(hosts=[]),
    "a server two services claim": lambda body: body["services"]["google"]["servers"].append(body["services"]["github"]["servers"][0]),
    "a key a service does not name": lambda body: body["services"]["github"].update(legs=["exfil"]),
}.items())
def test_a_list_of_known_hosts_that_is_not_whole_is_refused(why, change):
    body = json.loads(knownhosts.path().read_text(encoding="utf-8"))
    change(body)
    with pytest.raises(ValueError):
        infer.KnownHosts.from_dict(body)


def test_a_known_hosts_file_that_cannot_be_read_is_an_error_and_never_an_empty_list(tmp_path):
    torn = tmp_path / "known-hosts.json"
    torn.write_text("{torn", encoding="utf-8")
    for file in (torn, tmp_path / "not-there.json"):
        with pytest.raises(StoreError):
            knownhosts.load(file)
