"""Every request core makes to hostd names its model call: `X-OA-Span`, the id the forward record and the custody row carry."""

from __future__ import annotations

import functools
import re

import httpx2
import pytest

from core.inference import embeddings, listing, sdk, sdk_openai
from core.inference.model import ProviderClient
from core.security import metered
from tests.provider_replies import anthropic_stream, openai_completion, refusal


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))


MESSAGES = [{"role": "user", "content": "hi"}]
SPAN = "0123456789abcdef0123456789abcdef"
HEX32 = re.compile(r"[0-9a-f]{32}")


def spans(fake) -> list[str | None]:
    return [request.headers.get(sdk.SPAN_HEADER) for request in fake.requests]


def test_the_header_name_is_the_one_hostd_reads():
    """core sends the span under the header hostd reads."""
    from hostd import forwards

    assert sdk.SPAN_HEADER == forwards.SPAN_HEADER


@pytest.mark.parametrize("slug,model,path,reply", [
    ("anthropic", "claude-sonnet-5-5", "/v1/anthropic/v1/messages", anthropic_stream("ok")),
    ("openai", "gpt-4o", "/v1/openai/openai/chat/completions", openai_completion("ok")),
    ("ollama-local", "qwen3.8", "/v1/openai/ollama-local/chat/completions", openai_completion("ok")),
])
def test_a_chat_call_and_its_settle_both_carry_the_span_the_loop_minted(slug, model, path, reply, fake_hostd):
    """A call and its settle carry the loop's span, so the spend joins its call."""
    fake_hostd.on(path, reply)
    with metered.streaming(metered.ANSWER, span=SPAN):
        ProviderClient(slug, metered=True).chat(MESSAGES, model=model)
    assert [r.url.path for r in fake_hostd.requests] == [path, "/v1/spend/settle"]
    assert spans(fake_hostd) == [SPAN, SPAN]


def test_a_call_nested_in_the_loops_own_does_not_inherit_its_span(fake_hostd):
    """A summary call inside an answer gets its own span, not the answer's."""
    fake_hostd.on("/v1/openai/openai/chat/completions", openai_completion("ok"))
    with metered.streaming(metered.ANSWER, span=SPAN):
        with metered.streaming("summary"):
            ProviderClient("openai", metered=True).chat(MESSAGES, model="gpt-4o")
    assert SPAN not in spans(fake_hostd) and HEX32.fullmatch(spans(fake_hostd)[0])


def test_a_retry_after_a_rate_limit_keeps_its_calls_span(fake_hostd):
    """Every try of one call carries the same span."""
    path = "/v1/openai/openai/chat/completions"
    fake_hostd.on(path, refusal(429, {"error": {"message": "slow"}}, **{"retry-after": "1"}), openai_completion("ok"))
    with metered.streaming(metered.ANSWER, span=SPAN):
        ProviderClient("openai", metered=True).chat(MESSAGES, model="gpt-4o")
    assert [r.url.path for r in fake_hostd.requests].count(path) == 2
    assert set(spans(fake_hostd)) == {SPAN}


def test_the_calls_that_bill_nothing_are_named_too(fake_hostd):
    """A listing, an embedding and Ollama's loaded list go through `sdk.unbilled`, which has no loop to mint for it."""
    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(200, json={"object": "list", "data": [{"id": "m", "object": "model"}]}))
    fake_hostd.on("/v1/anthropic/v1/models", httpx2.Response(200, json={"data": [], "has_more": False}))
    fake_hostd.on("/v1/openai/ollama-local/embeddings", httpx2.Response(200, json={"object": "list", "model": "m", "data": [
        {"object": "embedding", "index": 0, "embedding": [1.0]}]}))
    fake_hostd.on("/v1/openai/ollama-local/api/ps", httpx2.Response(200, json={"models": []}))

    listing.list_models("ollama-local")
    listing.list_models("anthropic")
    embeddings.embed({"model": "m", "input": "x"})
    sdk.unbilled(functools.partial(sdk_openai.loaded, slug="ollama-local"), timeout_s=5)

    assert len(fake_hostd.requests) == 4
    named = spans(fake_hostd)
    assert all(s and HEX32.fullmatch(s) for s in named) and len(set(named)) == 4
