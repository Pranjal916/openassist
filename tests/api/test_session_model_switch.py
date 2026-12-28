"""`PATCH /api/v1/sessions/{id} {"model": ...}`: one conversation answers with a model the owner picked."""

from __future__ import annotations

import json

import pytest

from core.inference import modelcache
from tests.api.test_compat_parity import wired  # noqa: F401 (fixture, used by name)

CHAIN_MODEL = "qwen2.5:7b-instruct"
PICKED = "ollama-local/qwen3.8"


@pytest.fixture
def client(wired, monkeypatch):  # noqa: F811
    """`wired`, with a second model listed on `ollama-local` for a conversation to pick."""
    api, _conn = wired
    real = modelcache.models_for
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: (
        (CHAIN_MODEL, "qwen3.8", "nomic-embed-text") if slug == "ollama-local"
        else real(slug, *a, **k)))
    return api


def _session(client) -> str:
    return client.post("/api/v1/sessions", json={}).json()["id"]


def _turn(client, session_id: str, **body) -> dict:
    """One turn's `routed` frame."""
    with client.stream("POST", f"/api/v1/sessions/{session_id}/chat",
                       json={"content": "what is two plus two", **body}) as response:
        assert response.status_code == 200
        text = "".join(response.iter_text())
    marker = "event: routed\ndata: "
    start = text.index(marker) + len(marker)
    return json.loads(text[start:text.index("\n\n", start)])


def _pick(client, session_id: str, model):
    return client.patch(f"/api/v1/sessions/{session_id}", json={"model": model})


def test_a_turn_with_no_pick_is_routed_to_the_chain(client):
    assert _turn(client, _session(client))["model"] == CHAIN_MODEL


def test_the_routed_frame_names_the_model_the_conversation_picked(client):
    session_id = _session(client)

    picked = _pick(client, session_id, PICKED)

    assert picked.status_code == 200, picked.text
    assert picked.json()["model"] == PICKED
    assert _turn(client, session_id)["model"] == "qwen3.8"


def test_the_pick_belongs_to_that_conversation_alone(client):
    mine, other = _session(client), _session(client)
    _pick(client, mine, PICKED)

    assert _turn(client, other)["model"] == CHAIN_MODEL
    assert _turn(client, mine)["model"] == "qwen3.8"


def test_the_pick_is_read_back_on_the_conversation(client):
    session_id = _session(client)
    assert client.get(f"/api/v1/sessions/{session_id}").json()["model"] is None

    _pick(client, session_id, PICKED)

    assert client.get(f"/api/v1/sessions/{session_id}").json()["model"] == PICKED
    assert [s["model"] for s in client.get("/api/v1/sessions").json()
            if s["id"] == session_id] == [PICKED]


@pytest.mark.parametrize("auto", [None, "", "openassist-auto"])
def test_picking_auto_undoes_the_pick(client, auto):
    session_id = _session(client)
    _pick(client, session_id, PICKED)

    undone = _pick(client, session_id, auto)

    assert undone.status_code == 200 and undone.json()["model"] is None
    assert _turn(client, session_id)["model"] == CHAIN_MODEL


def test_a_turn_that_names_another_model_runs_that_one_and_keeps_the_pick(client):
    session_id = _session(client)
    _pick(client, session_id, PICKED)

    assert _turn(client, session_id, model=f"ollama-local/{CHAIN_MODEL}")["model"] == CHAIN_MODEL
    assert client.get(f"/api/v1/sessions/{session_id}").json()["model"] == PICKED


def test_a_turn_that_names_a_model_nobody_lists_is_refused_in_a_sentence_and_runs_on_nothing(client):
    """Invariant 6: a stale or mistyped pick never answers on another model."""
    session_id = _session(client)
    _pick(client, session_id, PICKED)

    refused = client.post(f"/api/v1/sessions/{session_id}/chat", json={"content": "two plus two", "model": "openai/gpt-gone"})

    assert refused.status_code == 422, refused.text
    assert "openai/gpt-gone" in refused.json()["detail"] and "did not run" in refused.json()["detail"]
    assert client.get(f"/api/v1/sessions/{session_id}").json()["model"] == PICKED


def test_a_turn_that_names_auto_runs_the_conversations_pick(client):
    """The browser sends Auto whenever it holds no pick of its own."""
    session_id = _session(client)
    _pick(client, session_id, PICKED)

    assert _turn(client, session_id, model="openassist-auto")["model"] == "qwen3.8"


@pytest.mark.parametrize("refused", [
    "openai/gpt-gone",              # an enrolled-looking name nobody listed
    "ollama-local/nomic-embed-text",  # listed by the provider, but an embedder answers nothing
    "qwen3.8",                      # a bare name: the slug decides the bill
    "openassist-raw",               # the compile switch dressed as a model
    "gpt-4o",
    7,
    ["ollama-local/qwen3.8"],
])
def test_a_model_the_picker_would_not_list_is_refused_and_nothing_moves(client, refused):
    session_id = _session(client)
    _pick(client, session_id, PICKED)

    answer = _pick(client, session_id, refused)

    assert answer.status_code == 422, answer.text
    assert client.get(f"/api/v1/sessions/{session_id}").json()["model"] == PICKED


def test_a_missing_conversation_is_a_404(client):
    assert _pick(client, "nope", PICKED).status_code == 404


def test_a_pick_whose_model_is_no_longer_listed_runs_on_the_chain_and_the_frame_says_so(
        client, monkeypatch):
    session_id = _session(client)
    _pick(client, session_id, PICKED)
    real = modelcache.models_for
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: (
        (CHAIN_MODEL,) if slug == "ollama-local" else real(slug, *a, **k)))

    assert _turn(client, session_id)["model"] == CHAIN_MODEL


def test_a_new_conversation_can_start_on_its_pick_in_one_call(client):
    """`POST /sessions {"model"}`: the New chat's pick and its row are one call, so a pick that fails leaves no row."""
    made = client.post("/api/v1/sessions", json={"model": PICKED})
    assert made.status_code == 201, made.text
    assert made.json()["model"] == PICKED
    assert _turn(client, made.json()["id"])["model"] == "qwen3.8"

    before = len(client.get("/api/v1/sessions").json())
    assert client.post("/api/v1/sessions", json={"model": "nobody/lists-this"}).status_code == 422
    assert len(client.get("/api/v1/sessions").json()) == before
