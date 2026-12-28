"""A page fetched in a chat is kept 15 minutes, so a second question about it is one reader call and no fetch."""

from __future__ import annotations

import pytest

from core.agent import toolbox as tools_mod
from core.inference import model as model_mod
from core.inference.model import ChatResult
from core.security import gateway_client
from core.security.gateway_client import Decision, Run
from core.agent.web import cache as cache_mod
from tests.doubles import fresh_db

URL = "https://maple.example/hours"
PAGE = "<html><body><article><p>Maple Library opens its doors at nine every weekday morning.</p></article></body></html>"


class _Reader:
    provider = "anthropic"

    def __init__(self):
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return ChatResult(text="It opens at nine.", model="m", provider="anthropic", tokens_in=10, tokens_out=5)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "t.db")
    with conn:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, route) VALUES "
                     "('t-1', 'q', 'work', 'cheap', 'chain', 1, 'running', '{\"local_only\": false, \"chain\": [\"anthropic/m\"]}')")
    # The chat each run answers (`runs.conversation_id`, whose row needs a conversation): t-1 and t-2 are two chats, t-3 none.
    monkeypatch.setattr(tools_mod, "conversation_of", lambda conn, trace_id: {"t-1": "chat-1", "t-2": "chat-2"}.get(trace_id, ""))
    reader = _Reader()
    monkeypatch.setattr(model_mod, "client_for_role", lambda role, **_: (reader, "m"))
    fetched, decided = [], []
    monkeypatch.setattr(gateway_client, "execute", lambda **kw: fetched.append(kw) or Run(
        decision=Decision("allow", "allowed", "ok"), ran=True, status=200, content_type="text/html", body=PAGE, final_url=URL))
    monkeypatch.setattr(gateway_client, "authorize", lambda **kw: decided.append(kw) or Decision("allow", "allowed", "ok"))
    cache_mod.PAGES.clear()
    yield conn, reader, fetched, decided
    cache_mod.PAGES.clear()
    conn.close()


def _ask(conn, prompt: str, span: str, trace: str = "t-1"):
    return tools_mod.run_through_the_gateway("web_fetch", {"url": URL, "prompt": prompt}, ns="work", cwd="/tmp", wall_s=None,
                                             trace_id=trace, span_id=span, conn=conn)


def test_a_kept_page_the_sentinel_now_holds_is_not_read(world, monkeypatch):
    conn, reader, fetched, decided = world
    _ask(conn, "When does it open?", "s1")
    monkeypatch.setattr(gateway_client, "authorize", lambda **kw: Decision("need_approval", "tainted-turn-asks", "a card"))

    ran, rendered = _ask(conn, "Again?", "s2")

    assert rendered is None and ran.decision.needs_approval and len(reader.calls) == 1


def test_another_chat_or_an_old_page_is_fetched_again(world, monkeypatch):
    conn, reader, fetched, decided = world
    _ask(conn, "When does it open?", "s1")
    with conn:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, route) VALUES "
                     "('t-2', 'q', 'work', 'cheap', 'chain', 1, 'running', '{\"local_only\": false, \"chain\": [\"anthropic/m\"]}')")
    _ask(conn, "When does it open?", "s2", trace="t-2")
    assert len(fetched) == 2, "a page is kept for the chat that fetched it"

    clock = [cache_mod.time.monotonic() + cache_mod.KEEP_S + 1]
    monkeypatch.setattr(cache_mod.time, "monotonic", lambda: clock[0])
    _ask(conn, "When does it open?", "s3")
    assert len(fetched) == 3, "a page older than 15 minutes is fetched again"


def test_start_clean_empties_the_chats_kept_pages(world):
    """Start clean is filed by the console; the cache lives in the agent, so a chat's pages are kept under its latest Start clean."""
    from core.security import standing_grants

    conn, reader, fetched, decided = world
    _ask(conn, "When does it open?", "s1")
    standing_grants.record_start_clean(conn, session_id="chat-1", by="owner")
    _ask(conn, "When does it open?", "s2")

    assert len(fetched) == 2, "a page read before Start clean is fetched again after it"


def test_a_run_in_no_chat_keeps_nothing(world):
    conn, reader, fetched, decided = world
    with conn:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, route) VALUES "
                     "('t-3', 'q', 'work', 'cheap', 'chain', 1, 'running', '{\"local_only\": false, \"chain\": [\"anthropic/m\"]}')")
    _ask(conn, "When does it open?", "s1", trace="t-3")
    _ask(conn, "When does it open?", "s2", trace="t-3")
    assert len(fetched) == 2 and decided == []


def test_the_cache_holds_at_most_twenty_pages_and_drops_the_oldest():
    cache = cache_mod.Pages()
    for i in range(cache_mod.MOST_PAGES + 5):
        cache.put("chat", f"https://a.example/{i}", Run(decision=Decision("allow", "allowed", "ok"), ran=True, body="x"))
    assert len(cache) == cache_mod.MOST_PAGES
    assert cache.get("chat", "https://a.example/0") is None and cache.get("chat", f"https://a.example/{cache_mod.MOST_PAGES + 4}")


def test_two_questions_on_one_page_make_one_fetch_and_two_reads(world):
    """A kept page is fetched once, and each call on it is still decided by the sentinel."""
    conn, reader, fetched, decided = world

    _, first = _ask(conn, "When does it open?", "s1")
    ran, second = _ask(conn, "Is it open on weekdays?", "s2")

    assert len(fetched) == 1 and len(reader.calls) == 2
    assert "opens at nine" in first and "opens at nine" in second and ran.ran
    assert [d["span_id"] for d in decided] == ["s2"] and decided[0]["tool"] == "web_fetch" and decided[0]["tool_input"] == {"url": URL}, \
        "the kept page's call is still decided by the sentinel"
    assert "Is it open on weekdays?" in reader.calls[1][-1]["content"] and "nine every weekday" in reader.calls[1][-1]["content"]
