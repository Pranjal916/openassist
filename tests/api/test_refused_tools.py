"""A turn refused because its tools fill the window reaches the page as a failed turn it can act on."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core.agent.turn import AgentLoop
from tests.agent.test_local_window import _Attached, _policy, _two_plugins
from tests.api.test_compat_parity import wired  # noqa: F401 (fixture, used by name)


@pytest.fixture
def small_window(wired, tmp_path, monkeypatch):  # noqa: F811
    _policy(tmp_path, monkeypatch, local_window_tokens=8192)
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Attached(_two_plugins()))
    return wired


def _turn(client) -> tuple[str, dict]:
    session = client.post("/api/v1/sessions", json={}).json()["id"]
    with client.stream("POST", f"/api/v1/sessions/{session}/chat", json={"content": "Draft a reply to Dana"}) as response:
        assert response.status_code == 200
        text = "".join(response.iter_text())
    marker = "event: done\ndata: "
    start = text.index(marker) + len(marker)
    return session, json.loads(text[start:text.index("\n\n", start)])


def test_the_done_frame_carries_the_refusal_and_its_reason(small_window):
    client, _conn = small_window

    _session, done = _turn(client)

    assert done["status"] == "refused" and done["reason"] == "tools_fill_window"
    assert done["refusal"]["plugin"] == "github" and done["refusal"]["window"] == 8192
    assert done["output"].startswith("GitHub's tools fill this model's window, so nothing was sent.\n\n")


def test_the_stored_thread_carries_the_same_facts_on_the_refused_row(small_window):
    client, _conn = small_window
    session, done = _turn(client)

    rows = client.get(f"/api/v1/sessions/{session}").json()["messages"]
    answer = next(m for m in rows if m["role"] == "assistant")

    assert answer["status"] == "refused" and answer["refusal"] == done["refusal"]
    assert answer["content"] == done["output"]
    assert "refusal" not in next(m for m in rows if m["role"] == "user")


def test_a_turn_that_was_answered_carries_no_refusal(wired):  # noqa: F811
    client, _conn = wired
    session = client.post("/api/v1/sessions", json={}).json()["id"]
    with client.stream("POST", f"/api/v1/sessions/{session}/chat", json={"content": "hi"}) as response:
        text = "".join(response.iter_text())

    assert '"refusal"' not in text
    assert all("refusal" not in m for m in client.get(f"/api/v1/sessions/{session}").json()["messages"])


def test_the_refusals_resend_without_a_plugin_is_recorded_on_the_run_and_is_this_turn_only(small_window):
    """Choosing "Send without GitHub's tools" is the same question with `tools: "without:github"`."""
    client, conn = small_window
    session = client.post("/api/v1/sessions", json={}).json()["id"]

    def turn(**more) -> dict:
        with client.stream("POST", f"/api/v1/sessions/{session}/chat", json={"content": "Draft a reply to Dana", **more}) as response:
            assert response.status_code == 200
            text = "".join(response.iter_text())
        marker = "event: accepted\ndata: "
        start = text.index(marker) + len(marker)
        return json.loads(text[start:text.index("\n\n", start)])

    flagged = turn(tools="without:github")["trace_id"]
    plain = turn()["trace_id"]
    routes = {t: conn.execute("SELECT route FROM runs WHERE trace_id = ?", (t,)).fetchone()[0] for t in (flagged, plain)}

    assert "tools-narrowed(without:github)" in routes[flagged]
    assert "tools-narrowed" not in routes[plain]
    refused = client.post(f"/api/v1/sessions/{session}/chat", json={"content": "x", "tools": "without:GitHub; rm"})
    assert refused.status_code == 400


FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "wire" / "refusal.json"


def test_the_pages_fixture_is_what_the_door_really_sends(small_window):
    """The client's refusal tests read this file, not an object typed by hand."""
    client, _conn = small_window
    session, done = _turn(client)
    answer = next(m for m in client.get(f"/api/v1/sessions/{session}").json()["messages"] if m["role"] == "assistant")

    shape = {"done": {key: done[key] for key in ("status", "output", "reason", "refusal")},
             "message": {key: answer[key] for key in ("role", "status", "content", "refusal")}}
    counted = done["refusal"]["tools"]
    assert counted > 8192 and answer["refusal"]["tools"] == counted
    written = json.dumps(shape, indent=2, sort_keys=True).replace(f"{counted:,}", "10,000").replace(f": {counted}", ": 10000") + "\n"
    assert str(counted) not in written
    if os.environ.get("OA_WRITE_FIXTURES"):
        FIXTURE.write_text(written, encoding="utf-8")

    assert FIXTURE.read_text(encoding="utf-8") == written
