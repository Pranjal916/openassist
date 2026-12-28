"""The rows that frame a card, held to the gateway's."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from core.security import approvals  # noqa: F401  (first: `approvals` is every caller's import home, a cycle otherwise)
from core.views.reads import subagents
from core.security import cardframe, rulewords
from core.security.approval_card import _rendered, needs_own_opener

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "card-frame.json").read_text(encoding="utf-8"))


def test_the_frame_is_the_words_and_the_box_the_gateway_pins():
    assert FIXTURE["continues"] == cardframe.CONTINUES and FIXTURE["shortened"] == cardframe.SHORTENED
    assert FIXTURE["goes_to_prefix"] == cardframe.GOES_TO_PREFIX
    assert (FIXTURE["box_rows"], FIXTURE["row_width"]) == (cardframe.BOX_ROWS, cardframe.ROW_WIDTH)
    for case in FIXTURE["rows"]:
        assert cardframe.rows(case["text"]) == case["rows"], case["text"][:40]


@pytest.mark.parametrize("case", FIXTURE["overrun"], ids=lambda c: c["name"])
def test_the_door_says_a_card_longer_than_its_box_continues_on_row_one(case):
    """The door draws a pause's card itself when the gateway spooled none (`card_view`'s derived branch): the same rule, on its rendering."""
    card = _rendered(case["input"])
    says = card.startswith(cardframe.CONTINUES + "\n")
    body = card[len(cardframe.CONTINUES) + 1:] if says else card
    assert says == (cardframe.rows(body) > cardframe.BOX_ROWS), (case["name"], cardframe.rows(body))
    only = next(iter(case["input"].values()))
    if len(case["input"]) == 1 and isinstance(only, str) and not needs_own_opener(only):
        # One plain value is shown bare, so the door's card is the gateway's: the fixture's answer holds for it. (A value in another script is
        # shown as the whole object, where its newlines are escaped and its rows are not the gateway's.)
        assert says == case["continues"], case["name"]


def test_a_key_that_would_draw_rows_of_its_own_is_one_row_in_the_door():
    for case in FIXTURE["keys"]:
        card = _rendered(case["input"])
        if len(case["input"]) > 1:
            first = card.split("\n")[0]
            assert first.startswith("{") and "\n" not in first.rstrip(), case["name"]    # json.dumps escapes the key
        assert not any(row.startswith("(") or row.startswith("working directory:") for row in card.split("\n")), case["name"]


@pytest.mark.parametrize("case", FIXTURE["headline"], ids=lambda c: c["name"])
def test_the_headline_of_a_card_is_the_calls_own_first_row(case):
    assert cardframe.card_headline(case["card"], case["tool"]) == case["headline"]


def _sentence(card: str, tool: str) -> str:
    return rulewords._tool_call_sentence("irreversible-needs-approval", {"kind": "tool_call", "tool": tool, "action": card})


def test_the_sentence_names_what_runs_for_a_command_in_another_script():
    """`cat café.txt` is drawn under the call's own `tool(keys)` line; the sentence reads the command, not the line."""
    sentence = _sentence("Bash(command)\ncat café.txt", "Bash")
    assert sentence is not None and "cat café.txt" in sentence and "Bash(command)" not in sentence, sentence
    padded = _sentence(f"{cardframe.CONTINUES}\n{cardframe.SHORTENED}\nBash(command)\n東京 天気", "Bash")
    assert padded is not None and "東京 天気" in padded and "CONTINUES" not in padded and "SHORTENED" not in padded, padded
    plain = _sentence("ls -la", "Bash")
    assert plain is not None and "ls -la" in plain
    # A call's own head is the call's, and stays: the headline is still `tool(keys)` and the sentence says what the tool does from its name.
    assert cardframe.card_headline("mcp__x__y(a, b)\na: 1\nb: 2", "mcp__x__y") == "mcp__x__y(a, b)"
    natural = _sentence("mcp__x__y(a, b)\na: 1\nb: 2", "mcp__x__y")
    assert natural == "Uses y — can't be undone.", natural
    assert _sentence("mcp__fs__write_file(content, path)\n/mnt/a.txt\ncontent: x", "mcp__fs__write_file") == "Writes /mnt/a.txt — can't be undone."


def _card_row(conn, action: str, tool: str = "Bash") -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT 'irreversible-needs-approval' AS rule, ? AS tool, 'work' AS ns, 'tool_call' AS kind, 'work' AS shown_ns, NULL AS path, "
        "NULL AS expected_sha256, NULL AS why, '' AS diff, ? AS shown_tool, ? AS action", (tool, tool, action)).fetchone()


def test_the_subagent_words_name_what_runs_too(monkeypatch):
    conn = sqlite3.connect(":memory:")
    # The sentence is composed by `rulewords` when it can; where it cannot (no consequence tail on file), the first row of the card is the words.
    monkeypatch.setattr(rulewords, "action_sentence", lambda *a, **k: ("a sentence", "fallback"))
    words = subagents._card_words(_card_row(conn, "Bash(command)\ncat café.txt"))
    assert words == "cat café.txt", words
    words = subagents._card_words(_card_row(conn, f"{cardframe.CONTINUES}\nBash(command)\n東京 天気\nmore"))
    assert words == "東京 天気", words


def test_the_terminal_listing_prints_the_frame_as_notes_and_the_call_under_the_dollar(tmp_path, monkeypatch, capsys):
    """`openassist approve` lists the whole action under `$`; the rows the gateway puts above a call's own are not a command."""
    import argparse

    from core.cli import runs as runs_cli
    from core.db import migrate as migrations
    from core.security import previews
    from core.types import now_ms

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = migrations.connect()
    migrations.migrate(conn)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t-cli', 'x', 'work', 'hard', 'ollama', ?, 'needs_approval')",
                 (now_ms(),))
    conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) VALUES "
                 "('t-cli', 'span-cli', 'work', 'Bash', 'irreversible-needs-approval', 'held', ?, 'ls')", (now_ms(),))
    conn.commit()
    action = f"{cardframe.CONTINUES}\nBash(command)\nls -la\nsecond row"
    previews.record_preview(conn, span_id="span-cli", trace_id="t-cli",
                            preview={"kind": "tool_call", "ns": "work", "tool": "Bash", "action": action, "arguments": None})
    conn.close()
    assert runs_cli._cmd_approve(argparse.Namespace(id=None, no_critic=True)) == 0
    out = capsys.readouterr().out
    assert f"        {cardframe.CONTINUES}\n" in out and f"        $ {cardframe.CONTINUES}" not in out, out
    assert "        $ Bash(command)\n          ls -la\n          second row" in out, out
