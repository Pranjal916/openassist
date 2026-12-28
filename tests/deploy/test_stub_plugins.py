"""The stub's `mcp-call:` ask is one call to a plugin's tool, and its registry answers the one record a journey installs by name, over TLS,
under the registry's own name on the edge's network and nowhere else."""
from __future__ import annotations

import importlib.util
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from core.plugins.domain import registry
from tests.deploy import journey_view

REPO = Path(__file__).resolve().parents[2]


def _stub():
    spec = importlib.util.spec_from_file_location("stub_provider", REPO / "deploy" / "stub_provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _asking(text, *more):
    return [{"role": "user", "content": text}, *more]


def test_mcp_call_names_the_tool_the_model_sees_and_hands_its_arguments_on_as_a_json_string():
    ask = 'mcp-call: mcp__filesystem__write_file {"path": "/mnt/a.txt", "content": "two words"}'
    (call,) = _stub()._tool_call(_asking(ask))
    assert call["function"]["name"] == "mcp__filesystem__write_file"
    assert json.loads(call["function"]["arguments"]) == {"path": "/mnt/a.txt", "content": "two words"}
    assert isinstance(call["function"]["arguments"], str)


def test_every_mcp_call_has_an_id_of_its_own_because_the_id_is_its_span_in_the_gateways_log():
    stub = _stub()
    ids = {stub._tool_call(_asking('mcp-call: mcp__filesystem__list_directory {"path": "/mnt"}'))[0]["id"] for _ in range(5)}
    assert len(ids) == 5 and all(i.startswith("call-mcp-") for i in ids)


def test_mcp_call_is_asked_once_and_the_result_is_answered_in_words():
    done = _asking('mcp-call: mcp__filesystem__list_directory {"path": "/mnt"}', {"role": "tool", "content": "a.txt"})
    assert _stub()._tool_call(done) is None


@pytest.mark.parametrize("ask", ["mcp-call: bash {}", "mcp-call: mcp__filesystem__read_text_file not json", "mcp-call: mcp__filesystem__x [1]", "mcp-call:"])
def test_a_line_that_names_no_plugin_tool_or_no_json_object_asks_for_nothing(ask):
    assert _stub()._tool_call(_asking(ask)) is None


def test_a_bare_tool_name_is_a_call_with_no_arguments():
    (call,) = _stub()._tool_call(_asking("mcp-call: mcp__filesystem__list_allowed_directories"))
    assert json.loads(call["function"]["arguments"]) == {}


# ------------------------------------------------------------------------------------------------ the registry

def test_the_record_is_one_the_product_parses_to_a_real_npm_package_at_the_version_latest_names():
    stub = _stub()
    for version in stub.REGISTRY_VERSIONS:
        stub._publish(f"publish-registry: {version}")
        found = registry.parse(stub.REGISTRY_NAME, stub._registry_record())
        assert found.image.ref == f"{stub.REGISTRY_PACKAGE}@{version}" and found.version == version


def test_the_vaulted_record_asks_for_a_secret_the_install_makes_a_typed_token_of_and_stays_at_the_first_version():
    from core.plugins.domain import infer

    stub = _stub()
    stub._publish(f"publish-registry: {stub.REGISTRY_VERSIONS[1]}")
    found = registry.parse(stub.REGISTRY_VAULTED, stub._registry_record(stub.REGISTRY_VAULTED))
    assert found.version == stub.REGISTRY_VERSIONS[0] and [(o.name, o.secret, o.required) for o in found.variables] == [(stub.REGISTRY_SECRET_VARIABLE, True, True)]
    (row,) = infer.infer(registry.described(found), infer.KnownHosts(())).secrets
    assert (row.name, row.kind.value, row.var) == ("journey-api-token", "token", stub.REGISTRY_SECRET_VARIABLE)


def test_a_version_the_stub_does_not_hold_changes_nothing_and_the_first_is_latest_until_one_is_published():
    stub = _stub()
    assert stub._registry_record()["server"]["version"] == stub.REGISTRY_VERSIONS[0]
    stub._publish("publish-registry: 9.9.9")
    assert stub._registry_record()["server"]["version"] == stub.REGISTRY_VERSIONS[0]
    stub._publish(f"please publish-registry: {stub.REGISTRY_VERSIONS[1]} now")
    assert stub._registry_record()["server"]["version"] == stub.REGISTRY_VERSIONS[1]


def test_the_registry_serves_the_url_the_product_builds_and_nothing_else():
    stub = _stub()
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Registry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        path = registry.record_url(stub.REGISTRY_NAME).removeprefix(f"https://{registry.HOST}")
        with urllib.request.urlopen(base + path, timeout=5) as got:
            assert got.status == 200 and got.headers["Content-Type"] == "application/json"
            assert registry.parse(stub.REGISTRY_NAME, json.load(got)).name == stub.REGISTRY_NAME
        path = registry.record_url(stub.REGISTRY_VAULTED).removeprefix(f"https://{registry.HOST}")
        with urllib.request.urlopen(base + path, timeout=5) as got:
            assert registry.parse(stub.REGISTRY_VAULTED, json.load(got)).name == stub.REGISTRY_VAULTED
        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(base + "/v0.1/servers/io.github.other%2Fserver/versions/latest", timeout=5)
        assert missing.value.code == 404
    finally:
        server.shutdown()


def test_no_key_in_the_pem_means_no_registry_and_the_policys_own_file_is_no_key(tmp_path):
    stub = _stub()
    assert stub.serve_registry(str(REPO / "config" / "policy.json")) is False
    assert stub.serve_registry(str(tmp_path / "absent.pem")) is False


# ------------------------------------------------------------------------------------- the certificate for the edge

def _journey():
    return journey_view.load()


def test_the_registry_is_served_over_tls_with_the_certificate_the_edge_is_told_to_trust(tmp_path):
    """The whole arrangement but the network: the stub serves with the PEM, and a client whose only roots are the edge's trust file (the
    certificate in it) verifies the registry's NAME. A certificate for another name, or a client without the file, is refused."""
    import shutil
    import ssl

    if shutil.which("openssl") is None:
        pytest.skip("no openssl on this machine")
    J, stub = _journey(), _stub()
    env = J.write_journey_tls(tmp_path)
    assert set(env) == {"OPENASSIST_JOURNEY_REGISTRY_PEM", "OPENASSIST_JOURNEY_EDGE_ROOTS", "OPENASSIST_JOURNEY_EDGE_SSL_CERT_FILE"}
    assert env["OPENASSIST_JOURNEY_EDGE_SSL_CERT_FILE"] == "/app/journey-roots.pem"
    pem = Path(env["OPENASSIST_JOURNEY_REGISTRY_PEM"])
    assert "PRIVATE KEY" in pem.read_text(encoding="utf-8") and oct(pem.stat().st_mode & 0o777) == "0o644"

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.Registry)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        trusting = ssl.create_default_context(cafile=env["OPENASSIST_JOURNEY_EDGE_ROOTS"])
        # `localhost` stands for the alias the edge finds the stub under: the connection goes to the loopback, the name checked is the registry's.
        raw = trusting.wrap_socket(socket.create_connection(("127.0.0.1", server.server_port), timeout=5), server_hostname=J.REGISTRY_HOST)
        assert raw.getpeercert()["subjectAltName"] == (("DNS", J.REGISTRY_HOST),)
        raw.close()
        with pytest.raises(ssl.SSLCertVerificationError):
            ssl.create_default_context().wrap_socket(socket.create_connection(("127.0.0.1", server.server_port), timeout=5), server_hostname=J.REGISTRY_HOST)
        with pytest.raises(ssl.SSLCertVerificationError):
            trusting.wrap_socket(socket.create_connection(("127.0.0.1", server.server_port), timeout=5), server_hostname="registry.npmjs.org")
    finally:
        server.shutdown()


def test_a_guest_without_openssl_writes_no_certificate_and_returns_no_variables(tmp_path, monkeypatch):
    """The docstring's promise: no `openssl` on the guest is not a crash. `write_journey_tls` returns `{}` and leaves no key or certificate."""
    J = _journey()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert J.write_journey_tls(tmp_path) == {}
    assert not (tmp_path / "tls" / "registry.key").exists() and not (tmp_path / "tls" / "registry.pem").exists()


def test_the_compose_variables_reach_every_compose_call_and_a_run_that_wrote_none_adds_none():
    J = _journey()
    assert J._policy_env() == {}
    J.JOURNEY_TLS = {"OPENASSIST_JOURNEY_REGISTRY_PEM": "/h/tls/registry.pem"}
    J.JOURNEY_POLICY = Path("/h/policy/policy.json")
    assert J._policy_env() == {"OPENASSIST_JOURNEY_POLICY": "/h/policy/policy.json", "OPENASSIST_JOURNEY_REGISTRY_PEM": "/h/tls/registry.pem"}


def test_the_registrys_name_is_the_stubs_on_the_edges_network_alone_and_the_product_file_knows_none_of_it():
    from tests.deploy.test_compose import _compose, _override

    stub, edge = _override()["services"]["stub"], _override()["services"]["edge"]
    name = "registry.modelcontextprotocol.io"
    assert name in stub["networks"]["egress"]["aliases"]
    assert name not in (stub["networks"]["trusted"] or {}).get("aliases", [])
    assert name in edge["environment"]["OPENASSIST_JOURNEY_PRIVATE_HOST"].split(",")
    # Unset, the edge keeps the roots its image carries: a journey that wrote no certificate does not break an https fetch.
    assert edge["environment"]["SSL_CERT_FILE"] == "${OPENASSIST_JOURNEY_EDGE_SSL_CERT_FILE:-}"
    product = json.dumps(_compose())
    assert name not in product and "SSL_CERT_FILE" not in product and "journey_registry_pem" not in product
    assert "registry_pem" in json.dumps(_override()["configs"]) and "edge_roots" in json.dumps(_override()["configs"])
