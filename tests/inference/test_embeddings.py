"""`core.inference.embeddings`: a vector made on this machine and nowhere else, through the `openai` SDK to hostd's forward route for `ollama-local`."""

from __future__ import annotations

import json

import httpx2
import pytest

from core.clients import hostd as hostd_client
from core.config import routing as dial_mod
from core.inference import embeddings, sdk


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))


PATH = "/v1/openai/ollama-local/embeddings"


def vectors(inputs: list[str], model: str = "nomic-embed-text", **more) -> httpx2.Response:
    """One vector per input, in the order asked: `[len(text), index]`, so a swapped pair shows."""
    return httpx2.Response(200, json={
        "object": "list", "model": model,
        "data": [{"object": "embedding", "index": i, "embedding": [float(len(text)), float(i)]}
                 for i, text in enumerate(inputs)], **more})


def body_of(fake) -> dict:
    return json.loads(fake.sent(PATH)[-1].content)


def test_a_single_string_round_trips_to_one_embedding(fake_hostd):
    """One string is one vector, sent as a list with the capability and no key."""
    fake_hostd.on(PATH, vectors(["hello world"], usage={"prompt_tokens": 2, "total_tokens": 2}))
    answer = embeddings.embed({"model": "nomic-embed-text", "input": "hello world"})
    assert answer["object"] == "list" and answer["model"] == "nomic-embed-text"
    assert answer["data"] == [{"object": "embedding", "index": 0, "embedding": [11.0, 0.0]}]
    assert answer["usage"] == {"prompt_tokens": 2, "total_tokens": 2}
    assert body_of(fake_hostd) == {"model": "nomic-embed-text", "input": ["hello world"], "encoding_format": "float"}
    (sent,) = fake_hostd.sent(PATH)
    assert sent.headers["authorization"] == f"Bearer {fake_hostd.capability}"


def test_list_input_returns_one_embedding_per_item_in_order(fake_hostd):
    """Each item's vector lands at its own index, whatever order the server answered in."""
    fake_hostd.on(PATH, httpx2.Response(200, json={"object": "list", "model": "m", "data": [
        {"object": "embedding", "index": 2, "embedding": [3.0, 2.0]},
        {"object": "embedding", "index": 0, "embedding": [1.0, 0.0]},
        {"object": "embedding", "index": 1, "embedding": [2.0, 1.0]}]}))
    data = embeddings.embed({"input": ["a", "bb", "ccc"]})["data"]
    assert [row["index"] for row in data] == [0, 1, 2]
    assert [row["embedding"] for row in data] == [[1.0, 0.0], [2.0, 1.0], [3.0, 2.0]]


def test_the_embedder_setting_overrides_the_default(fake_hostd):
    """The shipped embedder answers when unset; the owner's setting replaces it."""
    fake_hostd.on(PATH, vectors(["hi"]), vectors(["hi"], "mxbai-embed-large"))
    embeddings.embed({"input": "hi"})
    assert body_of(fake_hostd)["model"] == "nomic-embed-text"
    overlay = dial_mod.overlay_path()
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('{"models": {"embedder": "mxbai-embed-large"}}', encoding="utf-8")
    embeddings.embed({"input": "hi"})
    assert body_of(fake_hostd)["model"] == "mxbai-embed-large"


def test_a_server_that_reports_no_usage_gets_an_estimate_and_never_a_missing_field(fake_hostd):
    """A reply with no usage still carries an estimated usage."""
    fake_hostd.on(PATH, vectors(["x" * 40]))
    usage = embeddings.embed({"input": "x" * 40})["usage"]
    assert usage == {"prompt_tokens": 10, "total_tokens": 10}


def test_what_hostd_refused_is_a_refusal_naming_its_sentence(fake_hostd):
    """hostd's refusal surfaces as a refusal with its sentence."""
    fake_hostd.on(PATH, httpx2.Response(403, json={"detail": "'ollama-local' has no endpoint."}))
    with pytest.raises(hostd_client.HostdRefused, match="has no endpoint"):
        embeddings.embed({"input": "hi"})


def test_hostd_that_does_not_answer_is_unavailable(fake_hostd, monkeypatch):
    """hostd down is unavailable, not a refusal."""
    def down(request):
        raise httpx2.ConnectError("refused")

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(down))
    with pytest.raises(hostd_client.HostdUnavailable):
        embeddings.embed({"input": "hi"})


def test_a_non_local_provider_is_refused_before_anything_is_sent(fake_hostd):
    with pytest.raises(hostd_client.HostdRefused, match="embeddings are local-only"):
        embeddings.embed({"model": "x", "input": "hi", "provider": "openai"})
    assert fake_hostd.requests == []


@pytest.mark.parametrize("body", [{"model": "x"}, {"model": "x", "input": []}, {"model": "x", "input": ""},
                                  {"model": "x", "input": ["ok", 7]}, {"model": "x", "input": 7}])
def test_an_input_that_is_not_a_string_or_a_list_of_strings_is_refused(fake_hostd, body):
    with pytest.raises(hostd_client.HostdRefused, match="input is required"):
        embeddings.embed(body)
    assert fake_hostd.requests == []


def test_a_wrong_number_of_vectors_is_reported_and_never_zipped(fake_hostd):
    fake_hostd.on(PATH, vectors(["only one"]))
    with pytest.raises(hostd_client.HostdRefused, match=r"returned 1 vector\(s\) for 2 input\(s\)"):
        embeddings.embed({"input": ["a", "b"]})


# ---------------------------------------------------------------- where the row answers --


def test_an_ollama_local_that_an_approved_endpoint_points_at_another_host_is_refused_and_nothing_is_sent(fake_hostd):
    from core.security import hoststore

    hoststore.grant("ollama-local", "http://10.123.0.50:11434/v1", approval_id=1, by="test")
    fake_hostd.on(PATH, vectors(["hello"]))

    with pytest.raises(hostd_client.HostdRefused, match="answers somewhere else"):
        embeddings.embed({"input": "hello"})

    assert fake_hostd.requests == [], "nothing left this process"
    assert embeddings.on_this_machine() is False


def test_an_ollama_local_approved_at_this_machines_own_address_is_still_this_machine(fake_hostd):
    from core.security import hoststore

    hoststore.grant("ollama-local", "http://127.0.0.1:11434/v1", approval_id=1, by="test")
    fake_hostd.on(PATH, vectors(["hello"]))

    assert embeddings.embed({"input": "hello"})["data"][0]["embedding"] == [5.0, 0.0]
    assert embeddings.on_this_machine() is True


def test_an_endpoint_store_that_cannot_be_read_is_not_this_machine(fake_hostd, monkeypatch):
    from core.security import hoststore

    def broken(*_a, **_k):
        raise hoststore.StoreError("unreadable")

    monkeypatch.setattr(hoststore, "endpoint_for", broken)
    fake_hostd.on(PATH, vectors(["hello"]))
    with pytest.raises(hostd_client.HostdRefused):
        embeddings.embed({"input": "hello"})
    assert fake_hostd.requests == []


@pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "qwen3-coder:480b-cloud", "kimi-k2:cloud", "deepseek-v3.1:671b-cloud"])
def test_a_cloud_model_is_never_an_embedder_even_on_this_machines_row(fake_hostd, name):
    """A signed-in Ollama daemon proxies a `-cloud` model to ollama.com: the text would leave the machine through the local row."""
    fake_hostd.on(PATH, vectors(["hello"]))
    with pytest.raises(hostd_client.HostdRefused, match="cloud"):
        embeddings.embed({"input": "hello", "model": name})
    assert fake_hostd.requests == []


def test_a_cloud_model_named_in_the_overlay_is_refused_when_it_is_asked_for(fake_hostd):
    overlay = dial_mod.overlay_path()
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('{"models": {"embedder": "gpt-oss:120b-cloud"}}', encoding="utf-8")
    fake_hostd.on(PATH, vectors(["hello"]))
    assert embeddings.chosen().model == "gpt-oss:120b-cloud"
    with pytest.raises(hostd_client.HostdRefused, match="cloud"):
        embeddings.embed({"input": "hello"})
    assert fake_hostd.requests == []
