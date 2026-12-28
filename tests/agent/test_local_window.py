"""The on-machine lane knows its window, so the fit check and compaction measure against it."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent.turn import AgentLoop
from core.inference import window
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn   # noqa: F401

POLICY = Path(__file__).resolve().parents[2] / "config" / "policy.json"


def _policy(tmp_path, monkeypatch, **agent) -> None:
    shipped = json.loads(POLICY.read_text())
    shipped["agent"].update(agent)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(shipped), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))


def test_a_custom_endpoint_off_this_machine_has_no_local_window(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "https://box.example/v1")
    assert window.window_for("qwen", provider="custom") is None


def test_a_row_that_forwards_is_never_the_local_window_whatever_its_url_says(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "http://127.0.0.1:3001/v1")
    assert window.window_for("auto", provider="freellmapi") is None


def test_an_ollama_row_approved_at_a_lan_address_keeps_its_window(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "localhost,127.0.0.1,::1,[::1]")
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "http://10.123.0.50:11434/v1")
    assert window.window_for("m", provider="ollama-local") == 12_288
    assert window.source("m", provider="ollama-local") == "policy"


def test_inside_the_containers_a_custom_row_on_the_host_gateway_has_no_window_and_a_router_never_does(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "localhost,127.0.0.1,::1,[::1]")
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "http://host.docker.internal:8080/v1")
    assert window.window_for("qwen", provider="custom") is None
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "http://host.docker.internal:3001/v1")
    assert window.window_for("auto", provider="freellmapi") is None


def test_an_endpoint_the_gate_cannot_read_has_no_local_window(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "http://[::1")
    assert window.window_for("qwen", provider="custom") is None


# ----------------------------------------------------- a plugin's tools are most of the window ----


def _plugin_tools(chars: int = 44_300) -> list[dict]:
    each = chars // 12
    return [{"type": "function", "source": "mcp",
             "function": {"name": f"mcp__google-workspace__tool_{i}", "description": "d" * each,
                          "parameters": {"type": "object", "properties": {}}}} for i in range(12)]


class _Attached:
    def __init__(self, specs):
        self.specs = specs

    def defer(self, called=(), window=None):
        """These tests are about the window's guard over a list sent whole, so a run that would defer sends it whole anyway."""

    def coerced(self, calls):
        return tuple(calls)

    def close(self):
        pass


def _local_turn(brain, monkeypatch, *, specs):
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Attached(specs))
    client = ScriptedClient(turn("answered"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model="qwen3.8:latest")
    events = drive(adapter, Task(prompt="Draft a reply to Sam", ns="memory"), Context(), Caps())
    return client, adapter, [e.status for e in events]


def test_a_window_the_endpoint_published_is_not_blamed_on_a_setting_the_owner_cannot_change(brain, monkeypatch):
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8192)
    monkeypatch.setattr("core.inference.window.modelcache.window_for", lambda slug, model: 8192)
    _, adapter, statuses = _local_turn(brain, monkeypatch, specs=_plugin_tools())
    assert statuses == ["refused"]
    assert "no message could fit" in adapter.last_output and "pick a model with a larger window" in adapter.last_output
    assert "local_window_tokens" not in adapter.last_output


# ------------------------------------------------ a refusal that names the plugin whose tools filled the window ----


def _two_plugins(github: int = 30_000, files: int = 4_000) -> list[dict]:
    def tools(plugin: str, chars: int, n: int = 6) -> list[dict]:
        return [{"type": "function", "source": "mcp", "function": {
            "name": f"mcp__{plugin}__tool_{i}", "description": "d" * (chars // n),
            "parameters": {"type": "object", "properties": {}}}} for i in range(n)]
    return [*tools("files", files), *tools("github", github)]


def test_tools_of_no_plugin_are_refused_without_naming_one(brain, tmp_path, monkeypatch):
    from core.runs import refusal as refusal_mod

    _policy(tmp_path, monkeypatch, local_window_tokens=1024)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Attached([]))
    from core.agent.loop import replay as replay_mod

    client = ScriptedClient(turn("never"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model="qwen2.5:7b-instruct", checkpointer=replay_mod.make_checkpointer(brain))
    drive(adapter, Task(prompt="hi", ns="memory"), Context(trace_id="t-built-in"), Caps())

    lead = adapter.last_output.split("\n\n")[0]
    assert lead == "The tools offered this turn fill this model's window, so nothing was sent."
    assert refusal_mod.read(brain, "t-built-in")["plugin"] is None


def test_a_refusal_after_the_daemon_cut_the_request_follows_a_call_that_was_sent_and_has_its_own_row(brain, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, local_window_tokens=8192)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr(AgentLoop, "_daemon_unconfirmed", lambda self: True)
    monkeypatch.setattr(AgentLoop, "_cut_by_the_daemon", lambda self, tools: "Ollama held less of the request than was sent.")
    client = ScriptedClient(turn("an answer made from a request the daemon cut"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model="qwen2.5:7b-instruct")

    events = drive(adapter, Task(prompt="hello", ns="memory"), Context(), Caps())

    assert client.seen, "the request was sent to the daemon before it was refused"
    calls = [e for e in events if e.kind == "model_call"]
    assert [e.status for e in calls] == ["ok", "refused"]
    assert calls[1].provider == "ollama-local", "the refusal names the lane the daemon belongs to; the sent call's own row is the one the receipt counts"


# ----------------------------------------------------- what an endpoint lists cannot widen the window ----


def test_a_listed_window_larger_than_the_setting_does_not_raise_it_and_a_smaller_one_wins(tmp_path, monkeypatch):
    """The daemon truncates silently past its context, so a listed maximum never widens the local window; a smaller listing narrows it."""
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setattr("core.inference.modelcache.window_for", lambda slug, model: 131_072)
    assert window.window_for("m", provider="ollama-local") == 12_288
    monkeypatch.setattr("core.inference.modelcache.window_for", lambda slug, model: 4096)
    assert window.window_for("m", provider="ollama-local") == 4096


def test_a_custom_endpoint_on_this_machine_has_the_local_window(tmp_path, monkeypatch):
    """A `custom` row at a loopback URL gets the local window, and a larger listing does not raise it."""
    _policy(tmp_path, monkeypatch, local_window_tokens=12_288)
    monkeypatch.setattr("core.security.admission.resolve_base_url", lambda slug, *a, **k: "http://127.0.0.1:1234/v1")
    assert window.window_for("qwen", provider="custom") == 12_288
    monkeypatch.setattr("core.inference.modelcache.window_for", lambda slug, model: 131_072)
    assert window.window_for("qwen", provider="custom") == 12_288


def test_the_shipped_local_window_holds_a_plugin_and_a_long_email_beside_the_tools(brain, monkeypatch):
    """The shipped local window answers a plugin-sized tool list beside a long paste."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Attached(_plugin_tools()))
    client = ScriptedClient(turn("answered"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model="qwen3.8:latest")
    events = drive(adapter, Task(prompt="Draft a reply to this: " + "x" * 40_000, ns="memory"), Context(), Caps())
    assert [e.status for e in events] == ["ok"], adapter.last_output


def _refused(brain, tmp_path, monkeypatch, specs):
    from core.agent.loop import replay as replay_mod

    _policy(tmp_path, monkeypatch, local_window_tokens=8192)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Attached(specs))
    client = ScriptedClient(turn("never"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model="qwen2.5:7b-instruct", checkpointer=replay_mod.make_checkpointer(brain))
    ctx = Context(trace_id="t-fill")
    events = drive(adapter, Task(prompt="Draft a reply", ns="memory"), ctx, Caps())
    assert [e.status for e in events] == ["refused"] and client.seen == []
    return adapter, ctx


@pytest.mark.parametrize(("github", "files", "heaviest"), [(30_000, 4_000, "github"), (2_000, 30_000, "files")])
def test_the_facts_a_page_acts_on_name_the_plugin_with_the_heaviest_schemas(brain, tmp_path, monkeypatch, github, files, heaviest):
    """The refusal's checkpoint names the plugin whose schemas weigh most in sum, whatever the order or tool count."""
    from core.runs import refusal as refusal_mod

    _, ctx = _refused(brain, tmp_path, monkeypatch, _two_plugins(github=github, files=files))
    found = refusal_mod.read(brain, ctx.trace_id)
    assert found == {"reason": "tools_fill_window", "plugin": heaviest, "model": "qwen2.5:7b-instruct", "window": 8192,
                     "tools": found["tools"]} and found["tools"] > 8192 - 2048


def test_a_prompt_too_long_for_a_window_with_room_leaves_no_refusal_facts(brain, tmp_path, monkeypatch):
    """A paste too long for a window with room is the paste's refusal, and no tools-fill facts are filed."""
    from core.agent.loop import replay as replay_mod
    from core.runs import refusal as refusal_mod

    _policy(tmp_path, monkeypatch, local_window_tokens=8192)
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("never"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model="qwen2.5:7b-instruct", checkpointer=replay_mod.make_checkpointer(brain))
    drive(adapter, Task(prompt="x" * 200_000, ns="memory"), Context(trace_id="t-paste"), Caps())
    assert client.seen == [] and "Send less at a time" in adapter.last_output
    assert refusal_mod.read(brain, "t-paste") is None
