"""The window the guard trusts is the smaller of the policy's and the daemon's own."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest

from core.agent.turn import AgentLoop
from core.inference import daemon, window
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn   # noqa: F401

PS = "/v1/openai/ollama-local/api/ps"
POLICY = Path(__file__).resolve().parents[2] / "config" / "policy.json"
MODEL = "qwen3.8:latest"


def loaded(*rows: tuple[str, int | None]) -> httpx2.Response:
    return httpx2.Response(200, json={"models": [
        {"name": name, "model": name, **({"context_length": ctx} if ctx else {})} for name, ctx in rows]})


@pytest.fixture
def shipped():
    return json.loads(POLICY.read_text())["agent"]["local_window_tokens"]


def test_a_daemon_with_more_than_the_setting_does_not_raise_the_window(fake_hostd, shipped):
    """A daemon context above the setting never raises the window."""
    fake_hostd.on(PS, loaded((MODEL, 131072)))
    assert window.window_for(MODEL, provider="ollama-local") == shipped
    assert window.source(MODEL, provider="ollama-local") == "policy"


def test_an_untagged_name_is_the_latest_tag(fake_hostd):
    """An untagged model name reads the daemon's :latest row."""
    fake_hostd.on(PS, loaded(("qwen3.8:latest", 8192)))
    assert daemon.context_of("ollama-local", "qwen3.8") == 8192


def test_a_model_that_is_not_loaded_takes_no_other_models_context_and_is_unconfirmed(fake_hostd, shipped):
    """A resident embedder's small context is never taken as the chat model's."""
    fake_hostd.on(PS, loaded(("qwen2.5:14b-instruct", 16384), ("nomic-embed-text:latest", 2048)))
    assert daemon.context_of("ollama-local", MODEL) is None
    assert daemon.unconfirmed("ollama-local", MODEL) is True
    assert window.window_for(MODEL, provider="ollama-local") == shipped
    assert daemon.unconfirmed("ollama-local", "qwen2.5:14b-instruct") is False
    assert daemon.context_of("ollama-local", "qwen2.5:14b-instruct") == 16384


@pytest.mark.parametrize("why,reply", [
    ("hostd refuses", httpx2.Response(403, json={"detail": "no"})),
    ("the daemon is down", httpx2.Response(502, json={"detail": "Ollama could not be reached."})),
    ("not json", httpx2.Response(200, content=b"<html>")),
    ("no list", httpx2.Response(200, json={"error": "x"})),
])
def test_an_unreadable_daemon_leaves_the_setting_and_says_so_in_the_log_once(fake_hostd, shipped, caplog, why, reply):
    """An unreadable daemon keeps the setting, warns once and is not asked again at once."""
    fake_hostd.on(PS, reply)
    with caplog.at_level("WARNING", logger="core.inference.daemon"):
        assert window.window_for(MODEL, provider="ollama-local") == shipped
        assert window.window_for(MODEL, provider="ollama-local") == shipped
    said = [r.getMessage() for r in caplog.records if r.name == "core.inference.daemon"]
    assert len(said) == 1 and "could not be read" in said[0] and "agent.local_window_tokens" in said[0], (why, said)
    assert daemon.unconfirmed("ollama-local", MODEL) is False
    assert len(fake_hostd.sent(PS)) == 1, "a failed read was asked again at once"


@pytest.mark.parametrize("slug", ["openai", "custom", "anthropic", None])
def test_only_the_ollama_row_is_asked(fake_hostd, slug):
    """No provider but Ollama is asked for its loaded models."""
    fake_hostd.on(PS, loaded((MODEL, 16384)))
    assert daemon.context_of(slug, MODEL) is None and daemon.unconfirmed(slug, MODEL) is False
    assert fake_hostd.requests == []


def test_an_ollama_too_old_to_state_a_context_is_the_setting_with_a_warning(fake_hostd, shipped, caplog):
    fake_hostd.on(PS, loaded((MODEL, None)))
    with caplog.at_level("WARNING", logger="core.inference.daemon"):
        assert window.window_for(MODEL, provider="ollama-local") == shipped
    assert "gives no context_length" in caplog.text


# ---------------------------------------------------------------------- the loop, over a stub daemon --


def _loop(brain, monkeypatch, fake_hostd, *, ps, prompt: str, tools=()):   # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)

    class _Attached:
        specs = list(tools)

        def defer(self, called=(), window=None):
            """These tests are about the daemon's window against a list sent whole."""

        def coerced(self, calls):
            return tuple(calls)

        def close(self):
            pass

    monkeypatch.setattr(AgentLoop, "_attach_mcp", lambda self, trace_id=None: _Attached())
    fake_hostd.on(PS, *ps)
    client = ScriptedClient(turn("answered"))
    client.provider = "ollama-local"
    adapter = AgentLoop(brain, client=client, model=MODEL)
    events = drive(adapter, Task(prompt=prompt, ns="memory"), Context(), Caps())
    return client, adapter, [e.status for e in events]


LONG = "x" * 80_000    # about 20K tokens: inside the shipped 32768, outside a daemon's 16384


def test_a_turn_too_big_for_the_daemons_context_is_refused_before_it_is_sent_with_the_reason(brain, fake_hostd, monkeypatch):   # noqa: F811
    client, adapter, statuses = _loop(brain, monkeypatch, fake_hostd, ps=[loaded((MODEL, 16384))], prompt=LONG)

    assert statuses == ["refused"] and client.seen == [], "a request the daemon would cut was sent"
    said = adapter.last_output
    assert "16,384" in said and "Ollama has qwen3.8:latest loaded with 16,384 tokens" in said, said
    assert "OLLAMA_CONTEXT_LENGTH" in said and "agent.local_window_tokens" in said, said


def test_the_same_turn_is_sent_when_the_daemon_holds_it(brain, fake_hostd, monkeypatch):   # noqa: F811
    """A turn the daemon's context holds is sent."""
    client, adapter, statuses = _loop(brain, monkeypatch, fake_hostd, ps=[loaded((MODEL, 32768))], prompt=LONG)
    assert statuses == ["ok"] and client.seen, adapter.last_output


def test_a_plugin_sized_turn_that_the_daemon_cannot_hold_names_the_daemon_and_not_the_message(brain, fake_hostd, monkeypatch):   # noqa: F811
    """Tools too big for the daemon's context refuse before sending, blaming the daemon, not the message."""
    from tests.agent.test_local_window import _plugin_tools

    client, adapter, statuses = _loop(brain, monkeypatch, fake_hostd, ps=[loaded((MODEL, 8192))], prompt="Draft a reply",
                                      tools=_plugin_tools())
    said = adapter.last_output
    assert statuses == ["refused"] and client.seen == []
    assert "no message could fit" in said and "Ollama has it loaded with 8,192 tokens" in said and "OLLAMA_CONTEXT_LENGTH" in said, said
    assert "Send less" not in said


def test_a_model_loaded_by_its_first_call_that_the_daemon_holds_is_answered(brain, fake_hostd, monkeypatch):   # noqa: F811
    """A model loaded by its first call with room enough is answered."""
    client, adapter, statuses = _loop(brain, monkeypatch, fake_hostd, prompt=LONG,
                                      ps=[loaded(), loaded((MODEL, 32768))])
    assert statuses == ["ok"] and len(client.seen) == 1 and adapter.last_output == "answered", adapter.last_output


def test_a_model_loaded_by_its_first_call_is_checked_when_it_answers_and_a_cut_answer_is_not_used(brain, fake_hostd, monkeypatch):   # noqa: F811
    """Nothing loaded: the guard has no number but the setting and sends."""
    client, adapter, statuses = _loop(brain, monkeypatch, fake_hostd, prompt=LONG,
                                      ps=[loaded(), loaded((MODEL, 16384))])

    assert len(client.seen) == 1, "the first call was not made, or was made twice"
    assert statuses[-1] == "refused" and adapter.last_output != "answered", "an answer to a request the daemon cut was used"
    assert "Ollama has qwen3.8:latest loaded with 16,384 tokens" in adapter.last_output, adapter.last_output
