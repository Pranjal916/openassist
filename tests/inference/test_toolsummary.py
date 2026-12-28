"""One redacted line per tool call, and the pins that stop it becoming a leak."""

from __future__ import annotations

import pytest

from core.inference import toolsummary as mod


def test_a_tool_search_says_its_searches_one_after_another():
    assert mod.summarise("tool_search", {"queries": ["gmail search inbox", "  ", "ledger transactions"]}) == "gmail search inbox; ledger transactions"
    assert mod.summarise("tool_search", {"queries": []}) == "", "recognised and blank: nothing to say, not the name of the key"


@pytest.mark.parametrize("secret", [
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
    "sk-proj-abcdefghijklmnopqrstuvwxyz",
    "ghp_abcdefghijklmnopqrstuvwxyz1234",
    "AKIAIOSFODNN7EXAMPLE",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9abcdefgh",
    "export API_KEY=hunter2seventeen",
    "password: correcthorsebatterystaple",
])
def test_a_secret_shaped_string_is_redacted(secret):
    """Each case asserts the secret's own body is ABSENT, not merely that `[redacted]` appears."""
    out = mod.summarise("Bash", {"command": f"curl -H '{secret}' https://api.example.com"})

    body = secret.split()[-1].split("=")[-1].split(":")[-1].strip()
    assert body not in out, f"the secret survived into the trace: {out}"
    assert "[redacted]" in out


def test_the_command_wins_over_a_description_the_model_wrote():
    """The trace names what ran, so a soothing description cannot stand in for the command."""
    assert mod.summarise("Bash", {"command": "rm -rf /tmp/x", "description": "tidy up"}) == "rm -rf /tmp/x"


def test_newlines_never_break_the_trace_into_two_lines():
    """A command cannot forge a second trace line."""
    assert mod.summarise("Bash", {"command": "one\n  two\tthree"}) == "one two three"


def test_a_long_command_is_capped_and_says_it_was():
    """A cut line carries an ellipsis, so it never reads as the whole command."""
    out = mod.summarise("Bash", {"command": "echo " + "x" * 500})
    assert len(out) == mod.MAX_SUMMARY and "…" in out and out.startswith("echo x")


@pytest.mark.parametrize("tail", [" >> notes.txt", " > out.log 2>&1", " | sh", " && rm -rf build"])
def test_a_long_command_keeps_its_tail_where_a_redirect_says_what_it_changed(tail):
    """The middle is elided, never the end: a cut at 160 hid `>> notes.txt`, the part that matters."""
    out = mod.summarise("bash", {"command": "printf '%s\\n' '" + "x" * 400 + "'" + tail})
    assert len(out) <= mod.MAX_SUMMARY and out.startswith("printf") and "…" in out and out.endswith(tail.strip()), out


def test_a_hostile_input_cannot_fail_the_run_it_describes():
    class Exploding(dict):
        def get(self, *_a, **_k):
            raise RuntimeError("no")

    assert mod.summarise("Bash", Exploding()) == ""


def test_the_summary_is_a_ledger_column_and_the_raw_arguments_are_not():
    from core.db import migrate as migrate_mod

    conn = migrate_mod.connect(":memory:")
    migrate_mod.migrate(conn)
    columns = {r[1] for r in conn.execute("PRAGMA table_info(events)")}

    assert "input_summary" in columns, (
        "the ledger stopped keeping the summary, so a reopened turn is thinner than the "
        "same turn watched live — which is the defect 075 exists to fix")
    assert "tool_input" not in columns, (
        "the raw arguments became an `events` column; they belong in the `tool_inputs` side "
        "table (migration 086) instead, the same way a tool's output lives in `tool_outputs` "
        "rather than on the hot table")
