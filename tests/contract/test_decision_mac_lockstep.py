"""The Python half of the decision-tag lockstep — see the fixture's own `why`."""

import json
from pathlib import Path

import pytest

from core.security import decision_mac

FIXTURE = Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "decision-mac.json"


def _fixture():
    parsed = json.loads(FIXTURE.read_text())
    cases = parsed["cases"]
    # A fixture that has quietly lost its amended or its run case passes both suites forever.
    assert len(cases) >= 3
    assert any(c.get("amended_input") for c in cases), "no amended case"
    assert any(c.get("scope") == decision_mac.SCOPE_RUN for c in cases), "no run-scoped case"
    assert any(c.get("scope") == decision_mac.SCOPE_MARK for c in cases), "no mark-scoped case"
    return parsed["key"], cases


KEY, CASES = _fixture()


def _row(case: dict) -> dict:
    """The approvals row this decision sits on, as `replay.approval_for` hands it over."""
    return {"id": case["approval_id"], "trace_id": case["trace_id"],
            "span_id": case["span_id"], "tool": case["tool"], "decision": "approved",
            "decided_at": case["decided_at"], "ns": case["ns"], "cwd": case["cwd"],
            "scope": case["scope"] or None, "decided_mac": case["want"],
            "arguments": json.dumps(case["shown_input"]),
            "amended_json": (json.dumps(case["amended_input"])
                             if case.get("amended_input") else None)}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_door_signs_what_the_guard_verifies(case, monkeypatch):
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    row = _row(case)
    # WHAT THE OWNER AUTHORISED: the edit when they made one, recomputed from the content.
    assert decision_mac.content_sha256(row) == case["content_sha256"]
    assert decision_mac.tag(
        approval_id=case["approval_id"], trace_id=case["trace_id"], span_id=case["span_id"],
        tool=case["tool"], decision="approved", decided_at=case["decided_at"],
        content_sha256=case["content_sha256"], scope=case["scope"] or None) == case["want"]
    assert decision_mac.matches(row)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_a_tag_of_the_pre_content_shape_verifies_nowhere(case, monkeypatch):
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    assert not decision_mac.matches(_row(case), expected=case["legacy_tag"])


def test_an_amendment_binds_the_edit_and_not_what_was_shown(monkeypatch):
    """`tests/security/test_edit_before_approve.py` holds the door's half; this is the string."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    case = next(c for c in CASES if c.get("amended_input"))
    shown_only = {**_row(case), "amended_json": None}
    assert not decision_mac.matches(shown_only), (
        "the tag verified over the arguments shown, not the ones the owner authorised")


def _private(case: dict) -> dict | None:
    """The card's private block as the door stores it, from the fixture case's keys."""
    if not any(k in case for k in ("private_match", "leaves", "sources", "host")):
        return None
    return {"match": case.get("private_match"), "leaves": case.get("leaves"), "sources": case.get("sources"), "host": case.get("host")}


@pytest.mark.parametrize("case", json.loads(FIXTURE.read_text())["preview_cases"],
                         ids=lambda c: c["name"])
def test_the_door_verifies_the_tag_the_guard_mints_over_a_card(case, monkeypatch):
    """`policy.PreviewMAC` in Go, `decision_mac.preview_tag` here: one string, one fixture, including the private-data block."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    assert decision_mac.preview_tag(trace_id=case["trace_id"], span_id=case["span_id"], tool=case["tool"],
                                    action=case["action"], content_sha256=case["content_sha256"],
                                    private=_private(case)) == case["want"]


def test_the_fixture_still_pins_a_shape_a_mark_and_a_card_with_none():
    """A fixture that has quietly lost its private-data cases passes both suites forever."""
    cases = json.loads(FIXTURE.read_text())["preview_cases"]
    assert sum(1 for c in cases if c.get("private_match")) >= 2
    assert any(c.get("private_match", {}).get("source") == "shape" for c in cases if c.get("private_match"))
    assert any(not any(k in c for k in ("private_match", "leaves", "sources", "host")) for c in cases)


@pytest.mark.parametrize("change", [
    {"match": {"class": "card"}}, {"match": {"source": "people/x.md"}}, {"match": {"would": "deny"}}, {"match": {"masked": "•••-••-0000"}},
    {"match": None}, {"leaves": ["Nothing private"]}, {"leaves": ["A social security number (•••-••-6789)", "More"]}, {"leaves": []},
    {"sources": ["mcp__grafana__query"]}, {"sources": []}, {"host": "evil.example"}, {"host": ""},
    {"sources": ["mcp__grafana__querymemory_read notes/people/sam-lee.md"]},
], ids=lambda c: next(iter(c)) + ":" + str(next(iter(c.values())))[:24])
def test_every_field_of_the_private_block_is_in_the_tag(change, monkeypatch):
    """`test_a_rewritten_match_is_unverified`'s string half: rewrite any one field of the block and the tag the guard minted no longer matches."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    base = {"match": {"class": "ssn", "source": "shape", "would": "need_approval", "masked": "•••-••-6789"},
            "leaves": ["A social security number (•••-••-6789)"],
            "sources": ["mcp__grafana__query", "memory_read notes/people/sam-lee.md"], "host": "html.duckduckgo.com"}

    def tag(private):
        return decision_mac.preview_tag(trace_id="t-1", span_id="toolu_1", tool="web_search", action="search x", content_sha256="ab12", private=private)

    changed = {**base, **{k: ({**base["match"], **v} if k == "match" and isinstance(v, dict) else v) for k, v in change.items()}}
    assert tag(changed) != tag(base)
    # A key the guard never wrote changes nothing: the door serves only what the tag covers.
    assert tag({**base, "forged": "x"}) == tag(base)


def test_the_trace_is_in_the_preview_tag(monkeypatch):
    """The same card held in two runs has two tags, and a trace holding a bar or a multibyte character cannot be read as part of the field beside it."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)

    def tag(trace, span="toolu_1"):
        return decision_mac.preview_tag(trace_id=trace, span_id=span, tool="Bash", action="ls", content_sha256="ab12")

    assert tag("run-a") != tag("run-b")
    assert tag("a|b", "c") != tag("a", "b|c")
    assert tag("") != tag("run-a")


@pytest.mark.parametrize("case", json.loads(FIXTURE.read_text())["verdict_cases"], ids=lambda c: c["name"])
def test_the_console_verifies_the_tag_the_guard_mints_over_a_verdict(case, monkeypatch):
    """`policy.VerdictMAC` in Go, `modeverdict.tag` here: what the sentinel would decide of a call a mode held."""
    from core.security import modeverdict

    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    fields = {k: case[k] for k in ("trace_id", "span_id", "tool", "content_sha256", "decision", "rule", "irreversible")} | {
        "unread": case.get("unread", False), "chat_class": case.get("chat_class", ""), "chat_prefixes": tuple(case.get("chat_prefixes", ()))}
    assert modeverdict.tag(**fields) == case["want"]
    if fields["unread"]:
        assert modeverdict.tag(**{**fields, "unread": False}) != case["want"], "the tag binds unread"
    assert modeverdict.tag(**{**fields, "irreversible": not case["irreversible"]}) != case["want"]
    if fields["chat_class"]:
        # THE BUTTON'S WORDS ARE UNDER THE TAG: another class, one prefix more or none, or no offer at all is another tag.
        for forged in ({"chat_class": "workspace-destroy"}, {"chat_prefixes": ("rm", *fields["chat_prefixes"])}, {"chat_prefixes": ()},
                       {"chat_class": "", "chat_prefixes": ()}):
            assert modeverdict.tag(**{**fields, **forged}) != case["want"], forged


VECTORS = Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "verdict-vectors.json"


@pytest.mark.parametrize("case", json.loads(VECTORS.read_text())["cases"], ids=lambda c: c["name"])
def test_a_verdict_the_guard_signed_verifies_over_the_fingerprint_the_console_computes(case, monkeypatch):
    """The whole path across the two languages (`TestAVerdictSignedHereVerifiesOverTheConsolesFingerprint` in Go)."""
    from core.security import modeverdict
    from core.util import fingerprint

    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    sha = fingerprint.input_sha256(case["tool"], case["tool_input"], case["ns"], case["cwd"])
    assert sha == case["fingerprint"]
    row = {"trace_id": case["trace_id"], "span_id": case["span_id"], "tool": case["tool"], "input_sha256": sha,
           "sentinel_verdict": modeverdict.encode({**{k: case[k] for k in ("decision", "rule", "irreversible")}, "unread": case.get("unread", False),
                                                   "mac": case["want"]})}
    assert modeverdict.ordinary(row) is case["ordinary"]
    if case["ordinary"]:
        assert not modeverdict.ordinary({**row, "input_sha256": "0" * 64}), "the tag binds the fingerprint"
