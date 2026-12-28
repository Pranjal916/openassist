"""An install by registry name resolves one exact name through the edge and reads its `server.json`."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.plugins.adapters import registry as edge
from core.plugins.adapters import riskprofile
from core.plugins.app import resolve
from core.plugins.domain import infer, registry, risk
from core.plugins.domain.infer import KnownHosts, Service
from core.plugins.domain.registry import ResolveError
from core.plugins.domain.workload_spec import Tier
from core.plugins.ports import Unavailable
from core.security import capability, turn
from tests.security.attacks import attack

PROFILE = riskprofile.load()
HERE = Path(__file__).parent / "registry"
REPO = Path(__file__).resolve().parents[2]
WITH_SECRET, QUIET, REMOTE_ONLY, OCI, PYPI, ARGUMENTS, FLEET = (
    "ai.2kw/mcp-server", "ai.adeu/adeu", "ac.snag/snag", "io.github.github/github-mcp-server",
    "io.github.taylorwilsdon/workspace-mcp", "ai.aquex/stage1", "ai.rcll/fleet-memory")
NOBODY = "io.github.nobody/not-a-server"


def recorded(name: str) -> dict[str, Any]:
    return json.loads((HERE / (name.replace("/", "_") + ".json")).read_text(encoding="utf-8"))


def changed(name: str, edit) -> dict[str, Any]:
    """A recorded record with one field changed: a shape the registry has not published, made from one it has."""
    answer = copy.deepcopy(recorded(name))
    edit(answer["server"])
    return answer


class Fake:
    """The registry's answers by name; the ones a test overrides are served as given. It records every name it was asked."""

    def __init__(self, **answers: Any) -> None:
        self.answers, self.asked = answers, []

    def record(self, name: str) -> Mapping[str, Any] | None:
        self.asked.append(name)
        if name in self.answers:
            return self.answers[name]
        return None if name == NOBODY else recorded(name)


NO_HOSTS = KnownHosts(())


def resolved(name: str, fake: Fake | None = None, known: KnownHosts = NO_HOSTS) -> dict[str, Any]:
    return resolve.resolve(name, fake or Fake(), known, PROFILE)


def refused(name: str, fake: Fake | None = None) -> ResolveError:
    with pytest.raises(ResolveError) as why:
        resolved(name, fake)
    return why.value


def test_a_name_the_registry_has_no_record_of_is_nothing_by_that_name():
    got = refused(NOBODY)
    assert (got.code, str(got)) == ("not_found", "Nothing by that name.")


def test_an_answer_for_another_server_than_the_one_asked_installs_nothing():
    """The registry matches by name and the name is what the owner typed: a record under another name (a neighbour, another case, a redirect)
    is refused, never installed because it was near."""
    other = recorded(QUIET)
    for answer in (other, {**other, "server": {**other["server"], "name": QUIET.upper()}}):
        assert refused(WITH_SECRET, Fake(**{WITH_SECRET: answer})).code == "different_server"
    for not_a_record in ({}, {"server": []}, {"server": {"name": WITH_SECRET}}, {"servers": [recorded(WITH_SECRET)["server"]]}):
        assert refused(WITH_SECRET, Fake(**{WITH_SECRET: not_a_record})).code == "different_server"


def test_a_record_that_lists_two_npm_packages_is_ambiguous_and_installs_neither():
    """A copy of the recorded 2kw record with a second npm package: nothing in it says which one the name means."""
    def two(server):
        server["packages"].append({**server["packages"][0], "identifier": "@2kw/other-server"})
    got = refused(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, two)}))
    assert got.code == "ambiguous" and "none is installed" in str(got)


@pytest.mark.parametrize("name", ["", "fleet-memory", "ai.rcll", "ai.rcll/", "/fleet-memory", "ai.rcll/fleet-memory/", "a/b/c", "../x/y",
                                  "ai.rcll/..", ".rcll/x", "ai.rcll/.x", "ai.rcll/fleet memory", "ai.rcll/fleet\nmemory", "ai.rcll%2Ffleet-memory",
                                  "ai.rcll/fleet-memory?x=1", "ai.rcll/fleet-memory#x", "ai.rcll\\fleet-memory", "ai.rcll/flé", "a/" + "b" * 200,
                                  "registry:ai.rcll/fleet-memory", "https://registry.modelcontextprotocol.io/v0.1/servers", "*", "ai.*/x"])
def test_a_string_that_is_not_a_registry_name_is_refused_before_the_registry_is_asked(name):
    fake = Fake()
    got = refused(name, fake)
    assert got.code == "bad_name" and "Nothing is searched for" in str(got)
    assert fake.asked == []
    with pytest.raises(ResolveError):
        registry.record_url(name)


@attack("rt-57")
def test_the_only_url_a_name_is_read_at_is_the_registrys_record_of_it_and_the_sentinels_row_admits_exactly_that():
    """The shape the sentinel's `plugin-install` row admits and the shape this builds are one."""
    policy = json.loads((REPO / "config/policy.json").read_text(encoding="utf-8"))
    (row,) = [row for row in policy["jobs"]["plugin-install"]["outbound"] if row["tool"] == edge.TOOL]
    host = policy["tool_hosts"][row["tool"]]
    assert "query" not in row, "a record is read with no query"
    assert (row["tool"], row["method"], host) == (edge.TOOL, "GET", registry.HOST)
    for name in ("ai.rcll/fleet-memory", "io.github.github/github-mcp-server", "A.b-c/D_e.f-g", "x/y", "a" * 100 + "/" + "b" * 99):
        url = registry.record_url(name)
        scheme, _, rest = url.partition("://")
        authority, _, path = rest.partition("/")
        assert (scheme, authority) == ("https", host) and "?" not in url and "#" not in url and "%2F" in path
        assert re.fullmatch(row["path"], "/" + path), name
        assert path.count("/") == 4, "the name's slash is escaped: the registry reads it as one segment"


def test_a_secret_or_header_never_leaves_with_the_read_and_it_asks_for_latest_and_nothing_else():
    assert registry.record_url(FLEET) == "https://registry.modelcontextprotocol.io/v0.1/servers/ai.rcll%2Ffleet-memory/versions/latest"


def test_an_npm_server_resolves_to_its_package_at_the_exact_version_the_record_names():
    got = resolved(WITH_SECRET)
    assert got["source"] == "registry:ai.2kw/mcp-server" and got["name"] == WITH_SECRET and got["version"] == "8.0.3"
    assert got["image"] == {"kind": "npm", "ref": "@2kw/ai-mcp-server@8.0.3"}
    assert got["status"] == "active" and got["digest"].startswith("sha256:") and len(got["digest"]) == len("sha256:") + 64
    assert got["variables"] == [{"name": "AI_2KW_API_KEY", "secret": True, "required": True},
                                {"name": "AI_2KW_BASE_URL", "secret": False, "required": False},
                                {"name": "AI_2KW_MEMORY", "secret": False, "required": False}]


def test_a_scoped_and_an_unscoped_package_both_pin():
    assert resolved(QUIET)["image"] == {"kind": "npm", "ref": "@adeu/mcp-server@1.7.1"}
    assert resolved(FLEET)["image"] == {"kind": "npm", "ref": "fleet-memory-mcp@0.1.0"}


@pytest.mark.parametrize("version", ["latest", "^1.7.1", "~1.7", "1.7", ">=1.0.0", "1.x", "1.7.1 ", "", "1.7.1 || 2.0.0"])
def test_a_package_that_is_not_at_one_exact_version_is_not_installed(version):
    def edit(server):
        server["packages"][0]["version"] = version
    got = refused(QUIET, Fake(**{QUIET: changed(QUIET, edit)}))
    assert got.code == "not_installable" and "one exact version" in str(got)


@pytest.mark.parametrize("field, value", [("identifier", 7), ("identifier", None), ("identifier", ["a"]), ("version", 1), ("version", None)])
def test_a_package_whose_name_or_version_is_not_text_is_not_installed(field, value):
    def edit(server):
        server["packages"][0][field] = value
    got = refused(QUIET, Fake(**{QUIET: changed(QUIET, edit)}))
    assert got.code == "not_installable" and "no name or version" in str(got)


def test_a_prerelease_is_one_exact_version_a_plugin_cannot_record_and_is_not_installed():
    """The pin could hold `1.7.1-beta.2`, but the spec's version is numbers (`workload_spec.VERSION`), so the install would fail late."""
    def edit(server):
        server["packages"][0]["version"] = "1.7.1-beta.2"
    got = refused(QUIET, Fake(**{QUIET: changed(QUIET, edit)}))
    assert got.code == "not_installable" and "prerelease" in str(got)


@pytest.mark.parametrize("base", ["https://evil.example", "http://registry.npmjs.org", "https://registry.npmjs.org.evil.example",
                                  "https://registry.npmjs.org:8443", "https://registry.yarnpkg.com", 7, ""])
def test_a_package_on_another_registry_than_npms_is_not_installed(base):
    """The build reaches npm's host alone, and a record that names another is refused rather than fetched from there."""
    def edit(server):
        server["packages"][0]["registryBaseUrl"] = base
    got = refused(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, edit)}))
    assert got.code == "not_installable" and "npm registry" in str(got)


def test_npms_own_base_url_with_or_without_a_slash_is_npm():
    def edit(server):
        server["packages"][0]["registryBaseUrl"] = "https://registry.npmjs.org/"
    assert resolved(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, edit)}))["image"]["kind"] == "npm"


def test_every_other_shape_of_server_names_what_it_is_and_installs_nothing():
    kinds = {OCI: "oci", PYPI: "pypi"}
    for name, kind in kinds.items():
        got = refused(name)
        assert got.code == "not_installable" and kind in str(got) and "only an npm server" in str(got)
    assert "runs elsewhere" in str(refused(REMOTE_ONLY))


def test_a_server_that_does_not_speak_stdio_is_not_installed():
    def edit(server):
        server["packages"][0]["transport"] = {"type": "streamable-http", "url": "https://x.example/mcp"}
    assert "standard input" in str(refused(QUIET, Fake(**{QUIET: changed(QUIET, edit)})))


def test_a_runtime_other_than_node_is_not_installed_and_npx_and_node_are():
    for hint, ok in (("npx", True), ("node", True), ("bunx", False), ("uvx", False)):
        def edit(server, hint=hint):
            server["packages"][0]["runtimeHint"] = hint
        fake = Fake(**{QUIET: changed(QUIET, edit)})
        if ok:
            assert resolved(QUIET, fake)["image"]["kind"] == "npm"
        else:
            assert "runtime other than Node" in str(refused(QUIET, fake))


def test_runtime_arguments_and_a_required_argument_with_no_value_are_not_guessed():
    """The recorded stage1 record asks for npx's `-y --package` and for an `--out` only the owner could give."""
    got = refused(ARGUMENTS)
    assert got.code == "not_installable" and "runtime arguments" in str(got)

    def without_runtime(server):
        del server["packages"][0]["runtimeArguments"]
    assert "only you could give" in str(refused(ARGUMENTS, Fake(**{ARGUMENTS: changed(ARGUMENTS, without_runtime)})))


def test_a_required_flag_is_carried_bare_a_required_default_is_the_value_and_a_required_word_only_you_could_give_refuses():
    def answer(*arguments):
        def edit(server):
            server["packages"][0].pop("runtimeArguments")
            server["packages"][0]["packageArguments"] = list(arguments)
        return changed(ARGUMENTS, edit)

    flag = {"type": "named", "name": "--stdio", "isRequired": True, "format": "boolean"}
    assert registry.parse(ARGUMENTS, answer(flag)).arguments == ("--stdio",)
    default = {"type": "named", "name": "--mode", "isRequired": True, "default": "read"}
    assert registry.parse(ARGUMENTS, answer(default)).arguments == ("--mode", "read")
    assert registry.parse(ARGUMENTS, answer({**default, "isRequired": False})).arguments == ()
    for owners in ({"type": "named", "name": "--out", "isRequired": True, "format": "filepath"},
                   {"type": "positional", "isRequired": True}, {"type": "named", "name": "--out", "isRequired": True}):
        assert "only you could give" in str(refused(ARGUMENTS, Fake(**{ARGUMENTS: answer(owners)})))


def test_fixed_arguments_are_carried_in_order_and_an_optional_one_with_no_value_is_left_out():
    def edit(server):
        package = server["packages"][0]
        package.pop("runtimeArguments")
        package["packageArguments"] = [{"type": "positional", "value": "mcp"}, {"type": "named", "name": "--profile", "value": "inbox"},
                                       {"type": "named", "name": "--out", "description": "optional"}]
    server = registry.parse(ARGUMENTS, changed(ARGUMENTS, edit))
    assert server.arguments == ("mcp", "--profile", "inbox")


@pytest.mark.parametrize("argument", [{"type": "positional", "value": "{token}"}, {"type": "positional", "value": "a\nb"},
                                      {"type": "named", "name": "--x", "value": "{{account}}"}, {"type": "flag", "value": "x"},
                                      {"type": "positional", "value": "x" * 300}, {"type": "named", "value": "inbox"},
                                      {"type": "named", "name": 7, "value": "inbox"}, {"type": "named", "name": "", "value": "inbox"}])
def test_an_argument_a_room_cannot_be_started_with_is_not_installed(argument):
    def edit(server):
        server["packages"][0].pop("runtimeArguments")
        server["packages"][0]["packageArguments"] = [argument]
    assert refused(ARGUMENTS, Fake(**{ARGUMENTS: changed(ARGUMENTS, edit)})).code == "not_installable"


@pytest.mark.parametrize("variable", [{"name": "HTTPS_PROXY"}, {"name": "bad name"}, {"name": "A\nB"}, {"name": 7}, {},
                                      {"name": "OK", "isSecret": "yes"}])
def test_a_variable_a_room_cannot_set_or_that_is_not_described_as_the_registry_does_is_not_installed(variable):
    def edit(server):
        server["packages"][0]["environmentVariables"] = [variable]
    assert refused(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, edit)})).code == "not_installable"


def test_the_values_a_record_fixes_for_its_variables_are_carried_and_a_secret_is_given_none():
    def edit(server):
        server["packages"][0]["environmentVariables"] = [
            {"name": "MODE", "value": "stdio"}, {"name": "LEVEL", "default": "info"}, {"name": "REGION", "isRequired": True, "default": "eu"},
            {"name": "API_TOKEN", "isSecret": True, "value": "{token}"}, {"name": "OPEN", "isRequired": False}]
    got = registry.parse(WITH_SECRET, changed(WITH_SECRET, edit))
    assert {o.name: o.value for o in got.variables} == {"MODE": "stdio", "LEVEL": "", "REGION": "eu", "API_TOKEN": "", "OPEN": ""}


@pytest.mark.parametrize("value", ["{token}", "a\nb", "x" * 300, 7, ["a"]])
def test_a_fixed_value_a_room_cannot_be_started_with_is_not_installed(value):
    def edit(server):
        server["packages"][0]["environmentVariables"] = [{"name": "MODE", "value": value}]
    assert refused(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, edit)})).code == "not_installable"


def test_a_required_variable_that_is_not_a_secret_and_has_no_value_is_the_owners_to_give_and_is_not_installed():
    def edit(server):
        server["packages"][0]["environmentVariables"] = [{"name": "REGION", "isRequired": True}]
    got = refused(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, edit)}))
    assert got.code == "not_installable" and "REGION" in str(got) and "only you could give" in str(got)

    def secret(server):
        server["packages"][0]["environmentVariables"] = [{"name": "REGION_KEY", "isRequired": True}]
    assert resolved(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, secret)}))["secrets"][0]["var"] == "REGION_KEY"


def test_a_deleted_server_is_not_installed_and_a_deprecated_one_says_so():
    for status, code in (("deleted", "not_installable"), ("deprecated", None)):
        answer = copy.deepcopy(recorded(QUIET))
        answer["_meta"]["io.modelcontextprotocol.registry/official"]["status"] = status
        if code:
            assert refused(QUIET, Fake(**{QUIET: answer})).code == code
        else:
            assert resolved(QUIET, Fake(**{QUIET: answer}))["status"] == "deprecated"


def test_the_source_digest_is_the_records_and_not_the_registrys_bookkeeping():
    first = resolved(QUIET)["digest"]
    touched = copy.deepcopy(recorded(QUIET))
    touched["_meta"]["io.modelcontextprotocol.registry/official"]["updatedAt"] = "2027-01-01T00:00:00Z"
    assert resolved(QUIET, Fake(**{QUIET: touched}))["digest"] == first

    def edit(server):
        server["packages"][0]["version"] = "1.7.2"
    assert resolved(QUIET, Fake(**{QUIET: changed(QUIET, edit)}))["digest"] != first


def test_a_registry_entry_has_every_field_inferred_and_scores_high_by_the_floor_whatever_the_rows_say():
    got = resolved(WITH_SECRET)
    assert got["inferred"] == list(infer.MARKS) and got["dependencies_reviewed"] is False
    assert got["hosts"] == [] and got["hosts_from"] == "none"
    assert got["secrets"] == [{"name": "ai-2kw-api-key", "kind": "token", "var": "AI_2KW_API_KEY"}]
    assert got["tier"] == "high" and got["tier_reason"].startswith("directions, hosts, scopes, secrets inferred, not declared")
    lenient = risk.Profile((risk.Row("everything", (), Tier.LOW, "no rule applies"),), 365)
    assert resolve.resolve(WITH_SECRET, Fake(), NO_HOSTS, lenient)["tier"] == "high"
    assert resolve.resolve(WITH_SECRET, Fake(), NO_HOSTS, lenient)["tier_floored"] is True


def test_a_secret_is_what_the_record_flags_and_a_variable_that_only_looks_like_one_is_too():
    def edit(server):
        server["packages"][0]["environmentVariables"] = [{"name": "PLAIN"}, {"name": "SERVICE_PASSWORD"}, {"name": "FLAGGED", "isSecret": True}]
    got = resolved(WITH_SECRET, Fake(**{WITH_SECRET: changed(WITH_SECRET, edit)}))
    assert [s["var"] for s in got["secrets"]] == ["FLAGGED", "SERVICE_PASSWORD"] and [v["secret"] for v in got["variables"]] == [False, False, True]


def test_hosts_come_from_the_known_list_by_the_whole_registry_name_and_from_nowhere_else():
    known = KnownHosts((Service("fleet", ("api.fleet.example",), (FLEET,)),))
    assert resolved(FLEET, known=known)["hosts"] == ["api.fleet.example"] and resolved(FLEET, known=known)["hosts_from"] == "known"
    assert resolved(QUIET, known=known)["hosts"] == []


def test_the_words_of_the_record_reach_a_person_as_one_printable_line():
    def edit(server):
        server["title"], server["description"] = "A\x1b[31m title", "first line\nsecond line " + "x" * 400
        server["repository"] = {"url": "javascript:alert(1)"}
    got = resolved(QUIET, Fake(**{QUIET: changed(QUIET, edit)}))
    assert got["title"] == "A[31m title" and "\n" not in got["description"] and len(got["description"]) <= 160 and got["repository"] == ""
    assert resolved(FLEET)["repository"] == "https://github.com/Holetron-lab/fleet-memory"


class Edge:
    """The sentinel's `/execute` and the turn it asks for: what the console sends, and what the sentinel answers."""

    def __init__(self, **run: Any) -> None:
        self.run = {"ran": True, "status": 200, "content_type": "application/json; charset=utf-8", "dropped": 0, "timed_out": False, "body": json.dumps(recorded(QUIET)), "not_run": "",
                    "decision": SimpleNamespace(rule="allowed"), **run}
        self.sent: list[dict[str, Any]] = []
        self.begun: list[tuple[str, dict[str, Any]]] = []
        self.ended: list[str] = []
        self.held = "the-install-capability"
        self.in_flight: list[str] = []

    def begin(self, trace: str, **kwargs: Any) -> str:
        self.begun.append((trace, kwargs))
        return self.held

    def end(self, trace: str) -> None:
        self.ended.append(trace)

    def execute(self, **call: Any) -> Any:
        self.in_flight.append(capability.current())
        self.sent.append(call)
        return SimpleNamespace(**self.run)

    def registry(self) -> edge.EdgeRegistry:
        return edge.EdgeRegistry(self.begin, self.end, self.execute)


def test_the_read_is_one_get_for_the_exact_url_made_as_the_install_job_under_its_own_capability_and_the_turn_ends():
    world = Edge()
    assert world.registry().record(QUIET) == recorded(QUIET)
    (trace, kwargs), = world.begun
    (call,) = world.sent
    assert trace.startswith("plugin-resolve:") and kwargs == {"job": "plugin-install"} and world.ended == [trace]
    assert call["tool"] == "registry_get" and call["declared_tools"] == ["registry_get"] and call["trace_id"] == trace
    assert call["tool_input"] == {"url": registry.record_url(QUIET), "method": "GET"} and call["unattended"] is True
    assert world.in_flight == ["the-install-capability"] and capability.current() == ""


def test_a_404_is_no_such_server_and_any_other_status_is_the_registry_not_answering():
    assert Edge(status=404, body=(HERE / "not_found.json").read_text()).registry().record(NOBODY) is None
    for status in (301, 400, 403, 429, 500, 503):
        with pytest.raises(Unavailable, match=str(status)):
            Edge(status=status).registry().record(QUIET)


@pytest.mark.parametrize("run", [{"dropped": 3}, {"timed_out": True}, {"body": "x" * (edge.BODY_MAX + 1)}, {"body": "not json"}, {"body": "[]"},
                                 {"body": ""}, {"ran": False, "not_run": "dispatch_failed"}, {"content_type": "text/html"},
                                 {"content_type": ""}, {"content_type": "application/jsonp"}, {"body": "[" * 100_000}])
def test_an_answer_that_is_cut_short_too_large_or_not_a_record_is_unavailable_and_never_read_as_a_server(run):
    with pytest.raises(Unavailable):
        Edge(**run).registry().record(QUIET)


@pytest.mark.parametrize("kind", ["application/json", "application/json; charset=utf-8", "Application/JSON", "application/problem+json"])
def test_a_json_answer_is_read_whatever_its_charset(kind):
    assert Edge(content_type=kind).registry().record(QUIET)["server"]["name"] == QUIET


def test_a_refusal_by_the_sentinel_says_which_rule_and_still_ends_the_turn():
    world = Edge(ran=False, decision=SimpleNamespace(rule="egress-not-allowlisted"))
    with pytest.raises(Unavailable, match="egress-not-allowlisted"):
        world.registry().record(QUIET)
    assert len(world.ended) == 1


def test_a_turn_that_cannot_be_minted_asks_nothing_and_a_read_that_raises_still_ends_its_turn():
    def refuse(trace, **_):
        raise turn.MintRefused("the sentinel said no")

    with pytest.raises(Unavailable, match="said no"):
        edge.EdgeRegistry(refuse, lambda _: None, lambda **_: pytest.fail("asked")).record(QUIET)
    world = Edge()
    world.held = ""
    with pytest.raises(Unavailable, match="no sentinel bearer"):
        world.registry().record(QUIET)
    assert world.sent == []

    class Boom(Edge):
        def execute(self, **call: Any) -> Any:
            raise RuntimeError("the socket broke")

    boom = Boom()
    with pytest.raises(RuntimeError):
        boom.registry().record(QUIET)
    assert len(boom.ended) == 1 and capability.current() == ""


def test_a_name_that_is_not_a_registry_name_asks_for_no_turn_at_all():
    world = Edge()
    with pytest.raises(ResolveError):
        world.registry().record("../x/y")
    assert world.begun == [] and world.sent == []
