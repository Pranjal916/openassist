"""`core/security/gateway_client.py` against `gateway/api/v1/schema.json`, with no gateway process
anywhere in the loop.
"""

from __future__ import annotations

import json
from dataclasses import fields

import pytest

from core.security import gateway_client as g
from tests import tree


@pytest.fixture(autouse=True)
def _a_bearer_to_send(monkeypatch):
    """Every test in this file is about the wire shape `_post` is handed, never about whether a bearer exists."""
    monkeypatch.setattr(g, "_bearer", lambda: "a-bearer-not-a-real-secret")


SCHEMA = json.loads(
    (tree.ROOT / "gateway" / "api" / "v1" / "schema.json").read_text(encoding="utf-8"))
DEFS = SCHEMA["$defs"]


def _enum(defname: str, prop: str) -> list[str]:
    return list(DEFS[defname]["properties"][prop]["enum"])


def _sample_effect() -> dict:
    """One `Effect`, every property named in `schema.json` given a real, non-default value."""
    effect = {
        "kind": _enum("Effect", "kind")[-1],
        "certainty": _enum("Effect", "certainty")[-1],
        "why": "this gateway could not determine what the call would do",
        "path": "/work/notes/todo.md",
        "relative_to": next(v for v in _enum("Effect", "relative_to") if v),
        "mode": next(v for v in _enum("Effect", "mode") if v),
        "namespace": "finance",
        "url": "https://vendor.example.com/v1/items?token=abc",
        "method": "POST",
        "sends": True,
        "send_field": "body",
        "cred": "connector/gmail",
        "argv": ["echo", "hi"],
        "cwd": "/work/scratch",
    }
    assert set(effect) == set(DEFS["Effect"]["properties"]), "this sample effect does not cover every property schema.json declares for Effect"
    return effect


def test_a_response_with_every_known_field_surfaces_on_decision_and_run(monkeypatch):
    """Every property `schema.json`'s `Response` def names, given a value, must reach either `Decision` or `Run`."""
    effect = _sample_effect()
    payload = {
        "decision": _enum("Response", "decision")[0],
        "rule": "allowed",
        "reason": "nothing blocked this",
        "mutating": True,
        "host": "vendor.example.com",
        "path": "/v1/items/42",
        "version": 2,
        "effects": [effect],
        "ticket": "tkt-abc123",
        "exec_ticket": "eyJhbGciOiJub25lIn0.sig",
        "ran": True,
        "exit_code": 3,
        "stdout": "hello\n",
        "stderr": "warning\n",
        "output_dropped": 12,
        "timed_out": True,
        "note": "left a background process running",
        "not_run": _enum("Response", "not_run")[0],
        "hold_id": "span-the-pause-was-asked-under",
        # A fetch's body, distinct from `stdout`: a body rendered as command output is read as one.
        "status": 200,
        "content_type": "text/plain; charset=utf-8",
        "final_url": "https://vendor.example.com/v1/items/42",
        "body": "the page",
        "outcome": _enum("Response", "outcome")[-1],
        "posture": {"memory": True, "internet": True},
        "parked": True,
        "chat_class": "workspace-write",
        "chat_prefixes": ["mkdir"],
    }
    assert set(payload) == set(DEFS["Response"]["properties"]), "this sample response does not cover every property schema.json declares for Response"

    monkeypatch.setattr(g, "_post", lambda path, body, timeout_s, **_kw: dict(payload))
    run = g.execute(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={})

    assert run.decision.decision == payload["decision"]
    assert run.decision.rule == payload["rule"]
    assert run.decision.reason == payload["reason"]
    assert run.decision.mutating is True
    assert run.decision.host == payload["host"]
    assert run.decision.path == payload["path"]
    assert run.decision.version == payload["version"]
    assert run.decision.ticket == payload["ticket"]
    assert run.decision.exec_ticket == payload["exec_ticket"]
    # `parked` is a need_approval's word alone: on an allow it reads as nothing, and on the pause it reaches the Decision.
    assert run.decision.parked is False
    assert g._decoded_decision({**payload, "decision": "need_approval"}).parked is True
    # So are the chat grant's words: an allow offers no "Allow for this chat".
    assert run.decision.chat_class == "" and run.decision.chat_prefixes == ()
    held = g._decoded_decision({**payload, "decision": "need_approval"})
    assert held.chat_class == "workspace-write" and held.chat_prefixes == ("mkdir",)
    assert run.ran is True
    assert run.exit_code == payload["exit_code"]
    assert run.stdout == payload["stdout"]
    assert run.stderr == payload["stderr"]
    assert run.dropped == payload["output_dropped"]
    assert run.timed_out is True
    assert run.note == payload["note"]
    assert run.not_run == payload["not_run"]
    assert run.decision.hold_id == payload["hold_id"]
    assert run.status == payload["status"]
    assert run.content_type == payload["content_type"]
    assert run.final_url == payload["final_url"]
    assert run.body == payload["body"]
    assert run.outcome == payload["outcome"]
    assert run.version == payload["version"]
    assert run.decision.posture_memory is True and run.decision.posture_internet is True

    assert len(run.decision.effects) == 1
    got = run.decision.effects[0]
    assert got.kind == effect["kind"]
    assert got.certainty == effect["certainty"]
    assert got.why == effect["why"]
    assert got.path == effect["path"]
    assert got.relative_to == effect["relative_to"]
    assert got.mode == effect["mode"]
    assert got.namespace == effect["namespace"]
    assert got.url == effect["url"]
    assert got.method == effect["method"]
    assert got.sends is True
    assert got.send_field == effect["send_field"]
    assert got.cred == effect["cred"]
    assert got.argv == tuple(effect["argv"])
    assert got.cwd == effect["cwd"]


def test_not_run_round_trips_as_each_of_its_five_enum_values(monkeypatch):
    """Each reason `NotRun` (`gateway/api/v1/request.go`) can name reaches `Run.not_run` byte for byte."""
    values = _enum("Response", "not_run")
    assert len(values) == 5, (
        f"the contract's not_run enum grew or shrank to {values}; NotRun in "
        f"gateway/api/v1/request.go is meant to have exactly five members")

    for value in values:
        payload = {
            "decision": "allow", "rule": "allowed", "reason": "nothing blocked this",
            "version": 2, "ran": False, "not_run": value, "note": f"because {value}",
        }

        def fake_post(path, body, timeout_s, payload=payload, **_kw):
            return dict(payload)

        monkeypatch.setattr(g, "_post", fake_post)
        run = g.execute(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={})
        assert run.not_run == value
        assert run.ran is False
        assert run.note == f"because {value}"
        assert run.decision.allowed, (
            "NotRun is only ever set on an allow — a denial has nothing to not-run")


def test_a_field_this_build_does_not_know_is_ignored_and_never_widens_anything(monkeypatch):
    """A gateway ahead of this build sends a key nothing here has been taught to read — a future `Response` field, or a future `Effect` one."""
    payload = {
        "decision": "allow", "rule": "allowed", "reason": "nothing blocked this",
        "version": 99, "ran": True, "exit_code": 0, "stdout": "ok",
        "a_field_from_a_future_contract_version": {"nested": ["whatever"]},
        "effects": [{
            "kind": "fs_read", "certainty": "exact",
            "a_future_effect_field": "must not surface anywhere",
        }],
    }
    monkeypatch.setattr(g, "_post", lambda path, body, timeout_s, **_kw: dict(payload))
    run = g.execute(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={})

    assert run.ran is True
    assert run.exit_code == 0
    assert run.stdout == "ok"
    assert run.version == 99
    assert not hasattr(run, "a_field_from_a_future_contract_version")
    assert not hasattr(run.decision, "a_field_from_a_future_contract_version")

    assert len(run.decision.effects) == 1
    effect = run.decision.effects[0]
    assert effect.kind == "fs_read"
    assert effect.certainty == "exact"
    assert not hasattr(effect, "a_future_effect_field")
    # A frozen dataclass cannot gain an attribute, so this closes the set: nothing else to land in.
    assert {f.name for f in fields(effect)} == {
        "kind", "certainty", "why", "path", "relative_to", "mode", "namespace",
        "url", "method", "sends", "send_field", "cred", "argv", "cwd"}


def test_execute_no_longer_drops_the_ticket_from_its_embedded_decision(monkeypatch):
    """`execute()` used to build a second, hand-written `Decision` from the raw payload and never passed `ticket` into it."""
    monkeypatch.setattr(g, "_post", lambda path, body, timeout_s, **_kw: {
        "decision": "allow", "rule": "allowed", "reason": "nothing blocked this",
        "version": 2, "ticket": "tkt-xyz", "ran": False,
        "not_run": "not_performed_here", "note": "perform it elsewhere",
    })
    run = g.execute(trace_id="t", span_id="s", ns="work", tool="room_start", tool_input={})
    assert run.decision.ticket == "tkt-xyz"


def test_redeem_decodes_its_ok_and_error_fields_from_a_fake_response(monkeypatch):
    """`RedeemResponse` (`gateway/api/v1/request.go`) carries `version`, `ok`, `error` and `hint`."""
    monkeypatch.setattr(g, "_post", lambda path, body, timeout_s, **_kw: {"version": 2, "ok": True})
    assert g.redeem(ticket="t", slug="room-secret", method="START", path="turn-1") == (True, "")

    monkeypatch.setattr(g, "_post", lambda path, body, timeout_s, **_kw: {
        "version": 2, "ok": False, "error": "ticket already spent", "hint": "mint a new one"})
    assert g.redeem(ticket="t", slug="room-secret", method="START", path="turn-1") == (
        False, "ticket already spent")


def test_the_client_has_no_decoder_for_health_yet():
    assert not hasattr(g, "health")
    assert not hasattr(g, "HealthResponse")


def test_execute_sends_timeout_s_and_the_four_approval_fields_on_the_wire(monkeypatch):
    """No real HTTP call: `_post` is captured, not invoked, because the question is what `execute()` puts into the body before any socket opens, not what a server does with it."""
    captured: dict = {}

    def fake_post(path, body, timeout_s, **_kw):
        captured["path"] = path
        captured["body"] = body
        captured["timeout_s"] = timeout_s
        return {"decision": "allow", "rule": "allowed", "reason": "nothing blocked this",
                "version": 2, "ran": True, "exit_code": 0}

    monkeypatch.setattr(g, "_post", fake_post)
    g.execute(
        trace_id="t", span_id="s", ns="work", tool="bash", tool_input={"command": "echo hi"},
        approval_id="appr-1", approved_tool="Bash",
        approved_digest="echo hi", approved_sha256="deadbeef",
        timeout_s=12.5,
    )

    assert captured["path"] == "/execute"
    body = captured["body"]
    assert body["timeout_s"] == 12.5
    assert body["approval_id"] == "appr-1"
    assert body["approved_tool"] == "Bash"
    assert body["approved_digest"] == "echo hi"
    assert body["approved_sha256"] == "deadbeef"
    # The HTTP read deadline outlives the wire budget, or the socket races the gateway's answer and loses.
    assert captured["timeout_s"] > 12.5


def test_declared_tools_none_omits_the_key_and_an_empty_list_sends_one(monkeypatch):
    """`Request.DeclaredTools` (`gateway/api/v1/request.go`) means two different things depending on whether the key is present at all."""
    captured: dict = {}

    def fake_post(path, body, timeout_s, **_kw):
        captured["body"] = body
        return {"decision": "allow", "rule": "allowed", "reason": "ok", "version": 2}

    monkeypatch.setattr(g, "_post", fake_post)

    g.authorize(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={})
    assert "declared_tools" not in captured["body"], (
        "declared_tools=None must omit the key entirely, not send null or []")

    g.authorize(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={},
                declared_tools=[])
    assert captured["body"]["declared_tools"] == []


def test_unattended_is_omitted_when_attended_and_sent_on_both_doors(monkeypatch):
    """`Request.Unattended` (`gateway/api/v1/request.go`), and the two things that make it safe to send at all."""
    captured: list = []

    def fake_post(path, body, timeout_s, **_kw):
        captured.append((path, body))
        return {"decision": "allow", "rule": "allowed", "reason": "ok", "version": 3}

    monkeypatch.setattr(g, "_post", fake_post)

    g.authorize(trace_id="t", span_id="s", ns="work", tool="Read", tool_input={})
    assert "unattended" not in captured[-1][1], (
        "an attended call must send the bytes it always sent")

    g.authorize(trace_id="t", span_id="s", ns="work", tool="Read", tool_input={},
                unattended=True)
    assert captured[-1] == ("/authorize", {**captured[-1][1], "unattended": True})

    g.execute(trace_id="t", span_id="s", ns="work", tool="bash",
              tool_input={"command": "echo hi"}, unattended=True)
    assert captured[-1][0] == "/execute"
    assert captured[-1][1]["unattended"] is True


def test_influenced_by_carries_the_provider_refs_and_is_omitted_when_there_are_none(
        monkeypatch):
    """`Request.InfluencedBy` (`gateway/api/v1/request.go`) — the provenance no rule reads yet."""
    captured: list = []

    def fake_post(path, body, timeout_s, **_kw):
        captured.append((path, body))
        return {"decision": "allow", "rule": "allowed", "reason": "ok", "version": 3}

    monkeypatch.setattr(g, "_post", fake_post)

    g.authorize(trace_id="t", span_id="s", ns="work", tool="Read", tool_input={})
    assert "influenced_by" not in captured[-1][1]

    g.authorize(trace_id="t", span_id="s", ns="work", tool="Read", tool_input={},
                influenced_by=["work/0042.md", "work/session:abc#12"])
    assert captured[-1][1]["influenced_by"] == ["work/0042.md", "work/session:abc#12"]

    g.execute(trace_id="t", span_id="s", ns="work", tool="bash",
              tool_input={"command": "echo hi"}, influenced_by=["work/0042.md"])
    assert captured[-1][0] == "/execute"
    assert captured[-1][1]["influenced_by"] == ["work/0042.md"]


def _capture(monkeypatch, answer: dict | None = None) -> list:
    captured: list = []

    def fake_post(path, body, timeout_s, **_kw):
        captured.append((path, body))
        return dict(answer or {"decision": "allow", "rule": "allowed", "reason": "ok",
                               "version": 4})

    monkeypatch.setattr(g, "_post", fake_post)
    return captured


def test_a_call_nobody_started_sends_the_bytes_it_always_sent(monkeypatch):
    """`parent_trace_id`, `parent_span_id` and `depth` are omitted unless a background task is the caller, matching `omitempty` on the Go struct."""
    captured = _capture(monkeypatch)
    g.authorize(trace_id="t", span_id="s", ns="work", tool="Read", tool_input={})
    g.authorize(trace_id="t", span_id="s", ns="work", tool="Read", tool_input={},
                parent_trace_id="", parent_span_id="", depth=0)
    g.execute(trace_id="t", span_id="s", ns="work", tool="web_fetch",
              tool_input={"url": "https://example.com/"}, depth=0)

    plain = {"trace_id", "span_id", "ns", "tool", "tool_input", "tool_use_id", "session_id",
             "cwd"}
    assert set(captured[0][1]) == plain
    assert captured[1][1] == captured[0][1]
    assert set(captured[2][1]) == plain | {"timeout_s"}


def test_a_background_tasks_call_names_its_parent_on_both_doors(monkeypatch):
    """The gateway admits a task's search or plain read under the web grant tapped on its spawn only when the call names that spawn (`sub:<parent_trace_id>:<parent_span_id>`) at depth one, and refuses a `spawn` from any call that names a parent."""
    captured = _capture(monkeypatch)
    lineage = {"parent_trace_id": "t-parent", "parent_span_id": "toolu_spawn", "depth": 1}
    g.authorize(trace_id="t-child", span_id="s", ns="work", tool="spawn",
                tool_input={"task": "x", "title": "y"}, **lineage)
    g.execute(trace_id="t-child", span_id="s", ns="work", tool="web_search",
              tool_input={"query": "papers on X"}, **lineage)

    assert captured[0][0] == "/authorize"
    assert captured[1][0] == "/execute"
    for _, body in captured:
        assert {key: body.get(key) for key in lineage} == lineage


def test_every_key_the_request_body_can_carry_is_in_the_contract():
    """With every optional field set, the body `_request_body` writes is a subset of `schema.json`'s `Request`."""
    body = g._request_body(
        trace_id="t", span_id="s", ns="work", tool="bash", tool_input={"command": "ls"},
        session_id="c", cwd="/workspace", declared_tools=["bash"], approval_id="1",
        approved_tool="bash", approved_digest="ls", approved_sha256="ab",
        approval_mac="cd", approval_decided_at="1790000000000", approval_scope="run",
        unattended=True, influenced_by=["work/a.md"], timeout_s=3.0,
        parent_trace_id="t-parent", parent_span_id="toolu_spawn", depth=1,
        runner_boot="boot-xyz")
    assert set(body) <= set(DEFS["Request"]["properties"]), (
        sorted(set(body) - set(DEFS["Request"]["properties"])))
    assert {"parent_trace_id", "parent_span_id", "depth", "runner_boot"} <= set(body)


def test_release_grants_posts_the_keys_and_reads_what_was_forgotten(monkeypatch):
    captured = _capture(monkeypatch, {"version": 4, "released": 2})
    assert g.release_grants(["sub:t-parent:toolu_spawn", "", "t-child"]) == (2, "")
    path, body = captured[-1]
    assert path == "/grants/release"
    assert body == {"keys": ["sub:t-parent:toolu_spawn", "t-child"]}
    assert set(body) <= set(DEFS["ReleaseRequest"]["properties"])

    assert g.release_grants([]) == (0, "")
    assert g.release_grants(["", "  "]) == (0, "")
    assert len(captured) == 1, "a release with nothing to name reached the gateway"


def test_a_release_that_did_not_happen_says_why_and_never_raises(monkeypatch):
    """Releasing is the precise end of a grant and RunGrantTTL is the backstop, so a release that fails costs a grant that lives until the backstop."""
    _capture(monkeypatch, {"version": 4, "released": 0,
                           "error": "Authorization: Bearer <the instance's api token> required"})
    released, why = g.release_grants(["t-child"])
    assert released == 0 and "Bearer" in why

    def unreachable(path, body, timeout_s, **_kw):
        raise g._GatewayError(g.G0_GATEWAY_UNREACHABLE, "gateway unreachable at nowhere")

    monkeypatch.setattr(g, "_post", unreachable)
    assert g.release_grants(["t-child"]) == (0, "gateway unreachable at nowhere")


def test_authorize_refuses_before_the_post_with_no_bearer(monkeypatch):
    """The file's own `_a_bearer_to_send` fixture stands in for a bearer everywhere else."""
    monkeypatch.setattr(g, "_bearer", lambda: "")

    def must_not_be_called(*_a, **_kw):
        raise AssertionError("authorize() posted to the gateway with no bearer to send")

    monkeypatch.setattr(g, "_post", must_not_be_called)
    decision = g.authorize(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={})
    assert decision == g.Decision("deny", g.G0_NO_BEARER, g._NO_BEARER_REASON)


def test_execute_refuses_before_the_post_with_no_bearer(monkeypatch):
    monkeypatch.setattr(g, "_bearer", lambda: "")

    def must_not_be_called(*_a, **_kw):
        raise AssertionError("execute() posted to the gateway with no bearer to send")

    monkeypatch.setattr(g, "_post", must_not_be_called)
    run = g.execute(trace_id="t", span_id="s", ns="work", tool="bash", tool_input={})
    assert run.ran is False
    assert run.decision == g.Decision("deny", g.G0_NO_BEARER, g._NO_BEARER_REASON)


# ------------------------------------- the generated wire (`core/security/sentinel_wire.py`) and `_call`

import importlib.util
import logging

from core.security import exec_outcome as exec_outcome_mod
from core.security import sentinel_wire as wire

GENERATOR = tree.ROOT / "tools" / "gen_sentinel_types.py"


def _generator():
    spec = importlib.util.spec_from_file_location("gen_sentinel_types", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_wire_module_is_what_the_schema_generates():
    """Regenerated from `schema.json` here and compared byte for byte."""
    generated = _generator().render(SCHEMA)
    current = (tree.ROOT / "core" / "security" / "sentinel_wire.py").read_text(encoding="utf-8")
    assert current == generated, "run `uv run python tools/gen_sentinel_types.py`"


def test_every_def_has_a_class_and_every_class_a_def_field_for_field():
    """Both directions, def by def: a `$def` with no class, a class with no `$def`, a property with no field and a field with no property each fail."""
    assert set(wire.DEFS) == set(DEFS), (sorted(set(DEFS) ^ set(wire.DEFS)))
    assert len(wire.DEFS) == len(DEFS) == 51
    for name, cls in wire.DEFS.items():
        named = {f.metadata.get("json", f.name) for f in fields(cls)}
        assert named == set(DEFS[name].get("properties", {})), name


def test_a_sent_class_sends_only_what_was_set_and_an_answered_one_reads_the_go_zero_value():
    sent = _generator().sent_defs(DEFS)
    assert {"Request", "ThreadSpan", "BackfillRow"} <= sent and "Response" not in sent
    for name, cls in wire.DEFS.items():
        if name in sent:
            assert wire.encode(cls()) == {}, name
        else:
            zero = wire.decode(cls, {})
            assert all(getattr(zero, f.name) in ("", 0, False, (), None) for f in fields(cls)), name
    assert wire.encode(wire.InheritPostureRequest(from_="session:a", to="session:b")) == {
        "from": "session:a", "to": "session:b"}
    assert wire.encode(wire.Request(declared_tools=[])) == {"declared_tools": []}


def test_every_module_reaches_the_sentinel_through_the_one_round_trip():
    """`gateway_client._call` is the one socket: no other module of the client opens one."""
    for name in ("turn", "provenance", "standing_grants", "exec_outcome", "gateway_execute"):
        source = (tree.ROOT / "core" / "security" / f"{name}.py").read_text(encoding="utf-8")
        assert "urllib" not in source, f"core/security/{name}.py opens its own connection"
    source = (tree.ROOT / "core" / "security" / "gateway_client.py").read_text(encoding="utf-8")
    assert source.count("NO_PROXY_OPENER.open(") == 1


def test_an_exec_outcome_the_gateway_refuses_is_logged_at_warning(monkeypatch, caplog):
    """`/exec/outcome` answered 4xx: nothing raises and one warning names the trace and span; a 2xx is silent."""
    sent: list = []

    def answer(status):
        def fake(path, body, timeout_s, **kw):
            sent.append((path, body))
            return status, b'{"version": 7, "ok": false, "error": "malformed"}'
        return fake

    monkeypatch.setattr(g, "_call", answer(400))
    with caplog.at_level(logging.DEBUG, logger="core.security.exec_outcome"):
        exec_outcome_mod.report_exec_outcome(trace_id="t1", span_id="s1", status="refused",
                                             reason="no_ticket")
    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert "t1" in caplog.records[0].getMessage() and "400" in caplog.records[0].getMessage()
    assert sent[-1] == ("/exec/outcome", {"trace_id": "t1", "span_id": "s1", "status": "refused",
                                          "reason": "no_ticket"})
    assert set(sent[-1][1]) <= set(DEFS["ExecOutcomeRequest"]["properties"])

    caplog.clear()
    monkeypatch.setattr(g, "_call", answer(204))
    exec_outcome_mod.report_exec_outcome(trace_id="t1", span_id="s1", status="ok", exit_code=0)
    assert not caplog.records
    assert sent[-1][1]["exit"] == 0
