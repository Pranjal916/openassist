"""`core.security.capability` (the contextvar) and `core.security.turn` (the gateway client that
mints, ends and checks it) — the turn's own bearer, split from the process-wide one.
"""

from __future__ import annotations

import pytest

from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import turn as turn_mod


def test_current_defaults_to_empty_and_use_restores_what_was_ambient():
    assert capability_mod.current() == ""
    with capability_mod.use("cap-1"):
        assert capability_mod.current() == "cap-1"
        # use("") IS A NO-OP SET: a caller with nothing of its own leaves whatever was
        # already ambient alone, rather than shadowing it with "".
        with capability_mod.use(""):
            assert capability_mod.current() == "cap-1"
    assert capability_mod.current() == ""


def test_clear_forces_empty_even_over_an_ambient_capability():
    """Unlike `use("")`, `clear()` is for the one caller that means an actual clear."""
    with capability_mod.use("parent-cap"):
        with capability_mod.clear():
            assert capability_mod.current() == ""
        assert capability_mod.current() == "parent-cap"


def test_snapshot_with_carries_a_capability_into_a_context_a_thread_can_run():
    import contextvars

    ctx = capability_mod.snapshot_with("cap-for-a-thread")
    assert capability_mod.current() == ""  # unaffected outside the snapshot
    seen = ctx.run(capability_mod.current)
    assert seen == "cap-for-a-thread"
    assert isinstance(ctx, contextvars.Context)


def test_every_trusted_only_route_presents_the_standing_bearer_never_the_capability(
        monkeypatch):
    """Doctrine rule 3, blocking finding 4: inside a turn's own capability context, every trusted-only route."""
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "the-standing-token")
    seen: list[tuple[str, str]] = []

    def fake_turn_post(path, body, *, bearer, timeout_s=5.0):
        seen.append((path, bearer))
        return {"version": 5, "ok": True, "capability": "minted", "ended": 1, "trace_id": "t-1"}

    def fake_gateway_post(path, body, timeout_s, **kwargs):
        seen.append((path, kwargs.get("bearer")))
        return {"version": 5, "released": 0}

    monkeypatch.setattr(turn_mod, "_post", fake_turn_post)
    monkeypatch.setattr(gateway_client, "_post", fake_gateway_post)

    with capability_mod.use("this-turns-own-capability"):
        turn_mod.begin_turn("t-1")
        turn_mod.end_turn("t-1")
        turn_mod.check_turn("some-other-capability")
        gateway_client.release_grants(["t-1"])

    assert [path for path, _ in seen] == [
        "/turns/begin", "/turns/end", "/turns/check", "/grants/release"]
    for path, bearer in seen:
        assert bearer == "the-standing-token", (
            f"{path} presented {bearer!r}, not the standing token")


def test_child_turn_presents_the_parent_capability_itself_as_the_bearer(monkeypatch):
    """`/turns/child` is the one call that is supposed to carry a capability as its bearer — the parent's own, never the gateway's token."""
    seen = []
    bodies = []

    def fake_turn_post(path, body, *, bearer, timeout_s=5.0):
        seen.append((path, bearer))
        bodies.append(body)
        return {"version": 5, "capability": "child-cap"}

    monkeypatch.setattr(turn_mod, "_post", fake_turn_post)
    turn_mod.child_turn("parent-capability", "child-trace", "parent-span")
    assert seen == [("/turns/child", "parent-capability")]
    assert bodies == [{"trace_id": "child-trace", "parent_span_id": "parent-span"}]


def test_a_scope_rides_the_child_and_the_begin_body_only_when_stated(monkeypatch):
    """`scope=` is additive: stated, it is on the wire body."""
    bodies = {}

    def fake_turn_post(path, body, *, bearer, timeout_s=5.0):
        bodies.setdefault(path, []).append(dict(body))
        return {"version": 5, "capability": "cap"}

    monkeypatch.setattr(turn_mod, "_post", fake_turn_post)
    monkeypatch.setattr(gateway_client, "_standing_bearer", lambda: "the-standing-token")
    turn_mod.child_turn("parent-cap", "kid", "span", scope="gmail-read")
    turn_mod.child_turn_answer("parent-cap", "kid-2", "span")
    turn_mod.begin_turn("resumed", parent_trace_id="p", parent_span_id="s", depth=1, scope="gmail-read")
    turn_mod.begin_turn("plain")
    assert bodies["/turns/child"] == [
        {"trace_id": "kid", "parent_span_id": "span", "scope": "gmail-read"},
        {"trace_id": "kid-2", "parent_span_id": "span"}]
    assert bodies["/turns/begin"][0]["scope"] == "gmail-read"
    assert bodies["/turns/begin"][1] == {"trace_id": "plain"}


def test_authorize_and_execute_still_prefer_the_ambient_capability(monkeypatch):
    """The one pair of routes doctrine rule 3 is for: `_bearer()` crowds the standing token out with whatever capability is current, and `authorize`/`execute` are the only callers that ask for it."""
    seen: list[str] = []

    def fake_gateway_post(path, body, timeout_s, **kwargs):
        seen.append(kwargs.get("bearer"))
        return {"version": 5, "decision": "allow", "rule": "allowed", "reason": "ok"}

    monkeypatch.setattr(gateway_client, "_post", fake_gateway_post)
    with capability_mod.use("ambient-capability"):
        gateway_client.authorize(trace_id="t-1", span_id="s-1", ns="work", tool="Read",
                                 tool_input={})
    assert seen == ["ambient-capability"]


def test_a_parented_launch_with_nothing_ambient_never_asks_turns_begin(monkeypatch):
    """`/turns/begin` states its own lineage and has no depth ceiling, so a launch that names a parent but holds no capability mints nothing."""
    posted = []
    monkeypatch.setattr(turn_mod, "_post", lambda path, *a, **k: posted.append(path) or {})

    ctx, end = turn_mod.enter_for_launch("child-trace", parent_trace_id="parent-trace")
    end()
    assert posted == []
    assert ctx.run(capability_mod.current) == ""

    with capability_mod.refused("depth 1 is the ceiling"):
        ctx, _ = turn_mod.enter_for_launch("child-trace", parent_trace_id="parent-trace")
    with pytest.raises(turn_mod.LaunchRefused, match="depth 1 is the ceiling"):
        ctx.run(turn_mod.stop_if_refused, "child-trace")
    turn_mod.stop_if_refused("child-trace")  # outside the refused launch: nothing to stop
    assert posted == []


def test_a_parented_launch_holding_only_the_standing_bearer_is_stopped(monkeypatch, tmp_path):
    """What a capability-less child would present is the standing bearer, so with one held the run stops like a refusal."""
    posted = []
    monkeypatch.setattr(turn_mod, "_post", lambda path, *a, **k: posted.append(path) or {})

    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    ctx, _ = turn_mod.enter_for_launch("child-trace", parent_trace_id="parent-trace")
    with pytest.raises(turn_mod.LaunchRefused, match="standing bearer"):
        ctx.run(turn_mod.stop_if_refused, "child-trace")

    monkeypatch.delenv("OPENASSIST_GATEWAY_TOKEN")
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN_FILE", str(tmp_path / "missing"))
    ctx, _ = turn_mod.enter_for_launch("child-trace", parent_trace_id="parent-trace")
    ctx.run(turn_mod.stop_if_refused, "child-trace")      # no bearer, nothing to refuse
    assert posted == []


@pytest.mark.parametrize("answer", [{}, {"error": "5xx upstream"}], ids=["no answer", "a refusal"])
def test_a_root_launch_on_the_host_lane_holding_the_standing_bearer_never_runs_without_a_capability(monkeypatch, answer):
    """The host lane is this process mints for itself (`enter_for_launch`)."""
    from core.security import provenance

    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: dict(answer))
    ctx, end = turn_mod.enter_for_launch("root-trace", session_id="chat-1")
    end()
    with pytest.raises(turn_mod.LaunchRefused, match="does not fall back"):
        ctx.run(turn_mod.stop_if_refused, "root-trace")
    assert provenance.enforced() and ctx.run(capability_mod.current) == ""
    # WHAT NO CAPABILITY MEANS TO A PRESENTATION, and why the launch above must stop: with none, nothing is checked at all.
    assert provenance.presented([{"role": "user"}]) is None


def test_a_root_launch_that_is_minted_a_capability_runs_under_it_and_a_presentation_is_made_with_it(monkeypatch):
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post", lambda path, *a, **k: {"capability": "cap-root"} if path == "/turns/begin" else {})
    ctx, end = turn_mod.enter_for_launch("root-trace", session_id="chat-1")
    assert ctx.run(capability_mod.current) == "cap-root"
    ctx.run(turn_mod.stop_if_refused, "root-trace")
    end()


def test_a_refusal_already_on_record_keeps_its_reason_where_the_standing_bearer_is_held(
        monkeypatch):
    """The gateway's own reason for refusing `/turns/child` is what the run records."""
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    with capability_mod.refused("the parent is at depth 1; depth 1 is the ceiling"):
        ctx, _ = turn_mod.enter_for_launch("child-trace", parent_trace_id="parent-trace")
    with pytest.raises(turn_mod.LaunchRefused, match="depth 1 is the ceiling"):
        ctx.run(turn_mod.stop_if_refused, "child-trace")


def test_a_root_mint_that_fails_is_refused_where_the_standing_bearer_is_held(
        monkeypatch, tmp_path):
    """A turn whose own `/turns/begin` fails does not run under the standing bearer."""
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    with pytest.raises(turn_mod.MintRefused, match="standing bearer"):
        turn_mod.begin_turn("t-1")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"error": "5xx upstream"})
    with pytest.raises(turn_mod.MintRefused, match="5xx upstream"):
        turn_mod.begin_turn("t-1")

    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"capability": "cap-1"})
    assert turn_mod.begin_turn("t-1") == "cap-1"

    monkeypatch.delenv("OPENASSIST_GATEWAY_TOKEN")
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN_FILE", str(tmp_path / "missing"))
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    assert turn_mod.begin_turn("t-1") == ""


def test_begin_turn_states_the_job_only_when_given_one(monkeypatch):
    bodies = []
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post",
                        lambda path, body, **k: bodies.append(body) or {"capability": "c"})
    turn_mod.begin_turn("t-1", job="mail")
    turn_mod.begin_turn("t-2")
    assert bodies[0]["job"] == "mail" and "job" not in bodies[1]


def test_only_the_owners_text_rides_begin_as_urls(monkeypatch):
    """The owner's own message issues the turn's handles; a mint with no owner text, or with no URL in it, sends none."""
    bodies = []
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post",
                        lambda path, body, **k: bodies.append(body) or {"capability": "c"})
    turn_mod.begin_turn("t-1", owner_text="read https://example.org/a. and "
                                          "(https://example.org/b) https://example.org/a")
    turn_mod.begin_turn("t-2", owner_text="no address here")
    turn_mod.begin_turn("t-3")
    assert bodies[0]["urls"] == ["https://example.org/a", "https://example.org/b"]
    assert "urls" not in bodies[1] and "urls" not in bodies[2]
