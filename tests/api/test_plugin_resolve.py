"""`GET /api/v1/plugins/resolve?name=`: what a registry name would install, read before it is installed."""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.ports import StoreError, Unavailable
from tests.doubles import fresh_db
from tests.plugins.test_registry_resolve import FLEET, NOBODY, OCI, QUIET, WITH_SECRET, Fake, recorded

routes = importlib.import_module("core.api.v1.plugins_resolve")
TOKEN = "the-owners-bearer-not-a-real-secret"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    real = routes.collaborators
    monkeypatch.setattr(routes, "collaborators", lambda: {**real(), "found": Fake()})
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    return client


def resolve(api, name):
    return api.get("/api/v1/plugins/resolve", params={"name": name})


def test_a_name_resolves_to_what_it_would_install_with_its_computed_tier(api):
    got = resolve(api, WITH_SECRET)
    assert got.status_code == 200
    body = got.json()
    assert body["source"] == "registry:ai.2kw/mcp-server" and body["image"] == {"kind": "npm", "ref": "@2kw/ai-mcp-server@8.0.3"}
    assert body["tier"] == "high" and body["inferred"] == ["directions", "hosts", "scopes", "secrets"]
    assert body["secrets"] == [{"name": "ai-2kw-api-key", "kind": "token", "var": "AI_2KW_API_KEY"}]


def test_the_route_is_not_a_plugin_called_resolve_and_a_plugin_page_still_answers_as_before(api):
    assert resolve(api, FLEET).json()["name"] == FLEET
    assert api.get("/api/v1/plugins/not-installed").status_code == 404


@pytest.mark.parametrize(("name", "status", "error"), [
    (NOBODY, 404, "no_such_server"), ("fleet-memory", 400, "bad_name"), ("", 400, "bad_name"), (OCI, 422, "not_installable")])
def test_a_name_that_installs_nothing_is_refused_with_its_sentence(api, name, status, error):
    got = resolve(api, name)
    assert got.status_code == status and got.json()["error"] == error and got.json()["detail"]


def test_a_missing_name_is_a_bad_name_and_not_a_search(api):
    assert api.get("/api/v1/plugins/resolve").status_code == 400


@pytest.mark.parametrize(("failure", "status", "error"), [
    (Unavailable("the sentinel said no"), 503, "registry_unreachable"), (StoreError("the risk profile could not be read"), 503, "store_unreadable")])
def test_a_registry_that_cannot_be_asked_or_a_list_that_cannot_be_read_is_a_503_and_never_an_answer(api, monkeypatch, failure, status, error):
    class Down:
        def record(self, name):
            raise failure

    real = routes.collaborators
    monkeypatch.setattr(routes, "collaborators", lambda: {**real(), "found": Down()} if isinstance(failure, Unavailable)
                        else {**real(), "found": Fake(), "profile": lambda: (_ for _ in ()).throw(failure)})
    got = resolve(api, QUIET)
    assert got.status_code == status and got.json()["error"] == error


def test_the_answer_for_another_server_is_a_502(api, monkeypatch):
    real = routes.collaborators
    monkeypatch.setattr(routes, "collaborators", lambda: {**real(), "found": Fake(**{FLEET: recorded(QUIET)})})
    got = resolve(api, FLEET)
    assert got.status_code == 502 and got.json()["error"] == "registry_answer"


@pytest.mark.anonymous
def test_the_route_is_the_owners_alone(api):
    bare = TestClient(api.app)
    assert bare.get("/api/v1/plugins/resolve", params={"name": QUIET}, headers={"Authorization": ""}).status_code == 401
