"""Every mutating route the mounted app serves is in the closed table of
`core/security/presence.ROUTES`.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from core.api import create_app
from core.security import presence
from tests.api.test_account import (ORIGIN, _held_irreversible_call, _no_bearer, _no_state_outlives_a_test,  # noqa: F401
                                    _signed_in, door, widgets)
from tests.security.attacks import attack

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}

#: Routes no owner credential opens, so no password could be asked of them: the door before sign-in and the room's courier door, which
#: takes only a live turn capability (`core/api/v1/_base.courier`).
NOT_THE_OWNERS = {"POST /api/v1/login": "the sign-in itself", "POST /api/v1/setup": "makes the first account",
                  "POST /api/v1/courier/ingest": "the room's door", "POST /api/v1/courier/memory": "the room's door",
                  "POST /api/v1/courier/report": "the room's door", "POST /api/v1/courier/task": "the room's door",
                  "POST /api/v1/courier/page": "the room's door"}


def _routes(routes) -> list[APIRoute]:
    """Every route the app serves, through every router it mounts (one added later included)."""
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "original_router"):
            found.extend(_routes(route.original_router.routes))
        elif hasattr(route, "routes"):
            found.extend(_routes(route.routes))
    return found


def _mutating() -> set[str]:
    return {f"{method} {route.path}" for route in _routes(create_app(None).routes) for method in route.methods & MUTATING}


def test_every_mutating_route_the_app_serves_is_classified_and_nothing_else_is():
    served = _mutating() - set(NOT_THE_OWNERS)
    missing = sorted(served - set(presence.ROUTES))
    stale = sorted(set(presence.ROUTES) - served)
    assert not missing, f"classify these in core/security/presence.ROUTES as Gated or Exempt with a reason: {missing}"
    assert not stale, f"these rows name no route: {stale}"
    for key, row in presence.ROUTES.items():
        assert (row.when.strip() and row.action.strip()) if isinstance(row, presence.Gated) else row.why.strip(), key


@pytest.fixture
def overlays(tmp_path, monkeypatch):
    """The overlay files a settings write lands in, the test's own."""
    from core.settings import store as settings_mod

    for env, name in (("OPENASSIST_ROUTING_OVERLAY", "routing.json"), ("OPENASSIST_SCHEDULE_OVERLAY", "schedule.json"),
                      ("OPENASSIST_POLICY_OVERLAY", "policy-overlay.json")):
        monkeypatch.setenv(env, str(tmp_path / name))
    monkeypatch.setattr(settings_mod, "_tell_the_guard", lambda: "")


def _a_task(browser) -> str:
    made = _no_bearer(browser, "POST", "/api/v1/schedule/tasks", headers=ORIGIN, json={
        "name": "weekly_list", "task": "List what I still owe.", "every": "week", "on": "fri", "at": "17:00",
        "tz": "America/Los_Angeles", "ns": "work"})
    assert made.status_code == 201, made.text
    return "weekly_list"


def _a_skill_draft(db_conn, monkeypatch, tmp_path) -> int:
    from tests.api.test_proposals_route import _draft

    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "skills-volume"))
    return int(_draft(db_conn).id)


def _loosening(key: str, browser, db_conn, monkeypatch, tmp_path) -> tuple[str, str, dict | None]:
    """The request a copied cookie would send to loosen what `key` guards: its method, a concrete path, and its body."""
    method = key.split(" ", 1)[0]
    plain = {
        "PUT /api/v1/plugins/{name}/tools/{tool}": ("/api/v1/plugins/widgets/tools/create_issue", {"posture": "allow", "confirm": True}),
        "PUT /api/v1/plugins/{name}/tools": ("/api/v1/plugins/widgets/tools", {"direction": "read", "posture": "default"}),
        "PUT /api/v1/plugins/{name}/settings": ("/api/v1/plugins/widgets/settings", {"tier_override": "low"}),
        "POST /api/v1/plugins/{name}/folders": ("/api/v1/plugins/widgets/folders", {"host_dir": "/home/someone/somewhere"}),
        "POST /api/v1/plugins/{name}/secrets": ("/api/v1/plugins/widgets/secrets", {"name": "widgets-token", "value": "v"}),
        "POST /api/v1/plugins/{name}/connect": ("/api/v1/plugins/widgets/connect", {}),
        "POST /api/v1/connect/client": ("/api/v1/connect/client", {"client_id": "c"}),
        "POST /api/v1/connect/{slug}/start": ("/api/v1/connect/google/start", None),
        "PUT /api/v1/schedule/jobs/{name}": ("/api/v1/schedule/jobs/any_job", {"every": "day"}),
        "PUT /api/v1/schedule/tasks/{name}/model": ("/api/v1/schedule/tasks/any_task/model", {"model": "m"}),
        "PUT /api/v1/skills/{sha}/enabled": ("/api/v1/skills/" + "0" * 64 + "/enabled", {"enabled": True}),
        "PUT /api/v1/channels/{platform}": ("/api/v1/channels/discord", {}),
        "POST /api/v1/providers/{slug}/enrol": ("/api/v1/providers/custom/enrol", {"base_url": "https://models.example/v1"}),
        "POST /api/v1/vault": ("/api/v1/vault", {}),
        "PUT /api/v1/vault/{kind}/{name}": ("/api/v1/vault/provider/some", {}),
        "POST /api/v1/tokens": ("/api/v1/tokens", {"name": "t"}),
        "POST /api/v1/backup/restore": ("/api/v1/backup/restore", {}),
        "PUT /api/v1/settings": ("/api/v1/settings", {"values": {"ask.read": "allow"}}),
        "DELETE /api/v1/settings/{key}": ("/api/v1/settings/ask.send", None),
        "POST /api/v1/models/reset": ("/api/v1/models/reset", {}),
        "POST /api/v1/models/enforce": ("/api/v1/models/enforce", {"on": False}),
        "POST /api/v1/models/choose": ("/api/v1/models/choose", {"slug": "ollama-local", "model": "qwen3.8", "source": "choose"}),
    }
    if key in plain:
        return (method, *plain[key])
    if key == "PUT /api/v1/plugins/{name}/switch":
        # SWITCHING OFF never asks, and is what On takes back: a plugin that is on already has nothing to put back.
        assert _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/switch", headers=ORIGIN, json={"on": False}).status_code == 200
        return method, "/api/v1/plugins/widgets/switch", {"on": True}
    if key == "POST /api/v1/approvals/{approval_id}/decide":
        from tests.doubles import shown

        card = _held_irreversible_call(db_conn, trace_id="trace-presence-table")
        return method, f"/api/v1/approvals/{card}/decide", {"approve": True, "content_sha256": shown(browser, card)}
    if key == "POST /api/v1/sessions":
        assert _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"approvals.reauth": "risky"}}).status_code == 200
        return method, "/api/v1/sessions", {"mode": "auto"}
    if key == "PATCH /api/v1/sessions/{session_id}":
        # RAISING `approvals.reauth` narrows, so it asks nothing; at `off`, the default, a wider mode would not ask either.
        assert _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": {"approvals.reauth": "risky"}}).status_code == 200
        made = _no_bearer(browser, "POST", "/api/v1/sessions", headers=ORIGIN, json={"mode": "manual"})
        return method, f"/api/v1/sessions/{made.json()['id']}", {"mode": "auto"}
    if key == "PUT /api/v1/schedule/jobs/{name}/enabled":
        return method, f"/api/v1/schedule/jobs/{_a_task(browser)}/enabled", {"enabled": True}
    if key == "POST /api/v1/proposals/{proposal_id}/accept":
        return method, f"/api/v1/proposals/{_a_skill_draft(db_conn, monkeypatch, tmp_path)}/accept", {"sha256": "x"}
    raise AssertionError(f"no loosening request is written for the gated row {key!r}: add one here")


GATED = sorted(key for key, row in presence.ROUTES.items() if isinstance(row, presence.Gated))


@attack("rt-31")
@pytest.mark.parametrize("key", GATED)
def test_every_gated_route_refuses_a_copied_cookie_and_names_the_act(key, door, db_conn, widgets, overlays, tmp_path, monkeypatch):
    (tmp_path / "policy").mkdir(exist_ok=True)
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    widgets()
    browser = _signed_in(door)
    # THE OWNER'S OWN NARROWING first, which never asks: the loosening below takes it back.
    for value in ({"ask.read": "ask"}, {"ask.send": "deny"}):
        assert _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN, json={"values": value}).status_code == 200
    assert _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/tools/get_me", headers=ORIGIN, json={"posture": "off"}).status_code == 200
    method, path, body = _loosening(key, browser, db_conn, monkeypatch, tmp_path)
    refused = _no_bearer(browser, method, path, headers=ORIGIN, **({"json": body} if body is not None else {}))
    assert refused.status_code == 403, (key, refused.text)
    assert refused.json()["error"] == "presence_required", (key, refused.text)
    assert refused.json()["detail"] and "{" not in refused.json()["detail"], (key, refused.json())


def test_the_first_run_grace_covers_only_gated_routes_and_only_the_chat_model_setting():
    """The grace's allow-list (`presence.FIRST_RUN`) is closed, names only gated rows, and lets a settings write through only when its loosening keys are the first-run steps' own."""
    assert set(presence.FIRST_RUN) <= set(GATED)
    assert presence.FIRST_RUN_SETTINGS == {"models.chain"}
    assert presence.first_run_covers("PUT /api/v1/settings", loosening={"models.chain"})
    assert not presence.first_run_covers("PUT /api/v1/settings", loosening={"models.chain", "chat.mode"})
    assert not presence.first_run_covers("PUT /api/v1/settings")
    assert not any(presence.first_run_covers(key) for key in GATED if key not in presence.FIRST_RUN)
