"""A tool that takes no arguments, held at Ask, can be approved."""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from core.security.approvals import CardUnverified, card_view, decide   # first: `approvals` is every caller's import home (a cycle otherwise)
from core.security.approval_card import _rendered, needs_own_opener
from core.agent.resume import ResumeMixin
from core.inference.toolsummary import NO_ARGUMENTS
from core.agent.loop import replay as replay_mod
from core.security import approval_queue, decision_mac, previews
from core.types import now_ms
from core.util import fingerprint
from tests.doubles import fresh_db

KEY = "a-test-approval-key-not-a-real-one"
TOOL, NS, CWD = "mcp__memory__read_graph", "work", "/data/scratch/run-1"
TRACE, SPAN = "t-bare", "toolu_bare"
FIXTURES = Path(__file__).resolve().parents[2] / "gateway" / "testdata"


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    c = fresh_db(tmp_path / "t.db")
    yield c
    c.close()


def _sha() -> str:
    return fingerprint.input_sha256(TOOL, {}, NS, CWD)


def _held(conn, *, spool: bool = True, digest: str = NO_ARGUMENTS, sha: str | None = None) -> int:
    """What the gateway leaves for a held call with no arguments: an approvals row (its audit line) and a spool file."""
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?)",
                 (TRACE, "read my graph", NS, "hard", "ollama", now_ms(), "needs_approval"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (TRACE, SPAN, NS, TOOL, "irreversible-needs-approval", "set to Ask", now_ms(), digest,
         _sha() if sha is None else sha, CWD))
    conn.commit()
    if spool:
        action = f"{NO_ARGUMENTS}\n\nworking directory: {CWD}"
        held = previews.held_dir()
        held.mkdir(parents=True, exist_ok=True)
        (held / f"{SPAN}.json").write_text(json.dumps({
            "span_id": SPAN, "trace_id": TRACE, "ns": NS, "tool": TOOL, "ts_ms": now_ms(), "action": action,
            "input_sha256": _sha(), "cwd": CWD, "input": {},
            "preview_mac": decision_mac.preview_tag(trace_id=TRACE, span_id=SPAN, tool=TOOL, action=action, content_sha256=_sha())}),
            encoding="utf-8")
        previews.fold_held_call(conn, SPAN, TRACE, {})
    return int(cur.lastrowid)


def test_the_card_of_a_call_with_no_arguments_says_so_and_is_verified(conn):
    approval_id = _held(conn)
    view = card_view(conn, approval_id)
    assert view["verified"] is True, "a card whose tag and fingerprint check out must offer approve"
    assert view["preview"]["action"].startswith(NO_ARGUMENTS)
    assert view["content"] == _sha() != "", "the tap binds to the fingerprint of this tool with nothing"
    assert view["echo"] == view["content"]


def test_a_tap_on_it_is_signed_and_resumes_with_a_fingerprint_the_guard_can_spend(conn):
    approval_id = _held(conn)
    assert decide(conn, approval_id, "approved", by="owner")
    row = replay_mod.approval_for(conn, TRACE, SPAN)
    assert decision_mac.matches(row), "the tag the door wrote verifies over the fingerprint of the call with none"
    approval = ResumeMixin._approval_for(types.SimpleNamespace(conn=conn), TRACE, SPAN, TOOL)
    assert approval is not None, "no sha rode the resume, so the guard asked again and the call could never run"
    assert approval.sha256 == _sha()
    assert approval.digest == NO_ARGUMENTS, "the gateway wants a digest present; a call with none reads as the words that say so"
    assert approval.mac and approval.decided_at


def test_a_pause_with_no_spool_is_still_drawn_as_the_call_it_is(conn):
    """The card falls back to the door's own rendering of the pause's arguments; for none it says the same words."""
    approval_id = _held(conn, spool=False)
    replay_mod.checkpoint(conn, TRACE, "pending_approval",
                          {"span_id": SPAN, "tool": TOOL, "arguments": {}, "input_sha256": _sha()})
    view = card_view(conn, approval_id)
    assert view["verified"] is True and view["preview"]["action"] == NO_ARGUMENTS


def test_the_decided_card_comes_back_verified_with_the_preview_it_bound(conn):
    approval_id = _held(conn)
    assert decide(conn, approval_id, "approved", by="owner")
    row = next(r for r in approval_queue.decided_approvals(conn)[0] if r["id"] == approval_id)
    assert row["preview_verified"] is True and row["preview"]["action"].startswith(NO_ARGUMENTS)
    assert row["content_sha256"] == _sha()


def test_a_card_whose_words_were_rewritten_is_still_deny_only(conn):
    """The tag covers the words: the room cannot turn "no arguments" into a different action under the same fingerprint."""
    approval_id = _held(conn)
    conn.execute("UPDATE approval_previews SET action = 'rm -rf /' WHERE span_id = ?", (SPAN,))
    conn.commit()
    assert card_view(conn, approval_id)["verified"] is False


def test_a_call_with_arguments_is_not_covered_by_the_fingerprint_of_none(conn):
    assert fingerprint.input_sha256(TOOL, {"depth": 1}, NS, CWD) != _sha()
    assert fingerprint.input_sha256("mcp__memory__search_nodes", {}, NS, CWD) != _sha()
    assert fingerprint.input_sha256(TOOL, {}, "home", CWD) != _sha()
    assert fingerprint.input_sha256(TOOL, None, NS, CWD) == _sha()


def test_the_words_and_the_hash_are_the_ones_the_gateway_pins():
    fixture = json.loads((FIXTURES / "decision-mac.json").read_text(encoding="utf-8"))
    assert fixture["no_arguments"] == NO_ARGUMENTS
    case = next(c for c in fixture["preview_cases"] if c["name"].startswith("a tool that takes no arguments"))
    assert case["action"].startswith(NO_ARGUMENTS) and case["content_sha256"] == _sha()


# ----------------------------------------------------------------------- the words are not an argument's to write


def _fixture() -> dict:
    return json.loads((FIXTURES / "no-arguments-card.json").read_text(encoding="utf-8"))


def test_only_an_empty_input_is_rendered_as_the_words():
    """`gateway/internal/digest/noargs_test.go` holds the gateway's card to the same cases."""
    fixture = _fixture()
    assert fixture["no_arguments"] == NO_ARGUMENTS
    for case in fixture["empty"]:
        assert _rendered(case["input"]) == NO_ARGUMENTS, case["name"]
    assert len(fixture["never"]) >= 40
    for case in fixture["never"]:
        text = _rendered(case["input"])
        # Either the whole object (its first printable character is `{`, so no spelling of the words opens it) or a bare value with a plain first row.
        assert text.strip() and (text.startswith("{") or not needs_own_opener(text)), (case["name"], text[:120])
        # An argument always reads as one: the whole object is shown wherever a single bare value would have misled.
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in case["input"].values()):
            assert all(k in text for k in case["input"]), (case["name"], text)


def test_an_ordinary_value_is_still_shown_and_a_non_english_one_is_shown_whole():
    fixture = _fixture()
    for case in fixture["plain"]:
        assert _rendered(case["input"]) == case["card"], case["name"]
    for case in fixture["readable"]:
        text = _rendered(case["input"])
        assert all(value in text for value in case["input"].values()), (case["name"], text)   # whole, and readable (not \u-escaped)
        assert text.startswith("{")                                                            # with the object around it


def test_what_needs_its_own_opener():
    """The same table as `TestWhatNeedsItsOwnOpener` in the gateway."""
    for text, want in {
        "ls -la": False, "cat /etc/hosts | wc -l": False, "\t  indented": False, "weather\n(no arguments)": False,
        "\n\nplain after blanks": False, "(cd /tmp && ls)": True, "  (indented paren": True, "": True, "   \n \t": True,
        "caf\u00e9": True, "\u0345x": True, "\u3164\nplain": True, "\u2800\nplain": True, "plain\u200b": True, "\rplain": True,
        "\x08plain": True, "\n(no arguments)": True, "( no arguments)": True, "\uff08no arguments\uff09": True,
    }.items():
        assert needs_own_opener(text) is want, text


def test_blank_only_arguments_are_shown_as_arguments_not_as_nothing():
    assert _rendered({"x": "   "}) == '{"x": "   "}'
    assert _rendered({"command": ""}) == '{"command": ""}'
    assert _rendered({"limit": None}) == '{"limit": null}'


# ----------------------------------------------------------------------- a card filed before the upgrade is deny-only, not a 409


def test_a_pause_filed_before_a_call_with_no_arguments_had_a_fingerprint_is_deny_only(conn):
    """The row says "" and the content now fingerprints to a hash."""
    approval_id = _held(conn, spool=False, digest="", sha="")
    replay_mod.checkpoint(conn, TRACE, "pending_approval", {"span_id": SPAN, "tool": TOOL, "arguments": {}})
    view = card_view(conn, approval_id)
    assert view["verified"] is False and view["content"] == _sha()
    with pytest.raises(CardUnverified):
        decide(conn, approval_id, "approved", by="owner")
    assert decide(conn, approval_id, "denied", by="owner")


def test_a_pause_filed_with_its_fingerprint_is_still_approvable_without_a_spool(conn):
    approval_id = _held(conn, spool=False)
    replay_mod.checkpoint(conn, TRACE, "pending_approval", {"span_id": SPAN, "tool": TOOL, "arguments": {}})
    assert card_view(conn, approval_id)["verified"] is True
    assert decide(conn, approval_id, "approved", by="owner")


# ----------------------------------------------------------------------- the resumed digest says "no arguments" only for that call


def test_the_digest_that_travels_says_no_arguments_only_for_the_call_that_has_none(conn):
    """Decided from the fingerprint of the call, never from the absence of text."""
    bare = _held(conn, spool=False, digest="")
    assert decide(conn, bare, "denied", by="owner")
    approval = ResumeMixin._approval_for(types.SimpleNamespace(conn=conn), TRACE, SPAN, TOOL)
    assert approval is not None and approval.digest == NO_ARGUMENTS

    other = "t-blank"
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?)",
                 (other, "x", NS, "hard", "ollama", now_ms(), "needs_approval"))
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (other, "span-blank", NS, TOOL, "irreversible-needs-approval", "held", now_ms(), "",
         fingerprint.input_sha256(TOOL, {"command": "", "target": "prod"}, NS, CWD), CWD))
    conn.commit()
    approval = ResumeMixin._approval_for(types.SimpleNamespace(conn=conn), other, "span-blank", TOOL)
    assert approval is not None and approval.digest == "", "a call WITH arguments must not be labelled as having none"


# ----------------------------------------------------------------------- the critic has nothing to say about a tool and nothing


class _Client:
    provider = "ollama"

    def __init__(self, text: str = "CONCUR: fine"):
        self.text, self.calls = text, []

    def chat(self, messages, *, model, **kwargs):
        from core.inference.model import ChatResult
        self.calls.append(messages)
        return ChatResult(text=self.text, model=model, provider="ollama", tokens_in=1, tokens_out=1)


def _verdict(conn, approval_id: int) -> str:
    return conn.execute("SELECT critic_verdict FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0]


def test_the_critic_still_has_no_opinion_on_a_call_with_no_arguments(conn):
    """The wall keyed on an empty digest; the gateway now files `(no arguments)`."""
    from core.security import critic

    approval_id = _held(conn, spool=False)
    client = _Client()
    critic.review_pending(conn, client=client)
    assert client.calls == [], "a call with no arguments must not reach the model"
    assert _verdict(conn, approval_id) == critic.UNAVAILABLE


def test_a_call_that_writes_the_words_as_an_argument_is_still_reviewed(conn):
    from core.security import critic

    approval_id = _held(conn, spool=False, digest=NO_ARGUMENTS,
                        sha=fingerprint.input_sha256(TOOL, {"query": NO_ARGUMENTS}, NS, CWD))
    client = _Client()
    critic.review_pending(conn, client=client)
    assert len(client.calls) == 1 and _verdict(conn, approval_id) == critic.CONCUR


def test_the_card_is_served_with_the_place_its_fingerprint_was_taken_at_so_a_row_the_gateway_wrote_can_be_told_from_a_call_s_own(conn):
    """`preview.cwd` is the cwd `content_sha256` is over: the card's reader hides the gateway's `working directory:` row only where it names this place."""
    approval_id = _held(conn)
    view = card_view(conn, approval_id)
    assert view["preview"]["cwd"] == CWD
    assert view["preview"]["action"].endswith(f"\n\nworking directory: {CWD}")


def test_a_pause_drawn_without_a_spool_is_served_with_no_place_so_nothing_on_it_can_be_hidden(conn):
    """A derived card is the door's rendering of arguments under an unkeyed digest."""
    approval_id = _held(conn, spool=False)
    replay_mod.checkpoint(conn, TRACE, "pending_approval", {"span_id": SPAN, "tool": TOOL, "arguments": {}, "input_sha256": _sha()})
    preview = card_view(conn, approval_id)["preview"]
    assert preview["derived"] is True and "cwd" not in preview


def test_a_place_rewritten_in_the_row_is_deny_only_so_the_room_cannot_choose_which_row_a_card_hides(conn):
    """The fingerprint covers the place: change the column and the card no longer verifies."""
    approval_id = _held(conn)
    conn.execute("UPDATE approvals SET cwd = '/data/scratch/forged' WHERE id = ?", (approval_id,))
    conn.commit()
    assert card_view(conn, approval_id)["verified"] is False
