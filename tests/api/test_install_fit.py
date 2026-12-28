"""An install card says, in one line, when the plugin's tools alone would fill the default local model's window."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.api.v1.plugins_fit import fit_of
from core.config import routing as dial_mod

POLICY = Path(__file__).resolve().parents[2] / "config" / "policy.json"


def _policy(tmp_path, monkeypatch, window: int) -> None:
    shipped = json.loads(POLICY.read_text())
    shipped["agent"]["local_window_tokens"] = window
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(shipped), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))


def _installed(tools: int, *, words: int = 120):
    """A plugin of `tools` tools, each carrying a schema about `words` words long: the shape `Installed` has for the one fact this reads."""
    names = [f"tool_{i}" for i in range(tools)]
    return SimpleNamespace(
        spec=SimpleNamespace(tools=tuple(names), identity=SimpleNamespace(name="github"), card_requires=None),
        tools=tuple({"name": n, "description": "word " * words, "inputSchema": {"type": "object", "properties": {"q": {"type": "string", "description": "word " * words}}}} for n in names))


@pytest.fixture
def chained(monkeypatch):
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (("ollama-local", "qwen2.5:7b-instruct"),))
    # What the daemon has loaded is a read through hostd; the window here is the setting's.
    monkeypatch.setattr("core.inference.daemon.context_of", lambda *args, **kwargs: None)


def test_a_plugin_whose_tools_alone_fill_the_local_window_says_so(chained, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, 16_384)
    said = fit_of(_installed(60))

    assert said is not None
    assert said["model"] == "qwen2.5:7b-instruct" and said["window"] == 16_384
    assert said["tools"] + 2048 >= 16_384, "its tools and the answer kept back fill the window"


def test_a_plugin_that_fits_says_nothing(chained, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, 16_384)
    assert fit_of(_installed(3)) is None
    assert fit_of(_installed(30)) is None, "half the tools, half the tokens: room is left for a message"


def test_the_same_plugin_fits_a_larger_window(chained, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, 16_384)
    assert fit_of(_installed(60)) is not None
    _policy(tmp_path, monkeypatch, 131_072)
    assert fit_of(_installed(60)) is None


def test_a_cloud_first_model_has_no_local_window_to_fill(tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, 16_384)
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (("anthropic", "claude-haiku-4-5"),))
    assert fit_of(_installed(60)) is None


def test_a_result_that_is_not_a_plugin_or_a_chain_with_no_member_says_nothing(chained, tmp_path, monkeypatch):
    _policy(tmp_path, monkeypatch, 16_384)
    assert fit_of(SimpleNamespace(shown={"space": {}})) is None
    assert fit_of(None) is None
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: ())
    assert fit_of(_installed(60)) is None
