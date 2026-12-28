"""`GET /plugins/{name}/removal` and `DELETE /plugins/{name}`: what removing a plugin does."""

from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd as hostd_client
from core.plugins.adapters import policystore
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.plugins.ports import Room
from core.rooms.domain.ticket import wire_name
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.plugins.test_uninstall import GOOGLE, Grants, Rooms, Sentinel

remove_routes = importlib.import_module("core.api.v1.plugins_remove")
COLLABORATORS = remove_routes.collaborators
TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Stand:
    def __init__(self) -> None:
        self.rooms, self.grants, self.sentinel = Rooms(), Grants(), Sentinel()


@pytest.fixture
def stand() -> Stand:
    return Stand()


@pytest.fixture
def api(tmp_path, monkeypatch, stand):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    monkeypatch.setattr(remove_routes, "collaborators", lambda path: {
        **COLLABORATORS(path), "rooms": stand.rooms, "grants": stand.grants, "sentinel": stand.sentinel})
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def install(name: str = "widgets", *secrets: dict) -> None:
    spec = WorkloadSpec.from_dict({**widgets.spec_dict(name), "secrets": list(secrets), "secret_names": [row["name"] for row in secrets]})
    policystore.files().install(spec, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)


@pytest.mark.anonymous
@pytest.mark.parametrize(("method", "path"), [("get", "/api/v1/plugins/widgets/removal"), ("delete", "/api/v1/plugins/widgets")])
def test_neither_needs_less_than_the_owners_bearer(api, stand, method, path):
    install()
    assert getattr(TestClient(api.app), method)(path).status_code == 401
    assert policystore.files().read("widgets") is not None and stand.rooms.stopped == []


def test_the_read_names_what_goes_and_what_stays_and_changes_nothing(api, stand):
    install("widgets", GOOGLE)
    stand.rooms.live["widgets"] = [Room("0000000000000001", False)]

    reply = api.get("/api/v1/plugins/widgets/removal")

    assert reply.status_code == 200
    body = reply.json()
    assert body["name"] == "widgets" and body["blocked"] is None
    assert [line["kind"] for line in body["goes"]] == ["room", "files", "image", "grant"]
    assert [line["kind"] for line in body["stays"]][:1] == ["audit"] and all(line["says"] for line in body["goes"] + body["stays"])
    assert policystore.files().read("widgets") is not None and stand.rooms.stopped == [] and stand.grants.withdrawn == []
    assert api.get("/api/v1/plugins/widgets/removal").json() == body, "asking twice answers the same"


def test_the_delete_does_what_the_read_said_and_the_plugin_is_gone_from_the_pages(api, stand):
    install("widgets", GOOGLE)
    stand.rooms.live["widgets"] = [Room("0000000000000001", False)]
    read = api.get("/api/v1/plugins/widgets/removal").json()

    reply = api.delete("/api/v1/plugins/widgets")

    assert reply.status_code == 200
    body = reply.json()
    assert body["removed"] is True and body["left"] == [] and body["goes"] == read["goes"] and body["stays"] == read["stays"]
    assert stand.rooms.stopped == ["0000000000000001"] and stand.grants.withdrawn == ["google"] and stand.sentinel.reloads == 1
    assert [row["name"] for row in api.get("/api/v1/plugins").json()] == []
    assert api.get("/api/v1/plugins/widgets").status_code == 404
    assert api.delete("/api/v1/plugins/widgets").status_code == 404, "a second removal finds nothing"


def test_a_running_call_is_a_409_and_the_plugin_stays_as_it_was(api, stand):
    install("widgets")
    stand.rooms.live["widgets"] = [Room("0000000000000001", True)]

    refused = api.delete("/api/v1/plugins/widgets")

    assert refused.status_code == 409 and refused.json()["error"] == "call_running" and "running" in refused.json()["detail"]
    assert policystore.files().read("widgets") is not None and stand.rooms.stopped == []
    assert api.get("/api/v1/plugins/widgets/removal").json()["blocked"]["code"] == "call_running"


def test_a_broker_that_does_not_answer_is_a_503_and_the_plugin_stays(api, stand):
    install("widgets")
    stand.rooms.down = True
    refused = api.delete("/api/v1/plugins/widgets")
    assert refused.status_code == 503 and refused.json()["error"] == "rooms_unreachable"
    assert policystore.files().read("widgets") is not None
    assert api.get("/api/v1/plugins/widgets/removal").status_code == 503


@pytest.mark.parametrize("method", ["get", "delete"])
def test_a_plugin_that_is_not_installed_is_a_404(api, method):
    path = "/api/v1/plugins/gadgets/removal" if method == "get" else "/api/v1/plugins/gadgets"
    reply = getattr(api, method)(path)
    assert reply.status_code == 404 and reply.json()["error"] == "no_such_plugin"


def test_the_history_of_its_calls_stays_in_the_audit_record_after_the_plugin_is_gone(api, tmp_path):
    install("widgets")
    day = datetime.now(UTC).strftime("%Y%m%d")
    row = {"trace_id": "t1", "tool": wire_name("widgets", "get_me"), "ns": "work", "rule": "allowed", "decision": "allow", "ts_ms": 100}
    (tmp_path / "audit" / f"gateway-{day}.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    before = (tmp_path / "audit" / f"gateway-{day}.jsonl").read_bytes()

    assert api.delete("/api/v1/plugins/widgets").status_code == 200

    assert (tmp_path / "audit" / f"gateway-{day}.jsonl").read_bytes() == before
    kept = api.get("/api/v1/audit", params={"plugin": "widgets"}).json()
    assert kept["total"] == 1 and kept["lines"][0]["trace_id"] == "t1"


def test_the_read_asks_hostd_by_get_alone_and_the_delete_withdraws_by_the_one_post(api, stand, monkeypatch):
    """What a removal would do is a question and hostd is asked it as one: a read of the withdrawal, never the route that withdraws."""
    asked = []

    def hostd(path, **kw):
        asked.append((kw.get("method", "GET"), path))
        return ({"slug": "google", "connected": True, "would_revoke_upstream": True, "kept_for": []} if kw.get("method", "GET") == "GET"
                else {"slug": "google", "revoked_upstream": True, "kept_for": []})

    monkeypatch.setattr(remove_routes, "collaborators", lambda path: {**COLLABORATORS(path), "rooms": stand.rooms, "sentinel": stand.sentinel})
    monkeypatch.setattr(hostd_client, "fetch_json", hostd)
    monkeypatch.setenv("OPENASSIST_ALLOW_SHARED_BOUNDARY", "1")
    install("widgets", GOOGLE)

    assert api.get("/api/v1/plugins/widgets/removal").status_code == 200 and api.get("/api/v1/plugins/widgets/removal").status_code == 200
    assert asked == [("GET", "/v1/connect/google/withdrawal")] * 2, "the read reached hostd by something other than a GET of the withdrawal"

    assert api.delete("/api/v1/plugins/widgets").json()["left"] == []
    assert [verb for verb, _ in asked].count("POST") == 1 and asked[-1] == ("POST", "/v1/connect/google/disconnect?only_if_last=true")
