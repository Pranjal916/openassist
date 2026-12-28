"""What a provider says it can run: `models.list` through the SDK to hostd's forward route for the slug."""

from __future__ import annotations

import argparse

import httpx2
import pytest

from core.clients import hostd as hostd_client
from core.inference import listing, modelcache, sdk
from core.security import hoststore
from tests.provider_replies import refusal


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))


ANTHROPIC = "/v1/anthropic/v1/models"
LOCAL = "/v1/openai/ollama-local/models"


def served(rows: list[dict]) -> httpx2.Response:
    return httpx2.Response(200, json={"object": "list", "data": rows})


def test_an_openai_compatible_listing_is_rows_by_id_with_a_window_only_where_the_server_published_one(fake_hostd):
    """A listing's window is the server's own number or none, and it is asked with the capability."""
    fake_hostd.on(LOCAL, served([
        {"id": "qwen3.8", "object": "model", "created": 1, "owned_by": "library"},
        {"id": "big", "object": "model", "created": 2, "owned_by": "x", "context_length": 131072},
        {"id": "odd", "object": "model", "created": 3, "owned_by": "x", "context_length": True},
        {"id": "", "object": "model", "created": 4, "owned_by": "x"},
    ]))
    answer = listing.list_models("ollama-local")
    assert (answer["provider"], answer["wire"]) == ("ollama-local", "openai-compat")
    assert answer["base_url"].startswith("http://") and answer["base_url"].endswith("/v1")
    assert answer["models"] == [
        {"id": "big", "created": 2, "owned_by": "x", "context_length": 131072},
        {"id": "odd", "created": 3, "owned_by": "x", "context_length": None},
        {"id": "qwen3.8", "created": 1, "owned_by": "library", "context_length": None}]
    (sent,) = fake_hostd.sent(LOCAL)
    assert sent.method == "GET" and sent.headers["authorization"] == f"Bearer {fake_hostd.capability}"


def test_a_vllm_listing_gives_its_window_as_max_model_len_and_context_length_wins_where_both_stand(fake_hostd):
    """vLLM's max_model_len is a window; context_length wins where both stand."""
    fake_hostd.on(LOCAL, served([
        {"id": "vllm-only", "object": "model", "created": 1, "owned_by": "vllm", "max_model_len": 32768},
        {"id": "both", "object": "model", "created": 2, "owned_by": "vllm", "context_length": 8192, "max_model_len": 32768},
        {"id": "odd", "object": "model", "created": 3, "owned_by": "vllm", "max_model_len": "32768"},
    ]))
    windows = {row["id"]: row["context_length"] for row in listing.list_models("ollama-local")["models"]}
    assert windows == {"vllm-only": 32768, "both": 8192, "odd": None}


def test_a_messages_listing_is_one_page_of_a_hundred_in_the_same_row_shape(fake_hostd):
    """An Anthropic listing is asked with the capability and never an API key."""
    fake_hostd.on(ANTHROPIC, httpx2.Response(200, json={"data": [
        {"type": "model", "id": "claude-b", "display_name": "Claude B", "created_at": "2026-02-19T00:00:00Z"},
        {"type": "model", "id": "claude-a", "display_name": "Claude A", "created_at": "2026-01-01T00:00:00Z"},
    ], "has_more": False, "first_id": "claude-b", "last_id": "claude-a"}))
    answer = listing.list_models("anthropic")
    assert (answer["provider"], answer["wire"]) == ("anthropic", "anthropic-messages")
    assert answer["models"] == [
        {"id": "claude-a", "created": "2026-01-01T00:00:00Z", "owned_by": "Claude A"},
        {"id": "claude-b", "created": "2026-02-19T00:00:00Z", "owned_by": "Claude B"}]
    (sent,) = fake_hostd.sent(ANTHROPIC)
    assert sent.method == "GET" and sent.url.params["limit"] == "100"
    assert sent.headers["authorization"] == f"Bearer {fake_hostd.capability}" and "x-api-key" not in sent.headers


def test_a_rate_limit_is_reported_and_not_waited_out(fake_hostd):
    """A listing's 429 is reported at once, not waited out."""
    fake_hostd.on(LOCAL, refusal(429, {"error": {"message": "slow"}}, **{"retry-after": "5"}), served([]))
    with pytest.raises(hostd_client.HostdRefused) as caught:
        listing.list_models("ollama-local")
    assert caught.value.status == 429 and fake_hostd.slept == [] and len(fake_hostd.sent(LOCAL)) == 1


def test_hostd_that_does_not_answer_is_unavailable_and_not_a_refusal(fake_hostd, monkeypatch):
    """hostd down is unavailable, not a refusal."""
    def down(request):
        raise httpx2.ConnectError("refused")

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(down))
    with pytest.raises(hostd_client.HostdUnavailable, match="hostd is not reachable"):
        listing.list_models("ollama-local")


def test_a_routers_own_word_on_which_models_it_can_serve_rides_the_row(fake_hostd):
    """FreeLLMAPI's `/v1/models` marks every row `available` and, when it is not, says why (`no_key`, `disabled`)."""
    fake_hostd.on(LOCAL, served([
        {"id": "llama-3.3-70b", "object": "model", "created": 0, "owned_by": "groq", "context_window": 131072, "context_length": 131072,
         "available": True, "unavailable_reason": None, "execution_status": "ready", "supported_parameters": ["tools"]},
        {"id": "agnes-1", "object": "model", "created": 0, "owned_by": "agnes", "available": False, "unavailable_reason": "no_key",
         "execution_status": "needsKey"},
        {"id": "nara-2", "object": "model", "created": 0, "owned_by": "nara", "available": False, "unavailable_reason": "disabled"},
        {"id": "plain", "object": "model", "created": 0, "owned_by": "x"},
        {"id": "odd", "object": "model", "created": 0, "owned_by": "x", "available": "no"},
    ]))

    rows = {m["id"]: m for m in listing.list_models("ollama-local")["models"]}

    assert rows["llama-3.3-70b"]["available"] is True and "unavailable_reason" not in rows["llama-3.3-70b"]
    assert (rows["agnes-1"]["available"], rows["agnes-1"]["unavailable_reason"]) == (False, "no_key")
    assert (rows["nara-2"]["available"], rows["nara-2"]["unavailable_reason"]) == (False, "disabled")
    assert "available" not in rows["plain"] and "available" not in rows["odd"]


def test_the_endpoint_shown_is_the_one_the_owner_approved(fake_hostd):
    url = "https://api.freellm.example/v1"
    hoststore.grant("custom", url, approval_id=1, by="test")
    fake_hostd.on("/v1/openai/custom/models", served([{"id": "m", "object": "model", "created": 1, "owned_by": "x"}]))

    assert listing.list_models("custom")["base_url"] == url


def test_an_unknown_slug_is_refused_and_nothing_is_sent(fake_hostd):
    with pytest.raises(hostd_client.HostdRefused, match="not a provider this build can list models for"):
        listing.list_models("not-in-the-catalog")
    assert fake_hostd.requests == []


def test_a_turn_with_no_capability_sends_nothing(fake_hostd, monkeypatch):
    monkeypatch.setattr(hostd_client, "_token", lambda: "")

    with pytest.raises(hostd_client.HostdRefused, match="no turn capability"):
        listing.list_models("ollama-local")
    assert fake_hostd.requests == []


def test_the_pickers_cache_is_filled_from_it(fake_hostd):
    fake_hostd.on(LOCAL, served([{"id": "qwen3.8", "object": "model", "created": 1, "owned_by": "x",
                                  "context_length": 32768}, {"id": "llama3", "object": "model", "created": 2,
                                                             "owned_by": "x"}]))

    assert modelcache.refresh_models("ollama-local") == 2
    assert modelcache.models_for("ollama-local") == ("llama3", "qwen3.8")
    assert modelcache.window_for("ollama-local", "qwen3.8") == 32768


def test_the_cli_models_verb_prints_what_the_endpoint_serves_and_caches_it(fake_hostd, capsys):
    from core.cli import providers as providers_mod

    fake_hostd.on(LOCAL, served([{"id": "qwen3.8", "object": "model", "created": 1, "owned_by": "x"}]))

    assert providers_mod._cmd_providers(argparse.Namespace(action="models", slug="ollama-local")) == 0

    out = capsys.readouterr().out
    assert "ollama-local at http://" in out and "serves 1:" in out and "    qwen3.8" in out
    assert modelcache.models_for("ollama-local") == ("qwen3.8",)


def test_the_cli_models_verb_says_what_was_refused(fake_hostd, capsys):
    from core.cli import providers as providers_mod

    fake_hostd.on(LOCAL, refusal(403, {"detail": "'ollama-local' has no endpoint."}))

    assert providers_mod._cmd_providers(argparse.Namespace(action="models", slug="ollama-local")) == 1
    assert "has no endpoint" in capsys.readouterr().err
