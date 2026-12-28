"""Core talks to a model through the provider SDKs, pointed at hostd."""

from __future__ import annotations

import ast
import functools
import json
import socket
import threading
import time
from pathlib import Path

import httpx2
import pytest

from core.clients import hostd as hostd_client
from core.config import wire
from core.inference import model as model_mod
from core.inference import sdk, sdk_anthropic, sdk_openai
from core.inference.model import ModelUnavailable, ProviderClient, ToolCall
from tests.doubles import FakeHostd
from tests.provider_replies import anthropic_stream, openai_completion, openai_stream, refusal

CAP = FakeHostd.capability
MESSAGES = [{"role": "user", "content": "hi"}]
MESSAGES_URL = "/v1/anthropic/v1/messages"
CLAUDE = "claude-sonnet-5-5"
BASH = ("toolu_1", "bash", {"command": "ls"})
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "run it",
                                           "parameters": {"type": "object", "properties": {"command": {"type": "string"}}}}}]


def completions(slug: str = "openai") -> str:
    return f"/v1/openai/{slug}/chat/completions"


@pytest.fixture
def hostd(fake_hostd):
    return fake_hostd


@pytest.fixture
def watched(monkeypatch) -> list:
    """The deltas a watching turn is handed; also puts the call on its streamed lane."""
    got: list = []
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: lambda channel, text: got.append((channel, text)))
    return got


def unmarked(node):
    """`node` without its cache breakpoints: what the request says, apart from where it asks to be cached."""
    if isinstance(node, dict):
        return {k: unmarked(v) for k, v in node.items() if k != "cache_control"}
    return [unmarked(v) for v in node] if isinstance(node, list) else node


def body_of(fake: FakeHostd, path: str) -> dict:
    return json.loads(fake.sent(path)[-1].content)


def ask(slug: str = "anthropic", model: str = CLAUDE, **kw):
    return ProviderClient(slug, metered=True).chat(kw.pop("messages", MESSAGES), model=model, **kw)


# ----------------------------------------------------------------------------- the walls --

CALLS = [
    ("anthropic", CLAUDE, MESSAGES_URL, anthropic_stream("ok")),
    ("openai", "gpt-4o", completions("openai"), openai_completion("ok")),
    ("ollama-local", "qwen3.8", completions("ollama-local"), openai_completion("ok")),
    ("custom", "any/model", completions("custom"), openai_completion("ok")),
]


@pytest.mark.parametrize("slug,model,path,reply", CALLS)
def test_the_capability_is_the_only_credential_whatever_core_s_environment_holds(
        slug, model, path, reply, hostd, monkeypatch):
    """The SDKs read `*_API_KEY` from the environment when none is passed."""
    env = {"ANTHROPIC_API_KEY": "sk-ant-env-key-0001", "ANTHROPIC_AUTH_TOKEN": "env-auth-token-0002",
           "OPENAI_API_KEY": "sk-env-key-0003", "OPENAI_ADMIN_KEY": "sk-admin-env-0004"}
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    hostd.on(path, reply)

    ask(slug, model)

    assert [r.url.path for r in hostd.requests] == [path, "/v1/spend/settle"]
    for request in hostd.requests:
        assert request.headers["authorization"] == f"Bearer {CAP}"
        assert "x-api-key" not in request.headers
        everything = f"{dict(request.headers)} {request.content!r}"
        assert not [v for v in env.values() if v in everything]


def test_no_sdk_client_is_built_without_an_explicit_credential():
    """A new call site that forgot the credential would fall back to the environment."""
    built = []
    for path in Path(model_mod.__file__).parents[1].rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)) if "Anthropic(" in source or "OpenAI(" in source else ():
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in (
                    "Anthropic", "AsyncAnthropic", "OpenAI", "AsyncOpenAI", "AzureOpenAI"):
                built.append((path.name, {k.arg for k in node.keywords}))
    assert built and all({"auth_token", "api_key"} & keywords for _name, keywords in built), built


def test_the_sdk_paths_are_hostd_s_forward_routes(hostd):
    hostd.on(MESSAGES_URL, anthropic_stream("a")).on(completions("openai"), openai_completion("b"))
    ask("anthropic", CLAUDE)
    ask("openai", "gpt-4o")
    assert [r.url.path for r in hostd.requests if "settle" not in r.url.path] == [MESSAGES_URL, completions("openai")]


def test_a_turn_with_no_capability_sends_nothing(hostd, monkeypatch):
    monkeypatch.setattr(hostd_client, "_token", lambda: "")
    with pytest.raises(ModelUnavailable):
        ask("anthropic", CLAUDE)
    assert hostd.requests == []


def test_a_row_on_a_wire_this_build_does_not_speak_is_refused_before_anything_is_sent(hostd, monkeypatch):
    from core.security import admission

    monkeypatch.setattr(admission, "provider", lambda slug: {"slug": slug, "wire": "carrier-pigeon"})
    with pytest.raises(ModelUnavailable, match="not a provider this build can call"):
        ask("custom", "any/model")
    assert hostd.requests == []


# ------------------------------------------------------------ the cap, always named --

def test_the_output_cap_is_always_sent_and_named_the_way_each_wire_takes_it(hostd):
    """Each wire is sent the cap under its own field name."""
    hostd.on(MESSAGES_URL, anthropic_stream("a")).on(completions("openai"), openai_completion("b"))
    hostd.on(completions("ollama-local"), openai_completion("c"))
    ask("anthropic", CLAUDE, max_tokens=321)
    ask("openai", "gpt-4o", max_tokens=222)
    ask("ollama-local", "qwen3.8", max_tokens=111)
    assert body_of(hostd, MESSAGES_URL)["max_tokens"] == 321
    sent = body_of(hostd, completions("openai"))
    assert sent["max_completion_tokens"] == 222 and "max_tokens" not in sent
    sent = body_of(hostd, completions("ollama-local"))
    assert sent["max_tokens"] == 111 and "max_completion_tokens" not in sent


@pytest.mark.parametrize("slug,model,path,reply", [
    ("openai", "gpt-4o", completions("openai"), openai_completion("cut", finish="length")),
    ("anthropic", CLAUDE, MESSAGES_URL, anthropic_stream("cut", stop="max_tokens")),
])
def test_a_reply_cut_at_the_cap_is_truncated(slug, model, path, reply, hostd):
    """A reply that hit the output cap is truncated, not a whole answer."""
    hostd.on(path, reply)
    assert ask(slug, model).status == "truncated"


# ------------------------------------------------------------------- the prompt cache --

CONVERSATION = [{"role": "system", "content": "You are an assistant."}, {"role": "user", "content": "one"},
                {"role": "assistant", "content": "two"}, {"role": "user", "content": "three"},
                {"role": "assistant", "content": "four"}, {"role": "user", "content": "five"}]


def marked(body: dict) -> list[str]:
    """Where the request carries a cache breakpoint, in prompt order."""
    found = ["system"] if any("cache_control" in b for b in body.get("system") or []) else []
    found += [f"tool:{t['name']}" for t in body.get("tools") or [] if "cache_control" in t]
    for i, m in enumerate(body["messages"]):
        blocks = m["content"] if isinstance(m["content"], list) else []
        if any("cache_control" in b for b in blocks):
            found.append(f"message:{i}")
    return found


def test_a_call_with_tools_marks_the_system_block_the_last_tool_and_the_two_newest_messages(hostd):
    hostd.on(MESSAGES_URL, anthropic_stream("a"))
    ask(messages=CONVERSATION, tools=TOOLS + [{"type": "function", "function": {"name": "ls", "description": "list", "parameters": {"type": "object"}}}])
    body = body_of(hostd, MESSAGES_URL)
    assert marked(body) == ["system", "tool:ls", "message:3", "message:4"], "four at most, the API's limit; the last tool only"
    assert body["messages"][4]["content"][-1]["text"] == "five", "the words are unchanged"


def test_a_conversations_id_rides_only_to_a_row_that_takes_one_and_only_inside_the_loops_answers(hostd):
    hostd.on(completions("openai"), openai_completion("b")).on(completions("custom"), openai_completion("c"))
    with model_mod.metered_mod.streaming(model_mod.metered_mod.ANSWER, cache_key="conv-1"):
        ask("openai", "gpt-4o")
        ask("custom", "any/model")
    ask("openai", "gpt-4o")
    assert [json.loads(r.content).get("prompt_cache_key") for r in hostd.sent(completions("openai"))] == ["conv-1", None]
    assert "prompt_cache_key" not in body_of(hostd, completions("custom")), "a row that does not say it takes one is sent none"


# -------------------------------------------------------------------------- settlement --

def settle_of(fake: FakeHostd) -> dict:
    [settled] = [json.loads(r.content) for r in fake.requests if r.url.path == "/v1/spend/settle"]
    return settled


def test_an_anthropic_call_is_settled_from_the_sdk_s_usage(hostd):
    """An Anthropic reply settles its reservation with the usage it reported, cache reads and writes apart."""
    hostd.on(MESSAGES_URL, anthropic_stream(
        "ok", reservation=41, usage={"input_tokens": 10, "output_tokens": 20,
                                     "cache_read_input_tokens": 4, "cache_creation_input_tokens": 2}))
    result = ask()
    assert settle_of(hostd) == {"reservation": 41, "input_tokens": 10, "output_tokens": 20,
                                "cache_read_tokens": 4, "cache_write_tokens": 2}
    assert (result.tokens_in, result.tokens_out, result.cached_in) == (16, 20, 4)


@pytest.mark.parametrize("watching", [False, True])
def test_an_openai_call_is_settled_without_the_cache_it_reports_inside_prompt_tokens(hostd, watched, monkeypatch,
                                                                                    watching):
    """An OpenAI reply's cached tokens are settled once, not twice inside prompt_tokens."""
    if not watching:
        monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    reply = openai_stream if watching else openai_completion
    hostd.on(completions(), reply("ok", reservation=9, prompt=20, out=5, cached=8))
    result = ask("openai", "gpt-4o")
    assert settle_of(hostd) == {"reservation": 9, "input_tokens": 12, "output_tokens": 5,
                                "cache_read_tokens": 8, "cache_write_tokens": 0}
    assert (result.tokens_in, result.tokens_out, result.cached_in) == (20, 5, 8)


def test_a_streamed_call_asks_for_usage_and_a_buffered_one_does_not_stream(hostd, watched, monkeypatch):
    """A streamed call asks for usage so it can be settled; a buffered one is not streamed."""
    hostd.on(completions(), openai_stream("a"))
    ask("openai", "gpt-4o")
    sent = body_of(hostd, completions())
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), openai_completion("b"))
    ask("openai", "gpt-4o")
    assert "stream" not in body_of(hostd, completions())


@pytest.mark.parametrize("watching", [False, True])
def test_a_reply_that_reported_no_usage_leaves_the_reservation_at_its_estimate(hostd, watched, monkeypatch, watching):
    """A reply with no usage is not settled and says it reported none."""
    if not watching:
        monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), (openai_stream if watching else openai_completion)("ok", reservation=9, usage=False))
    result = ask("openai", "gpt-4o")
    assert result.text == "ok" and (result.tokens_in, result.tokens_out) == (0, 0)
    assert result.timings["usage_reported"] is False
    assert not hostd.sent("/v1/spend/settle")


@pytest.mark.parametrize("watching", [False, True])
def test_a_reply_whose_usage_is_all_zeros_is_a_reply_that_reported_none(hostd, watched, monkeypatch, watching):
    """All-zero usage is treated as no usage: nothing is settled at zero."""
    if not watching:
        monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), (openai_stream if watching else openai_completion)("ok", reservation=9, prompt=0, out=0, cached=0))
    result = ask("openai", "gpt-4o")
    assert (result.tokens_in, result.tokens_out, result.cached_in) == (0, 0, 0)
    assert result.timings["usage_reported"] is False
    assert not hostd.sent("/v1/spend/settle")


def answered(dialect, slug: str, model: str, *, emit=None) -> dict:
    """The dialect's own answer, before `ProviderClient` reads it."""
    payload = dialect.request(slug, model, MESSAGES, temperature=0.0, max_tokens=1024, tools=None, off=None)
    return sdk.call(functools.partial(dialect.run, slug=slug, payload=payload), timeout_s=30, first_token_s=None, on_delta=emit, wait_budget_s=0)


@pytest.mark.parametrize("watching", [False, True])
def test_an_openai_reply_s_reasoning_count_is_its_thought_and_one_with_none_is_not_reported(hostd, watching):
    """`completion_tokens_details.reasoning_tokens` is `thought_tokens`, inside `tokens_out`; no count is None, never 0."""
    reply, emit = (openai_stream, lambda *a: None) if watching else (openai_completion, None)
    hostd.on(completions(), reply("ok", out=1146, reasoning=1116))
    got = answered(sdk_openai, "openai", "gpt-4o", emit=emit)
    assert (got["tokens_out"], got["thought_tokens"]) == (1146, 1116)
    hostd.on(completions(), reply("ok", out=40))
    assert answered(sdk_openai, "openai", "gpt-4o", emit=emit)["thought_tokens"] is None


def test_the_thought_count_reaches_the_results_timings_and_an_answer_without_one_leaves_it_out(hostd, monkeypatch):
    """`timings.thought_tokens` is the dialect's count, None where the provider gave none; an answer that never said (a stopped one) has no key."""
    hostd.on(completions(), openai_completion("ok", out=1146, reasoning=1116), openai_completion("ok", out=40))
    assert ask("openai", "gpt-4o").timings["thought_tokens"] == 1116
    assert ask("openai", "gpt-4o").timings["thought_tokens"] is None
    monkeypatch.setattr(model_mod.sdk, "call", lambda run, **kw: {"text": "ok", "finish_reason": "stopped"})
    assert "thought_tokens" not in ask("openai", "gpt-4o").timings


def test_an_anthropic_reply_s_thinking_count_is_its_thought_and_one_with_none_is_not_reported(hostd):
    """`output_tokens_details.thinking_tokens` (sent on `message_delta`) is `thought_tokens`, inside `tokens_out`."""
    hostd.on(MESSAGES_URL, anthropic_stream("ok", thinking="hm", usage={"output_tokens": 1146, "output_tokens_details": {"thinking_tokens": 1116}}))
    got = answered(sdk_anthropic, "anthropic", CLAUDE)
    assert (got["tokens_out"], got["thought_tokens"]) == (1146, 1116)
    hostd.on(MESSAGES_URL, anthropic_stream("ok"))
    assert answered(sdk_anthropic, "anthropic", CLAUDE)["thought_tokens"] is None


def test_a_call_hostd_did_not_reserve_is_not_settled(hostd):
    """A call with no reservation sends nothing to the ledger."""
    hostd.on(completions("ollama-local"), openai_completion("ok", reservation=None))
    ask("ollama-local", "qwen3.8")
    assert [r.url.path for r in hostd.requests] == [completions("ollama-local")]


@pytest.mark.parametrize("failure", [refusal(500, {"error": {"message": "boom"}}), refusal(400, "no")])
def test_a_call_the_provider_refused_is_not_settled(hostd, failure):
    """A refused call is never settled."""
    hostd.on(completions(), failure)
    with pytest.raises(ModelUnavailable):
        ask("openai", "gpt-4o")
    assert not hostd.sent("/v1/spend/settle")



def test_a_ledger_that_will_not_settle_does_not_fail_a_turn_that_answered(hostd):
    hostd.on(MESSAGES_URL, anthropic_stream("still here"))
    hostd.on("/v1/spend/settle", refusal(503, {"detail": "ledger locked"}))
    assert ask().text == "still here"


# ----------------------------------------------------------------- what the loop reads --


def stopping_after(pieces: int, monkeypatch) -> list:
    from core.util.stopped import OwnerStopped

    got: list = []

    def emit(channel, text):
        got.append((channel, text))
        if len(got) >= pieces:
            raise OwnerStopped

    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: emit)
    return got


@pytest.mark.parametrize("slug,model,path,reply", [
    ("anthropic", CLAUDE, MESSAGES_URL, anthropic_stream("Hello there", calls=[BASH])),
    ("ollama-local", "qwen3.8", completions("ollama-local"), openai_stream("Hello there", calls=[BASH])),
])
def test_stop_ends_a_stream_that_is_being_written_with_what_was_said_and_no_tool_call(slug, model, path, reply, hostd, monkeypatch):
    """An owner's stop mid-stream keeps the words said and leaves no tool call to run."""
    got = stopping_after(1, monkeypatch)
    hostd.on(path, reply)
    result = ask(slug, model, tools=TOOLS)
    assert got, "the stream was never asked"
    assert result.text and "Hello there".startswith(result.text), f"the answer is what was said before the stop, got {result.text!r}"
    assert not result.tool_calls, "a stop leaves no tool call to run"


def test_a_watched_call_hands_over_thought_and_words_as_they_come(hostd, watched):
    """Thinking streams on its own channel, never as the answer."""
    hostd.on(MESSAGES_URL, anthropic_stream("Hello", thinking="hmm"))
    result = ask()
    assert watched == [("thinking", "hmm"), ("answer", "Hello")]
    assert (result.text, result.thinking) == ("Hello", "hmm")


@pytest.mark.parametrize("key", ["reasoning_content", "reasoning"])
def test_a_scratchpad_is_read_under_either_key_servers_use(hostd, watched, key):
    """A scratchpad under either key is thinking, not answer."""
    hostd.on(completions("ollama-local"), openai_stream("Hello", thinking="hmm"))
    result = ask("ollama-local", "qwen3.8")
    assert watched == [("thinking", "hmm"), ("answer", "He"), ("answer", "llo")]
    assert (result.text, result.thinking) == ("Hello", "hmm")


@pytest.mark.parametrize("slug,model,path,reply", [
    ("anthropic", CLAUDE, MESSAGES_URL, anthropic_stream("Hello there", calls=[BASH])),
    ("ollama-local", "qwen3.8", completions("ollama-local"), openai_stream("Hello there", calls=[BASH])),
])
def test_a_call_with_its_own_watch_streams_with_nobody_else_watching_and_the_watch_ends_it(slug, model, path, reply, hostd, monkeypatch):
    """The compaction summary asks `metered.streaming(watch=..."""
    monkeypatch.setattr(model_mod.metered_mod, "_LIVE_DELTA", None)
    seen: list = []

    def watch(channel, text):
        seen.append((channel, text))
        return len(seen) >= 1

    hostd.on(path, reply)
    with model_mod.metered_mod.streaming("compaction", watch=watch):
        result = ask(slug, model, tools=TOOLS)
    assert seen and result.text and "Hello there".startswith(result.text) and not result.tool_calls


def test_a_watch_that_never_ends_the_call_leaves_it_whole_and_one_that_fails_watches_nothing(hostd, monkeypatch):
    monkeypatch.setattr(model_mod.metered_mod, "_LIVE_DELTA", None)

    def broken(channel, text):
        raise RuntimeError("a watch that fails must not fail the call")

    hostd.on(completions("ollama-local"), openai_stream("Hello there"), openai_stream("Hello there"))
    with model_mod.metered_mod.streaming("compaction", watch=lambda channel, text: False):
        assert ask("ollama-local", "qwen3.8").text == "Hello there"
    with model_mod.metered_mod.streaming("compaction", watch=broken):
        assert ask("ollama-local", "qwen3.8").text == "Hello there"


def test_the_first_word_deadline_of_a_call_on_this_machine_grows_with_the_prompt_and_a_cloud_calls_does_not(monkeypatch):
    """A long prompt on this machine buys time to read it; a cloud call keeps its deadline."""
    seen: list[float] = []

    def call(run, *, timeout_s, first_token_s, on_delta, wait_budget_s, span, cuttable="", pick=""):
        seen.append(first_token_s)
        return {"text": "ok", "model": "m", "tokens_in": 1, "tokens_out": 1, "tool_calls": []}

    monkeypatch.setattr(model_mod.sdk, "call", call)
    long = [{"role": "user", "content": "w" * 56_000}]               # about 14,000 tokens: 140 s more at 100 a second
    ProviderClient("ollama-local", on_machine=True).chat(long, model="m", first_token_s=60.0)
    ProviderClient("ollama-local", on_machine=True).chat(MESSAGES, model="m", first_token_s=60.0)
    ProviderClient("openai").chat(long, model="m", first_token_s=60.0)
    ProviderClient("ollama-local", on_machine=True).chat(long, model="m", first_token_s=None)
    assert 195 < seen[0] < 205 and 60.0 < seen[1] < 60.5 and seen[2] == 60.0 and seen[3] is None


def test_the_call_tells_hostd_how_long_it_will_wait_for_a_first_word_so_a_long_cold_read_is_not_cut_off_at_hostds_default(hostd):
    """hostd is told the first-word wait, capped by the call's own timeout."""
    hostd.on(completions("ollama-local"), openai_completion("ok"))
    long = [{"role": "user", "content": "w" * 56_000}]               # about 14,000 tokens: 140 s more at 100 a second
    ProviderClient("ollama-local", on_machine=True).chat(long, model="m", first_token_s=60.0, timeout_s=900.0)
    ProviderClient("ollama-local", on_machine=True).chat(long, model="m", first_token_s=60.0, timeout_s=90.0)
    ProviderClient("ollama-local", on_machine=True).chat(long, model="m", first_token_s=None, timeout_s=900.0)
    waits = [r.headers.get("x-oa-wait-s") for r in hostd.sent(completions("ollama-local"))]
    assert 195 < float(waits[0]) < 206 and waits[1] == "90" and waits[2] is None


def test_a_call_never_waits_or_asks_hostd_to_wait_past_the_ceiling_hostd_holds_to(hostd):
    """No first-word wait, ours or hostd's, passes the ceiling."""
    hostd.on(completions("ollama-local"), openai_completion("ok"))
    huge = [{"role": "user", "content": "w" * 800_000}]              # about 200,000 tokens: 2,000 s at 100 a second
    ProviderClient("ollama-local", on_machine=True).chat(huge, model="m", first_token_s=60.0, timeout_s=5_000.0)
    ProviderClient("ollama-local", on_machine=True).chat(MESSAGES, model="m", first_token_s=5_000.0, timeout_s=5_000.0)
    waits = [r.headers.get("x-oa-wait-s") for r in hostd.sent(completions("ollama-local"))]
    assert waits == [str(int(wire.FIRST_WORD_WAIT_CEILING_S))] * 2
    assert sdk.Deadline(5_000.0, 5_000.0).seconds == wire.FIRST_WORD_WAIT_CEILING_S
    assert sdk.Deadline(60.0, 5_000.0).seconds == 60.0, "a deadline under the ceiling is the caller's own"


def test_a_call_that_is_slow_past_the_ceiling_reports_the_ceiling_not_the_wait_it_wanted(monkeypatch, hostd):
    """The error the owner reads names what was waited, not the 2,000 s the prompt's allowance asked for."""
    monkeypatch.setattr(wire, "FIRST_WORD_WAIT_CEILING_S", 1.0)
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)

    def goes_quiet(request):
        time.sleep(1.1)
        raise httpx2.ReadTimeout("timed out")

    hostd.on(completions("ollama-local"), goes_quiet)
    with pytest.raises(ModelUnavailable) as caught:
        ProviderClient("ollama-local", on_machine=True).chat(MESSAGES, model="m", first_token_s=500.0, timeout_s=900.0)
    assert caught.value.status == model_mod.SLOW
    assert caught.value.human == "m sent nothing for 1 s, the longest a first word is waited for"


# ------------------------------------------------------------------- the request shape --


def test_sampling_is_dropped_where_the_api_removed_it_and_kept_elsewhere(hostd):
    """A model that refuses temperature is never sent it; one that takes it is."""
    hostd.on(MESSAGES_URL, anthropic_stream("ok"))
    ask(model=CLAUDE, temperature=0.3)
    assert "temperature" not in body_of(hostd, MESSAGES_URL)
    ask(model="claude-haiku-4-5", temperature=0.3)
    assert body_of(hostd, MESSAGES_URL)["temperature"] == 0.3


def test_the_tool_turns_of_a_conversation_become_blocks_the_messages_api_takes(hostd):
    history = [
        {"role": "user", "content": "list two dirs"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": "ls a"})}},
            {"id": "t2", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": "ls b"})}}]},
        {"role": "tool", "tool_call_id": "t1", "name": "bash", "content": "A"},
        {"role": "tool", "tool_call_id": "t2", "name": "bash", "content": "B"},
    ]
    hostd.on(MESSAGES_URL, anthropic_stream("done"))
    ask(messages=history, tools=TOOLS)
    assert unmarked(body_of(hostd, MESSAGES_URL))["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "list two dirs"}]},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "bash", "input": {"command": "ls a"}},
            {"type": "tool_use", "id": "t2", "name": "bash", "input": {"command": "ls b"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "A"},
                                     {"type": "tool_result", "tool_use_id": "t2", "content": "B"}]},
    ]


def test_hostds_own_refusal_of_a_field_is_said_and_never_retried_without_it(hostd, caplog):
    hostd.on(MESSAGES_URL, refusal(400, {"detail": "'temperature' is not a field this route forwards."}, **{"X-OA-Refused-By": "hostd"}),
             anthropic_stream("ok"))
    with pytest.raises(ModelUnavailable):
        ask(model="claude-haiku-4-5", temperature=0.3)
    assert len(hostd.sent(MESSAGES_URL)) == 1
    assert "hostd refused the shape" in caplog.text


def test_a_thinking_control_the_model_refuses_is_taken_back_remembered_and_said_once(hostd, monkeypatch, caplog):
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    monkeypatch.setattr(model_mod, "_REFUSED", set())
    hostd.on(completions("custom"), refusal(400, {"error": {"message": "unknown field reasoning_effort"}}),
             openai_completion("ok"), openai_completion("ok"))
    client = ProviderClient("custom", metered=True)
    client.pick = "chat"
    first, second = (client.chat(MESSAGES, model="any/model") for _ in range(2))
    sent = [json.loads(r.content) for r in hostd.sent(completions("custom"))]
    assert first.text == "ok" and sent[0]["reasoning_effort"] == "low" and not any("reasoning_effort" in body for body in sent[1:])
    assert len(sent) == 3, "the second call is not refused again"
    assert first.timings["effort"] == second.timings["effort"] == {"asked": "low", "sent": None}
    assert caplog.text.count("refused the thinking setting") == 1 and model_mod.refused_effort("custom", "any/model")


def test_a_model_that_says_it_cannot_think_is_asked_again_without_the_thinking_field_and_remembered(hostd, monkeypatch, caplog):
    """Ollama's 400 names no field ("does not support thinking"): the thinking field still goes, once, and is remembered."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    monkeypatch.setattr(model_mod, "_REFUSED", set())
    hostd.on(completions("ollama-local"), refusal(400, {"error": {"message": '"qwen2.5:7b-instruct" does not support thinking'}}),
             openai_completion("ok"), openai_completion("ok"))
    client = ProviderClient("ollama-local", metered=True)
    client.pick = "chat"
    first, _ = (client.chat(MESSAGES, model="qwen2.5:7b-instruct") for _ in range(2))
    sent = [json.loads(r.content) for r in hostd.sent(completions("ollama-local"))]
    assert first.text == "ok" and sent[0]["reasoning_effort"] == "low" and not any("reasoning_effort" in body for body in sent[1:])
    assert len(sent) == 3, "the second call is not refused again"
    assert caplog.text.count("refused the thinking setting") == 1 and model_mod.refused_effort("ollama-local", "qwen2.5:7b-instruct")


def test_a_400_that_is_not_about_thinking_is_not_asked_again(hostd, monkeypatch):
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    monkeypatch.setattr(model_mod, "_REFUSED", set())
    hostd.on(completions("ollama-local"), refusal(400, {"error": {"message": '"qwen3-thinking" is longer than the context window'}}),
             openai_completion("ok"))
    client = ProviderClient("ollama-local", metered=True)
    client.pick = "chat"
    with pytest.raises(ModelUnavailable):
        client.chat(MESSAGES, model="qwen3-thinking")
    assert len(hostd.sent(completions("ollama-local"))) == 1 and not model_mod.refused_effort("ollama-local", "qwen3-thinking")


def refuses(message):
    return refusal(400, {"type": "error", "error": {"type": "invalid_request_error", "message": message}})


def test_a_model_that_refuses_two_fields_in_turn_is_asked_until_it_stops_refusing(hostd):
    """Each retry drops exactly the field the 400 named."""
    hostd.on(MESSAGES_URL, refuses("`temperature` is not supported for this model"),
             refuses("thinking: disabled is not supported for this model"), anthropic_stream("ok"))
    assert ask(model="claude-haiku-4-5", temperature=0.3, think=False).text == "ok"
    sent = [json.loads(r.content) for r in hostd.sent(MESSAGES_URL)]
    assert len(sent) == 3, "refused twice, answered the third time"
    assert "temperature" in sent[0] and "thinking" in sent[0]
    assert ("temperature" in sent[1]) != ("thinking" in sent[1]), "each retry drops exactly the field the 400 named"
    assert "temperature" not in sent[2] and "thinking" not in sent[2]


def test_the_retries_stop_when_the_400_names_something_that_is_not_ours_to_drop(hostd):
    """A 400 about a field we cannot drop ends the retries."""
    hostd.on(MESSAGES_URL, refuses("`temperature` is not supported for this model"),
             refuses("max_tokens: too large for this model"), anthropic_stream("ok"))
    with pytest.raises(ModelUnavailable, match="max_tokens"):
        ask(model="claude-haiku-4-5", temperature=0.3)
    assert len(hostd.sent(MESSAGES_URL)) == 2


def test_a_field_already_dropped_is_not_dropped_again(hostd):
    """A 400 naming a field already gone is not retried with the same request."""
    again = refuses("`temperature` is not supported for this model")
    hostd.on(MESSAGES_URL, again, again, anthropic_stream("ok"))
    with pytest.raises(ModelUnavailable):
        ask(model="claude-haiku-4-5", temperature=0.3)
    assert len(hostd.sent(MESSAGES_URL)) == 2


@pytest.mark.parametrize("status", [401, 422, 500])
def test_only_a_400_is_read_for_a_refused_field(hostd, monkeypatch, status):
    """Only a 400 is read for a refused field; other statuses are not retried."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions("ollama-local"), refusal(status, {"error": {"message": "reasoning_effort: the provider is busy"}}),
             openai_completion("ok"))
    with pytest.raises(ModelUnavailable):
        ask("ollama-local", "qwen3.8", think=False)
    assert len(hostd.sent(completions("ollama-local"))) == 1


# ------------------------------------------------------------------------------ failures --


def test_a_rate_limit_that_names_its_wait_is_waited_out_inside_the_budget(hostd, monkeypatch):
    """A 429 with a short Retry-After is waited once, and only the answer settles."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(429, {"error": {"message": "slow down"}}, **{"retry-after": "12"}),
             openai_completion("ok"))
    result = ask("openai", "gpt-4o")
    assert result.text == "ok" and hostd.slept == [12.0]
    assert result.timings == {"attempts": [{"status": 429, "waited_s": 12.0}], "thought_tokens": None}
    assert len(hostd.sent("/v1/spend/settle")) == 1, "the failed try was dropped by hostd, so only the answer settles"


def test_a_short_wait_named_only_in_the_body_is_waited_out_once(hostd, monkeypatch):
    """A router's retryAtMs in the body is a wait like Retry-After."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions("custom"), refusal(429, {"error": {"message": "tpm-limit",
                                                              "retryAtMs": int((time.time() + 12) * 1000)}}),
             openai_completion("ok"))
    assert ask("custom", "any/model").text == "ok"
    assert len(hostd.slept) == 1 and 10.0 <= hostd.slept[0] <= 12.0


def test_a_wait_past_the_single_wait_cap_fails_at_once_carrying_the_wait(hostd, monkeypatch):
    """A wait past the cap is not slept: the call fails at once carrying it."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(429, {"error": {"message": "slow"}}, **{"retry-after": "600"}), openai_completion("ok"))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert hostd.slept == [] and len(hostd.sent(completions())) == 1
    assert (caught.value.status, caught.value.retry_after_s) == (429, 600.0)


def test_a_wait_the_budget_cannot_cover_is_left_to_the_chain(hostd, monkeypatch):
    """A wait longer than the turn's wait budget is not slept here."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(429, {"error": {"message": "slow down"}}, **{"retry-after": "12"}))
    client = ProviderClient("openai", metered=True)
    client.wait_budget_s = 5.0
    with pytest.raises(ModelUnavailable) as caught:
        client.chat(MESSAGES, model="gpt-4o")
    assert (caught.value.status, caught.value.retry_after_s) == (429, 12.0)
    assert caught.value.attempts == [{"status": 429, "waited_s": 0.0}] and hostd.slept == []


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404])
def test_a_refusal_that_a_second_try_would_not_change_is_not_retried(hostd, monkeypatch, status):
    """A 4xx refusal is not retried even when it names a wait."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(status, {"detail": "no"}, **{"retry-after": "1"}))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert caught.value.status == status and len(hostd.sent(completions())) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_hostd_made_itself_is_told_apart_from_the_providers_refusing_its_key(hostd, monkeypatch, status):
    """hostd's own refusal never blames the key and was sent nowhere; a provider's was sent."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(status, {"detail": "bad or missing bearer token"}, **{sdk.REFUSED_BY_HEADER: "hostd"}))
    with pytest.raises(ModelUnavailable) as ours:
        ask("openai", "gpt-4o")
    assert ours.value.status == status and ours.value.by_hostd is True
    assert "vault service refused the call" in ours.value.human and "key" not in ours.value.human
    assert ours.value.before_send is True, "hostd refused before forwarding: the provider was sent nothing"

    hostd.on(completions(), refusal(status, {"error": {"message": "Invalid API key"}}))
    with pytest.raises(ModelUnavailable) as theirs:
        ask("openai", "gpt-4o")
    assert theirs.value.status == status and theirs.value.by_hostd is False
    assert "refused the key" in theirs.value.human
    assert theirs.value.before_send is False, "the provider answered, so the prompt reached it"


@pytest.mark.parametrize("tags, sent", [
    ({sdk.REFUSED_BY_HEADER: "hostd", sdk.NOT_SENT_HEADER: "1"}, False),   # hostd's connect error: the call never left
    ({sdk.REFUSED_BY_HEADER: "hostd"}, True),                              # hostd's 502 after a send error: it may have been billed
    ({sdk.NOT_SENT_HEADER: "1"}, True),                                    # a provider cannot say it was not sent
])
def test_a_bad_gateway_from_hostd_is_unsent_only_when_hostd_says_so(hostd, monkeypatch, tags, sent):
    """A 502 counts as unsent only on hostd's own tag."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(502, {"detail": "openai could not be reached."}, **tags))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert caught.value.before_send is (not sent)


def test_a_call_whose_connection_never_opened_is_asked_again_once_at_once(hostd, monkeypatch):
    """Two page reads met hostd's CONNECT timeout to a router on this machine and failed the fetch. Nothing left, so
    one more try costs nothing; a second unsent 502 is the answer, and still unsent."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    unsent = refusal(502, {"detail": "custom could not be reached."}, **{sdk.REFUSED_BY_HEADER: "hostd", sdk.NOT_SENT_HEADER: "1"})
    hostd.on(completions("custom"), unsent, openai_completion("ok"))
    result = ask("custom", "any/model")
    assert result.text == "ok" and hostd.slept == [] and len(hostd.sent(completions("custom"))) == 2
    assert result.timings["attempts"] == [{"status": 502, "waited_s": 0.0}]

    hostd.on(completions("custom"), unsent)
    with pytest.raises(ModelUnavailable) as caught:
        ask("custom", "any/model")
    assert len(hostd.sent(completions("custom"))) == 4 and caught.value.before_send is True


def test_a_retry_that_ends_in_hostds_own_refusal_is_still_a_call_the_provider_received(hostd, monkeypatch):
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(429, {"error": {"message": "slow down"}}, **{"retry-after": "2"}),
             refusal(401, {"detail": "bad or missing bearer token"}, **{sdk.REFUSED_BY_HEADER: "hostd"}))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert caught.value.by_hostd is True and len(caught.value.attempts) == 2
    assert caught.value.before_send is False


def test_a_proxy_refusal_reaches_the_owners_facts_and_the_models_line_still_says_could_not_be_reached(hostd, monkeypatch):
    """The line is quoted to the model on the next turn (`blocks.closing_marker`): it must learn nothing of the network from it."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(502, {"detail": "openai could not be reached."}, **{
        sdk.REFUSED_BY_HEADER: "hostd", sdk.NOT_SENT_HEADER: "1", "X-OA-Unreached": "proxy_refused llm.example.com:443"}))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert caught.value.unreached == {"host": "llm.example.com", "port": 443}
    assert len(hostd.sent(completions())) == 1, "a proxy that refused the host refuses it again"
    assert "llm.example.com" not in caught.value.human + caught.value.account + str(caught.value)
    assert caught.value.human.endswith("openai could not be reached (no connection opened; nothing was sent)")


def test_a_403_about_one_model_is_told_in_words_that_do_not_blame_the_key(hostd, monkeypatch):
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(403, {"error": {"message": "Your organization must be verified to use the model `o3`."}}))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "o3")
    assert caught.value.status == 403 and caught.value.by_hostd is False
    assert caught.value.human == "o3 did not answer: openai has not opened this model to your key (403)"


def test_hostd_that_cannot_be_reached_is_an_unreachable_provider(hostd, monkeypatch):
    """hostd down is an unreachable provider with no status."""
    def down(request):
        raise httpx2.ConnectError("refused")

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(down))
    with pytest.raises(ModelUnavailable) as caught:
        ask()
    assert caught.value.status is None and "could not be reached" in caught.value.human


def test_a_stream_that_failed_after_words_never_goes_to_another_try_and_keeps_its_words(hostd, watched):
    """A stream that failed after words is not retried, keeps them, and is not settled."""
    hostd.on(MESSAGES_URL, anthropic_stream("Hel", fail_after=True))
    with pytest.raises(ModelUnavailable) as caught:
        ask()
    assert caught.value.spoke and caught.value.partial == "Hel" and len(hostd.sent(MESSAGES_URL)) == 1
    assert not hostd.sent("/v1/spend/settle"), "a cut stream stays at hostd's estimate"


def test_a_stream_that_only_thought_aloud_before_failing_has_not_spoken(hostd, watched):
    """Thinking before a failure is not words said and leaves no partial answer."""
    hostd.on(completions(), openai_stream(thinking="hmm", fail_after=True))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert not caught.value.spoke and caught.value.partial == "" and watched == [("thinking", "hmm")]


def test_a_stream_closed_before_the_model_finished_is_a_failure_not_a_short_answer(hostd, watched):
    hostd.on(MESSAGES_URL, anthropic_stream("Hel", cut=True))
    with pytest.raises(ModelUnavailable) as caught:
        ask()
    assert caught.value.spoke and not hostd.sent("/v1/spend/settle"), "partial usage must not settle as a finished call"


def test_an_answer_with_no_choices_is_a_failure_not_an_index_error(hostd, monkeypatch):
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions("custom"), httpx2.Response(200, json={"id": "c", "object": "chat.completion", "created": 1,
                                                                "model": "m", "choices": []}))
    with pytest.raises(ModelUnavailable, match="no choices"):
        ask("custom", "any/model")


# --------------------------------------------------------------- the first-token deadline --

def stalled_server(*, headers: bool) -> tuple[int, threading.Thread]:
    """A listener that answers with headers and a keep-alive frame (or nothing) and then goes quiet."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def serve():
        conn, _ = server.accept()
        conn.recv(65536)
        if headers:
            frame = b'event: ping\ndata: {"type": "ping"}\n\n'
            conn.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
                         + hex(len(frame))[2:].encode() + b"\r\n" + frame + b"\r\n")
        time.sleep(4)
        conn.close()
        server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return server.getsockname()[1], thread


@pytest.mark.slow
@pytest.mark.parametrize("headers", [True, False])
def test_a_provider_that_says_nothing_by_the_deadline_is_slow_even_while_it_keeps_the_line_warm(
        headers, monkeypatch, watched):
    """Headers and a keep-alive frame are not a word: the first-word deadline still fires."""
    port, _thread = stalled_server(headers=headers)
    for name in ("OPENASSIST_HOSTD_URL", "OPENASSIST_HOST_ADAPTER_URL"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{port}")
    monkeypatch.setattr(hostd_client, "_token", lambda: CAP)
    began = time.monotonic()
    with pytest.raises(ModelUnavailable) as caught:
        ask(first_token_s=1.0, timeout_s=30.0)
    assert caught.value.status == model_mod.SLOW and not caught.value.spoke
    assert caught.value.human == f"{CLAUDE} sent nothing for 1 s"
    assert time.monotonic() - began < 3.0


# ------------------------------------------------------ what the deleted wire's tests held, on this lane --


def test_a_failure_that_names_no_wait_is_not_asked_again_and_every_try_is_recorded(hostd, monkeypatch):
    """The SDK lane retries ONLY on the provider's own hint (at most 20 s), and records each try."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    for status, headers, tries in ((429, {}, 1), (503, {}, 1), (429, {"retry-after": "0"}, 4),
                                   (403, {"retry-after": "0"}, 1), (400, {}, 1)):
        hostd.requests.clear()
        hostd.on(completions(), refusal(status, {"error": {"message": "busy"}}, **headers))
        with pytest.raises(ModelUnavailable) as caught:
            ask("openai", "gpt-4o")
        assert len(hostd.sent(completions())) == tries, f"{status} {headers} was attempted {len(hostd.sent(completions()))} times"
        assert [a["status"] for a in caught.value.attempts] == [status] * tries


def test_the_stream_asks_the_loop_between_pieces_and_stops_when_the_owner_has(monkeypatch):
    """`metered.streaming(..., stopped=)` is the loop's question, asked by `live_delta`'s callback at most every STOP_EVERY_S, after the piece is handed on."""
    from core.obs import log as obslog
    from core.security import metered
    from core.util.stopped import OwnerStopped

    seen: list = []
    monkeypatch.setattr(metered, "_LIVE_DELTA", lambda trace, label, channel, block, text: seen.append(text))
    monkeypatch.setattr(obslog, "current_trace", lambda: "trace-1234567890")
    monkeypatch.setattr(metered, "STOP_EVERY_S", 0.0)
    answers = iter([False, False, True])

    with metered.streaming(metered.ANSWER, stopped=lambda: next(answers)):
        emit = metered.live_delta()
        emit("answer", "one ")
        emit("answer", "two ")
        with pytest.raises(OwnerStopped):
            emit("answer", "three")
    assert seen == ["one ", "two ", "three"], "the piece in hand is handed on before the stop"

    def broken():
        raise RuntimeError("the run row could not be read")

    with metered.streaming(metered.ANSWER, stopped=broken):
        metered.live_delta()("answer", "still going")
    with metered.streaming(metered.ANSWER):
        metered.live_delta()("answer", "nobody asks")
    assert seen[-2:] == ["still going", "nobody asks"]


def test_a_refusal_because_the_sentinel_cannot_be_asked_names_the_guard_and_blames_no_model(hostd, monkeypatch):
    """hostd could not check the turn's pass (the sentinel is down)."""
    from core.inference import chain

    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(503, {"detail": "the guard (sentinel) is not answering, so this turn's pass cannot be checked"},
                                    **{sdk.REFUSED_BY_HEADER: "hostd", sdk.GUARD_DOWN_HEADER: "1"}))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    exc = caught.value
    assert exc.guard_down and exc.by_hostd and exc.before_send
    assert exc.human == "gpt-4o did not answer: the guard (sentinel) is down, so the vault could not check this turn"
    assert chain.classify(exc.status, exc.account, by_hostd=True, guard_down=True) == (chain.GUARD_DOWN, False, False)
    assert chain.classify(503, "no upstream", by_hostd=True) != (chain.GUARD_DOWN, False, False), "without the tag a 503 is classified as ever"


def test_a_503_hostd_made_for_another_reason_is_not_the_guard(hostd, monkeypatch):
    """Only the guard tag makes a hostd 503 the guard being down."""
    monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(completions(), refusal(503, {"detail": "forward-record-unavailable"}, **{sdk.REFUSED_BY_HEADER: "hostd"}))
    with pytest.raises(ModelUnavailable) as caught:
        ask("openai", "gpt-4o")
    assert caught.value.guard_down is False and "guard" not in caught.value.human


# ----------------------------------------------------------------------------- the pick label (rt-75) --


@pytest.fixture
def admitted(monkeypatch):
    """The admission gate answers yes for any provider, off this machine and keyed, so `client_for` builds the client it always builds."""
    from core.security import admission

    monkeypatch.setattr(admission, "needs_a_key", lambda provider, base_url=None: False)
    monkeypatch.setattr(admission, "assert_provider_admitted", lambda provider, **_: ({}, "https://provider.invalid"))
    monkeypatch.setattr(admission, "on_machine_here", lambda provider, endpoint, row=None: False)
    monkeypatch.setattr(admission, "declared_free", lambda provider, endpoint: False)


def _resolved(role: str, rule: str):
    from core.inference import resolve as resolve_mod

    return resolve_mod.Resolved((("openai", "gpt-4o"),), role, "test", getattr(resolve_mod, rule))


PICKS = [
    # The chat turn, and a task's run, are built by the loop's executor (`core/agent/loop/executors.py`) as the chat role on the member it names.
    ("a chat turn or a task's run", lambda: model_mod.client_for("chat", provider="openai", model="gpt-4o"), "chat"),
    # A background job's other members (`core/jobs/asker.py`).
    ("a background member", lambda: model_mod.client_for("background", provider="openai", model="gpt-4o"), "background"),
    # A role the owner named a model for: the role, no `:auto`.
    ("a role the owner set", lambda: model_mod.client_for_role("utility", resolved=_resolved("utility", "RULE_ROLE_CHAIN"))[0], "utility"),
    # A role nothing named, answered by `auto`: the page reader, a background job.
    ("the page reader on auto", lambda: model_mod.client_for_role("reader", resolved=_resolved("reader", "RULE_AUTO"))[0], "reader:auto"),
    ("the background role on auto", lambda: model_mod.client_for_role("background", resolved=_resolved("background", "RULE_AUTO"))[0],
     "background:auto"),
]


@pytest.mark.parametrize("build,pick", [(b, p) for _, b, p in PICKS], ids=[name for name, _, _ in PICKS])
def test_every_model_call_tells_hostd_which_role_made_it_and_whether_auto_picked_the_model(hostd, admitted, build, pick):
    hostd.on(completions("openai"), openai_completion("ok"))
    client = build()
    assert client.pick == pick
    client.chat(MESSAGES, model="gpt-4o")
    assert [r.headers.get(sdk.PICK_HEADER) for r in hostd.sent(completions("openai"))] == [pick]


def test_a_stream_that_goes_quiet_after_its_first_word_is_cut_by_the_idle_watchdog():
    """Once a word has arrived, no read waits past the idle watchdog (not the run's whole wall clock), and its timeout is a stall."""
    import httpx2

    deadline = sdk.Deadline(60.0, 1_800.0, idle_s=180.0)
    assert deadline._read_s() <= 60.0, "before the first word, the first-word deadline decides"

    class Response:
        request = type("R", (), {"extensions": {"timeout": {}}})()

    deadline.watch(Response(), word=True)
    assert Response.request.extensions["timeout"]["read"] == 180.0
    status, _, said, slow = sdk._described(httpx2.ReadTimeout("quiet"), deadline, {})
    assert (status, slow) == (None, True) and "went quiet for 180 s" in said


@pytest.mark.parametrize("slug,model,path,reply,watching", [
    ("anthropic", CLAUDE, MESSAGES_URL, anthropic_stream("on it", calls=[BASH]), False),
    ("openai", "gpt-4o", completions("openai"), openai_completion("on it", calls=[BASH]), False),
    ("openai", "gpt-4o", completions("openai"), openai_stream("on it", calls=[BASH]), True),
    ("ollama-local", "qwen3.8", completions("ollama-local"), openai_stream("on it", calls=[BASH]), True),
])
def test_a_tool_call_reply_is_the_same_tool_call_whichever_wire_it_came_by(
        slug, model, path, reply, watching, hostd, monkeypatch, watched):
    if not watching:
        monkeypatch.setattr(model_mod.metered_mod, "live_delta", lambda: None)
    hostd.on(path, reply)
    result = ask(slug, model, tools=TOOLS)
    assert result.text == "on it"
    assert result.tool_calls == (ToolCall(id="toolu_1", name="bash", arguments={"command": "ls"}),)
