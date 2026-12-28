"""`POST /settings/ntfy/test`: the owner's tap runs the declared `ntfy-test` job."""

from __future__ import annotations

import contextlib
import io
import types

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.jobs import builtin as builtin_mod
from core.jobs import ntfy as ntfy_mod
from core.security import capability as capability_mod
from tests.doubles import fresh_db

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")
AUTH = {"Authorization": "Bearer test-token-abc"}


class Fakes:
    def __init__(self):
        self.asked, self.sent, self.minted, self.allow = [], [], [], True

    def authorize(self, **kw):
        self.asked.append({**kw, "capability": capability_mod.current()})
        return types.SimpleNamespace(allowed=self.allow, rule="tool-not-granted", reason="no")

    def open(self, request, timeout):
        self.sent.append((request.full_url, request.data.decode(), request.get_header("Title")))
        return contextlib.closing(io.BytesIO(b""))

    def begin_turn(self, trace_id, **kw):
        self.minted.append(kw.get("job"))
        return "cap-ntfy-test"


@pytest.fixture
def fakes(monkeypatch):
    fake = Fakes()
    monkeypatch.setattr(ntfy_mod.gateway_client, "authorize", fake.authorize)
    monkeypatch.setattr(ntfy_mod, "_NO_PROXY_OPENER", fake)
    monkeypatch.setattr(builtin_mod.turn_mod, "begin_turn", fake.begin_turn)
    monkeypatch.setattr(builtin_mod.turn_mod, "end_turn", lambda trace_id: None)
    return fake


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return TestClient(create_app(path), headers=AUTH)


def _topic(client, topic="example-topic"):
    assert client.put("/api/v1/settings", json={"values": {"ntfy.topic": topic}}).status_code == 200


def test_the_test_post_runs_as_the_ntfy_test_job_principal_and_carries_the_one_fixed_line(client, fakes):
    _topic(client)
    got = client.post("/api/v1/settings/ntfy/test")
    assert got.status_code == 200 and got.json()["sent"] is True, got.text
    assert fakes.minted == ["ntfy-test"], "the declared job's principal, never the owner's"
    [ask] = fakes.asked
    assert ask["tool"] == "ntfy_post" and ask["capability"] == "cap-ntfy-test"
    assert ask["trace_id"] == got.json()["trace_id"]
    assert fakes.sent == [("https://ntfy.sh/example-topic", ntfy_mod.TEST_LINE, "OpenAssist test")]


def test_a_sentinel_refusal_is_the_routes_answer_and_no_byte_leaves(client, fakes):
    """Control: the allow above sent once."""
    _topic(client)
    fakes.allow = False
    got = client.post("/api/v1/settings/ntfy/test").json()
    assert got["sent"] is False and got["detail"] == "refused by the sentinel: tool-not-granted"
    assert len(fakes.asked) == 1 and fakes.sent == []


def test_no_topic_set_answers_409_and_asks_the_sentinel_nothing(client, fakes):
    got = client.post("/api/v1/settings/ntfy/test")
    assert got.status_code == 409 and fakes.asked == [] and fakes.minted == []
    _topic(client, "not a topic")                         # the store takes one line; the policy pattern refuses it
    got = client.post("/api/v1/settings/ntfy/test")
    assert got.status_code == 400 and "letters, digits" in got.text
    assert fakes.asked == [] and fakes.sent == []


def test_the_test_needs_the_bearer(client, fakes):
    _topic(client)
    assert client.post("/api/v1/settings/ntfy/test", headers={"Authorization": ""}).status_code in (401, 403)
    assert fakes.asked == []


def _value(client):
    rows = {s["key"]: s for s in client.get("/api/v1/settings").json()["settings"]}
    return rows["ntfy.topic"]["value"]


def test_an_empty_topic_switches_push_off_and_nothing_reads_it_as_a_target(client, fakes):
    """The Notifications switch saves `""`; the store used to refuse it ("cannot be empty"), so a saved topic could never be cleared."""
    _topic(client)
    assert _value(client) == "example-topic"
    for blank in ("", "   "):
        _topic(client)
        assert client.put("/api/v1/settings", json={"values": {"ntfy.topic": blank}}).status_code == 200
        assert _value(client) == "", "cleared, not kept"
        got = client.post("/api/v1/settings/ntfy/test")
        assert got.status_code == 409 and got.json()["error"] == "no_topic"
    assert fakes.asked == [] and fakes.sent == [], "off posts nothing"
    assert ntfy_mod.target(None) is None, "the jobs that post (chain check, analyst) read an empty topic as no target"


def test_clearing_the_topic_is_undoable_and_the_delete_route_also_turns_it_off(client, fakes):
    _topic(client)
    client.put("/api/v1/settings", json={"values": {"ntfy.topic": ""}})
    _topic(client)                                              # Undo puts the old topic back
    assert _value(client) == "example-topic"
    assert client.delete("/api/v1/settings/ntfy.topic").json()["cleared"] is True
    assert _value(client) == ""


def test_only_the_topic_may_be_empty_other_text_levers_still_refuse_blank(client):
    """`allow_empty` is the topic's alone: the assistant's name stays a real name."""
    got = client.put("/api/v1/settings", json={"values": {"assistant.name": ""}})
    assert got.status_code == 400 and "cannot be empty" in got.text
