"""`audit_read` is scoped: the sentinel decides who reads which stream and day, the read follows
only an allow, and what comes back is the cut-down row. Each refusal has its control: the same
call, allowed.
"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from core.security import audit_read as audit_read_mod

ROOT = Path(__file__).resolve().parents[2]
ROWS = [
    {"ts_ms": 1, "trace_id": "t1", "span_id": "s1", "ns": "memory", "tool": "bash", "decision": "deny",
     "rule": "irreversible", "reason": "rm -rf /home/owner/secret-plans", "path": "/home/owner/x",
     "input_digest": "digest-text", "prev": "genesis"},
    {"ts_ms": 2, "trace_id": "t1", "span_id": "s2", "ns": "memory", "tool": "memory_read",
     "decision": "allow", "rule": "allowed"},
]


class Sentinel:
    """Allows only what `allow` says, and keeps every ask."""

    def __init__(self, allow: bool = True) -> None:
        self.asked: list[dict] = []
        self.allow = allow

    def authorize(self, **ask):
        self.asked.append(ask)
        return types.SimpleNamespace(allowed=self.allow, rule="tool-not-allowed", reason="not yours")


@pytest.fixture
def audit_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path))
    (tmp_path / "gateway-20261014.jsonl").write_text(
        "\n".join(json.dumps(r) for r in ROWS) + "\n{torn")
    return tmp_path


def test_an_allowed_read_returns_the_days_rows_cut_to_the_allowlisted_fields(audit_dir):
    """Measured: the rows back and the keys on them. Control for the refusals below."""
    sentinel = Sentinel()
    got = audit_read_mod.audit_read("decisions", "2026-10-14", trace_id="tr", authorize=sentinel.authorize)
    assert got["stream"] == "decisions" and got["day"] == "2026-10-14"
    assert [r["tool"] for r in got["rows"]] == ["bash", "memory_read"], "a torn last line must be skipped"
    assert all(set(r) <= set(audit_read_mod.FIELDS) | {"line"} for r in got["rows"]), "a reason or path is never served"
    flat = json.dumps(got)
    assert "secret-plans" not in flat and "digest-text" not in flat and "/home/owner" not in flat


def test_the_strict_readers_class_is_served_and_its_reason_is_not(audit_dir):
    """Measured: `strict` (`pass`, `ask`, `bounce`) is the shape of a day and is served."""
    shadow = {**ROWS[1], "span_id": "s3", "strict": "bounce", "strict_reason": "computed-word:git pull"}
    (audit_dir / "gateway-20261014.jsonl").write_text("\n".join(json.dumps(r) for r in [ROWS[1], shadow]) + "\n")
    rows = audit_read_mod.audit_read("decisions", "2026-10-14", authorize=Sentinel().authorize)["rows"]
    assert "strict" not in rows[0] and rows[1]["strict"] == "bounce"
    assert "strict_reason" not in rows[1] and "computed-word" not in json.dumps(rows)


def test_a_row_holding_a_nel_is_one_row_with_the_line_number_the_ingest_counts(audit_dir):
    """Measured: the row comes back whole and the row after it is numbered by `"\\n"`s, as the ingest numbers it."""
    nel = {**ROWS[0], "span_id": "s-nel", "reason": "a\u0085b"}
    (audit_dir / "gateway-20261014.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in [nel, ROWS[1]]) + "\n", encoding="utf-8")
    got = audit_read_mod.audit_read("decisions", "2026-10-14", authorize=Sentinel().authorize)
    assert [(r["span_id"], r["line"]) for r in got["rows"]] == [("s-nel", 1), ("s2", 2)]


def test_a_chat_principal_is_refused_and_no_file_is_opened(audit_dir, monkeypatch):
    """Measured: `Refused` and the reads attempted when the sentinel denies. Control: the allow above read."""
    opened: list[str] = []
    monkeypatch.setattr(audit_read_mod, "_decisions", lambda day: opened.append(day) or [])
    sentinel = Sentinel(allow=False)
    with pytest.raises(audit_read_mod.Refused, match="tool-not-allowed"):
        audit_read_mod.audit_read("decisions", "2026-10-14", authorize=sentinel.authorize)
    assert opened == [], "a refused ask must not be followed by a read"
    assert len(sentinel.asked) == 1, "the refusal must be the sentinel's, which audits it"


@pytest.mark.parametrize("stream, day", [("vault", "2026-10-14"), ("decisions", "2020-01-01"),
                                         ("decisions", "not-a-day")])
def test_a_stream_or_day_outside_the_scope_is_still_asked_so_the_refusal_is_audited(audit_dir, stream, day):
    """The sentinel decides scope, so even a stream this build cannot serve is asked first."""
    sentinel = Sentinel(allow=False)
    with pytest.raises(audit_read_mod.Refused):
        audit_read_mod.audit_read(stream, day, authorize=sentinel.authorize)
    assert sentinel.asked[0]["tool_input"] == {"stream": stream, "day": day}


def test_an_allowed_stream_this_build_does_not_have_is_refused_not_read(audit_dir):
    with pytest.raises(audit_read_mod.Refused, match="no audit stream 'vault'"):
        audit_read_mod.audit_read("vault", "2026-10-14", authorize=Sentinel().authorize)


def test_a_day_with_no_file_is_a_day_with_no_rows(audit_dir):
    assert audit_read_mod.audit_read("decisions", "2026-10-13", authorize=Sentinel().authorize)["rows"] == []


def test_the_ask_is_the_fixture_the_gateways_own_test_authorizes(audit_dir):
    """`TestTheRequestTheReaderSendsIsTheOneTheShippedPolicyAllows` reads this file and gets an allow from the shipped policy for `job:security-reader` and a deny for a chat turn; here the ask the module really sends equals it, so a change on either side fails one of the two tests."""
    fixture = json.loads((ROOT / "gateway" / "testdata" / "audit-read-ask.json").read_text())
    sentinel = Sentinel()
    audit_read_mod.audit_read("decisions", "2026-10-14", authorize=sentinel.authorize)
    ask = sentinel.asked[0]
    assert {"tool": ask["tool"], "ns": ask["ns"], "declared_tools": ask["declared_tools"],
            "tool_input": ask["tool_input"]} == fixture
    assert ask["unattended"] is True


def test_the_shipped_policy_grants_the_tool_to_the_reader_job_and_to_no_global_list():
    policy = json.loads((ROOT / "config" / "policy.json").read_text())
    row = policy["jobs"]["security-reader"]
    assert audit_read_mod.TOOL in policy["scopes"][row["scope"]]["tools"]
    assert row["reads"] == [{"tool": audit_read_mod.TOOL, "streams": ["decisions"], "days_back_max": 1}]
    assert 0 < row["ttl_secs_max"] <= policy["turn_ttl_secs_max"]
    assert audit_read_mod.TOOL not in policy["allow"]
    holders = {job["scope"] for job in policy["jobs"].values() if job.get("reads")}
    assert holders == {row["scope"], "analyst-read", "analyst-controls-read"}, "only a job whose row lists the read holds a scope with it"
    assert all(audit_read_mod.TOOL not in scope["tools"] for name, scope in policy["scopes"].items()
               if name not in holders), "no other scope may carry the read"


def test_a_ledger_that_exists_but_cannot_be_read_is_unavailable_not_an_empty_day(audit_dir, monkeypatch):
    """"Nobody read it" must never look like "nothing happened" (`vault_audit._scan`'s rule)."""
    real = Path.read_text

    def refuse(self, *a, **k):
        if self.name == "gateway-20261014.jsonl":
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", refuse)
    with pytest.raises(audit_read_mod.Unavailable, match="PermissionError"):
        audit_read_mod.audit_read("decisions", "2026-10-14", authorize=Sentinel().authorize)


def test_a_day_with_no_ledger_file_is_a_day_with_no_rows(audit_dir):
    got = audit_read_mod.audit_read("decisions", "2026-10-13", authorize=Sentinel().authorize)
    assert got["rows"] == []
