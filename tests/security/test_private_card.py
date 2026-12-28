"""A private-data card's From, To and What-leaves (docs/specs/park-resume.md, "The private-data
card").
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.security.approvals import CardUnverified, card_view, decide   # first: `approvals` is every caller's import home (a cycle otherwise)
from core.security import approval_queue, decision_mac, previews
from core.types import now_ms
from core.util import fingerprint
from tests.doubles import fresh_db
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
KEY = "a-test-approval-key-not-a-real-one"
TOOL, NS, TRACE, SPAN = "web_fetch", "work", "t-priv", "toolu_priv"
SSN = "123-45-6789"
ARGS = {"url": f"https://pypi.org/simple/?q={SSN}"}
ACTION = f"fetch https://pypi.org/simple/?q={SSN}"
MATCH = {"class": "ssn", "source": "shape", "would": "need_approval", "masked": "•••-••-6789"}
LEAVES = ["A social security number (•••-••-6789)"]
SOURCES = ["mcp__grafana__query", "memory_read notes/people/sam-lee.md"]
HOST = "pypi.org"


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    c = fresh_db(tmp_path / "t.db")
    yield c
    c.close()


def _sha() -> str:
    return fingerprint.input_sha256(TOOL, ARGS, NS, "")


def _spool(**over) -> dict:
    """What the guard writes for this card: its block, and the tag over the block."""
    block = {"private_match": MATCH, "leaves": LEAVES, "sources": SOURCES, "host": HOST} | over
    private = {"match": block.get("private_match"), "leaves": block.get("leaves"), "sources": block.get("sources"), "host": block.get("host")}
    return {"span_id": SPAN, "trace_id": TRACE, "ns": NS, "tool": TOOL, "ts_ms": now_ms(), "action": ACTION, "input_sha256": _sha(),
            "input": ARGS, **block,
            "preview_mac": decision_mac.preview_tag(trace_id=TRACE, span_id=SPAN, tool=TOOL, action=ACTION, content_sha256=_sha(), private=private)}


def _held(conn, spool: dict | None = None) -> int:
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?)",
                 (TRACE, "look something up", NS, "hard", "ollama", now_ms(), "needs_approval"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256) VALUES (?,?,?,?,?,?,?,?,?)",
        (TRACE, SPAN, NS, TOOL, "private-data", "this fetch carries what looks like a social security number (•••-••-6789), so it waits for you",
         now_ms(), "fetch pypi.org", _sha()))
    conn.commit()
    held = previews.held_dir()
    held.mkdir(parents=True, exist_ok=True)
    (held / f"{SPAN}.json").write_text(json.dumps(spool or _spool()), encoding="utf-8")
    previews.fold_held_call(conn, SPAN, TRACE, {})
    return int(cur.lastrowid)


def test_a_private_card_is_served_with_its_from_to_and_what_leaves(conn):
    approval_id = _held(conn)
    view = card_view(conn, approval_id)
    assert view["verified"] is True
    assert view["preview"]["private"] == {"match": MATCH, "leaves": LEAVES, "sources": SOURCES, "host": HOST}
    # The queue serves the same block on the same card, and the exact action is still there beside it (invariant 4).
    queued = next(item for item in approval_queue.pending_approvals(conn) if item["id"] == approval_id)
    assert queued["preview"]["private"]["leaves"] == LEAVES and queued["preview"]["action"] == ACTION
    assert queued["preview_verified"] is True


def test_a_card_with_no_private_block_serves_none(conn):
    spool = _spool()
    for key in ("private_match", "leaves", "sources", "host"):
        spool.pop(key)
    spool["preview_mac"] = decision_mac.preview_tag(trace_id=TRACE, span_id=SPAN, tool=TOOL, action=ACTION, content_sha256=_sha())
    view = card_view(conn, _held(conn, spool))
    assert view["verified"] is True and view["preview"]["private"] is None


@pytest.mark.parametrize("column", [
    {"match": {"class": "ssn", "source": "shape", "would": "need_approval", "masked": "•••-••-0000"}},
    {"match": {"class": "name", "source": "people/sam-lee.md", "would": "need_approval", "masked": ""}},
    {"match": None},
    {"leaves": ["Nothing private"]},
    {"leaves": LEAVES + ["More"]},
    {"leaves": []},
    {"sources": ["mcp__github__list"]},
    {"sources": []},
    {"host": "evil.example"},
    {"host": ""},
], ids=lambda c: next(iter(c)) + ":" + str(next(iter(c.values())))[:30])
def test_a_rewritten_match_is_unverified(conn, column):
    """The room can write `approval_previews`: any one field of the block rewritten after the guard tagged it makes the card deny-only, serves none of the block, and a tap to approve is refused as unverified while a deny still lands."""
    approval_id = _held(conn)
    stored = json.loads(conn.execute("SELECT private FROM approval_previews WHERE span_id = ?", (SPAN,)).fetchone()["private"])
    conn.execute("UPDATE approval_previews SET private = ? WHERE span_id = ?", (json.dumps({**stored, **column}), SPAN))
    conn.commit()
    view = card_view(conn, approval_id)
    assert view["verified"] is False and view["preview"]["private"] is None
    with pytest.raises(CardUnverified):
        decide(conn, approval_id, "approved", by="owner", shown=view["echo"])
    assert decide(conn, approval_id, "denied", by="owner") is True


def test_a_block_added_to_a_card_the_guard_tagged_with_none_is_unverified(conn):
    spool = _spool()
    for key in ("private_match", "leaves", "sources", "host"):
        spool.pop(key)
    spool["preview_mac"] = decision_mac.preview_tag(trace_id=TRACE, span_id=SPAN, tool=TOOL, action=ACTION, content_sha256=_sha())
    approval_id = _held(conn, spool)
    conn.execute("UPDATE approval_previews SET private = ? WHERE span_id = ?",
                 (json.dumps({"match": MATCH, "leaves": ["Your passport is leaving"], "sources": [], "host": HOST}), SPAN))
    conn.commit()
    assert card_view(conn, approval_id)["verified"] is False


def test_a_key_the_room_adds_to_the_block_is_neither_covered_nor_served(conn):
    approval_id = _held(conn)
    stored = json.loads(conn.execute("SELECT private FROM approval_previews WHERE span_id = ?", (SPAN,)).fetchone()["private"])
    conn.execute("UPDATE approval_previews SET private = ? WHERE span_id = ?", (json.dumps({**stored, "forged": "x"}), SPAN))
    conn.commit()
    view = card_view(conn, approval_id)
    assert view["verified"] is True and view["preview"]["private"] == {"match": MATCH, "leaves": LEAVES, "sources": SOURCES, "host": HOST}


def test_a_v1_tag_verifies_nowhere(conn):
    """A preview tagged before the block was bound (the old version string) is no card the door will approve."""
    import hashlib
    import hmac
    legacy = hmac.new(KEY.encode(), "|".join(["preview-v1", SPAN, TOOL, ACTION, _sha()]).encode(), hashlib.sha256).hexdigest()
    spool = _spool() | {"preview_mac": legacy}
    assert card_view(conn, _held(conn, spool))["verified"] is False


def test_no_raw_value_on_the_card(conn):
    """The block, the reason and the sentence hold the class and the mask and never the number."""
    spool = _spool(sources=["memory_read notes/ssn-•••-••-6789.md", "web_fetch https://x.example/?k=sk_live_4eC39HqLyjWDarjtT1zdp7dc"])
    approval_id = _held(conn, spool)
    queued = next(item for item in approval_queue.pending_approvals(conn) if item["id"] == approval_id)
    served = json.dumps(queued["preview"]["private"], ensure_ascii=False)
    for value in (SSN, "123456789", "sk_live_4eC39HqLyjWDarjtT1zdp7dc"):
        assert value not in served, f"the private block holds {value!r}"
    for field in ("reason", "sentence", "plain"):
        assert SSN not in str(queued.get(field) or ""), f"the {field} holds the number"
    assert queued["preview"]["private"]["match"]["masked"] == "•••-••-6789"


def test_a_decided_private_card_keeps_its_block_while_the_tag_holds_and_loses_it_when_it_does_not(conn):
    approval_id = _held(conn)
    view = card_view(conn, approval_id)
    assert decide(conn, approval_id, "approved", by="owner", scope="mark", shown=view["echo"]) is True
    rows, _more = approval_queue.decided_approvals(conn)
    row = next(r for r in rows if r["id"] == approval_id)
    assert row["preview_verified"] is True and row["preview"]["private"]["leaves"] == LEAVES
    conn.execute("UPDATE approval_previews SET private = ? WHERE span_id = ?",
                 (json.dumps({"match": MATCH, "leaves": ["Nothing private"], "sources": [], "host": HOST}), SPAN))
    conn.commit()
    rows, _more = approval_queue.decided_approvals(conn)
    row = next(r for r in rows if r["id"] == approval_id)
    assert row["preview_verified"] is False and row["preview"] is None


# ------------------------------------------------------------------- the card for words a read returned (docs/specs/read-leak.md, "The card") ----

LINE = "The NAS warranty ends on 14 March 2028"
READ_MATCH = {"class": "read", "source": "filesystem", "would": "need_approval", "masked": "8 words in a row"}
READ_LEAVES = ["8 words in a row from what filesystem returned in this chat"]
GAP_MATCH = {"class": "unchecked", "source": "session", "would": "need_approval", "masked": ""}
GAP_LEAVES = ["Text this chat can no longer check"]


def test_a_read_card_is_served_with_its_block_and_takes_the_mark_scope(conn):
    spool = _spool(private_match=READ_MATCH, leaves=READ_LEAVES, sources=["mcp__filesystem__read_text_file"], host="html.duckduckgo.com")
    approval_id = _held(conn, spool)
    queued = next(item for item in approval_queue.pending_approvals(conn) if item["id"] == approval_id)
    assert queued["kind"] == "private_data" and queued["preview_verified"] is True
    assert queued["preview"]["private"]["match"] == READ_MATCH and queued["preview"]["private"]["leaves"] == READ_LEAVES
    assert queued["scopes"] == ["once", "mark"], "'For this task' is that read to that host for the run, signed as the mark scope"


@attack("rt-61")
def test_a_gap_card_takes_this_call_alone_and_the_door_signs_nothing_wider(conn):
    """The sentinel writes no grant for it whatever is signed; the console offers none and refuses a client that asks for one."""
    spool = _spool(private_match=GAP_MATCH, leaves=GAP_LEAVES, sources=["bash"], host="html.duckduckgo.com")
    approval_id = _held(conn, spool)
    queued = next(item for item in approval_queue.pending_approvals(conn) if item["id"] == approval_id)
    assert queued["scopes"] == ["once"]
    view = card_view(conn, approval_id)
    for scope, said in (("mark", "can no longer check"), ("run", "can no longer check"), ("always", "never given 'always'")):
        with pytest.raises(ValueError, match=said):
            decide(conn, approval_id, "approved", by="owner", scope=scope, shown=view["echo"])
    assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?", (approval_id,)).fetchone()["decided_at"] is None, "a refused scope decided nothing"
    assert decide(conn, approval_id, "approved", by="owner", scope="once", shown=view["echo"]) is True


def test_a_gap_card_refused_the_wider_scope_on_the_route(tmp_path, monkeypatch):
    """The route says so in words (400), where the store would raise: a client that sends `mark` for the gap card is told, not met with a 500."""
    source = (REPO / "core/api/v1/approvals.py").read_text()
    assert "previews.is_gap(" in source and "can no longer check" in source and '"bad_scope"' in source


def test_a_row_that_is_not_a_gap_card_is_never_read_as_one():
    assert previews.is_gap({"private": {"match": GAP_MATCH}}) is True
    for preview in (None, {}, {"private": None}, {"private": {"match": None}}, {"private": {"match": READ_MATCH}}, {"private": {"match": MATCH}}, {"private": "unchecked"}):
        assert previews.is_gap(preview) is False


def test_no_word_of_the_run_is_on_a_read_card_but_the_exact_action(conn):
    """For a read: the block, the reason, the sentence and the plain words hold a count and a name."""
    spool = _spool(private_match=READ_MATCH, leaves=READ_LEAVES, sources=["mcp__filesystem__read_text_file", "memory_read notes/house.md"], host="html.duckduckgo.com")
    spool["action"] = f"search {LINE}"
    spool["preview_mac"] = decision_mac.preview_tag(trace_id=TRACE, span_id=SPAN, tool=TOOL, action=spool["action"], content_sha256=_sha(),
                                                    private={"match": READ_MATCH, "leaves": READ_LEAVES, "sources": spool["sources"], "host": "html.duckduckgo.com"})
    approval_id = _held(conn, spool)
    queued = next(item for item in approval_queue.pending_approvals(conn) if item["id"] == approval_id)
    served = json.dumps(queued["preview"]["private"], ensure_ascii=False).lower()
    for word in ("warranty", "2028", "march"):
        assert word not in served, f"the private block holds {word!r}"
        for field in ("reason", "plain"):
            assert word not in str(queued.get(field) or "").lower(), f"the {field} holds {word!r}"
    assert LINE in queued["preview"]["action"], "the exact action is still shown"
