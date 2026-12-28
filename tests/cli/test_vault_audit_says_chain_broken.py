"""`openassist vault audit` prints `CHAIN BROKEN at line N` for a line appended to the trail outside the audit writer."""

from __future__ import annotations

import argparse
import json

import pytest

from core.cli import vault as vault_cli
from core.security import vault as vault_mod
from core.security import vault_audit

APPENDED = {"ts": "2020-01-01T00:00:00Z", "action": "get", "mount": "providers", "path": "tampered",
            "outcome": "ok", "by": "", "prev": "0" * 64}


@pytest.fixture
def trail(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_AUDIT_DIR", str(tmp_path / "secrets"))
    (tmp_path / "audit").mkdir()
    monkeypatch.setattr(vault_mod, "mounted_here", lambda: True)
    for i in range(2):
        vault_audit.audit("get", "providers", f"name{i}", by="test", who="svc:test", because="test")
    return tmp_path / "secrets" / "vault.jsonl"


def _audit(capsys) -> tuple[int, str]:
    code = vault_cli._cmd_vault(argparse.Namespace(action="audit", limit=50))
    return code, capsys.readouterr().out


def test_an_untouched_trail_prints_no_break(trail, capsys):
    code, said = _audit(capsys)
    assert code == 0 and "CREDENTIAL TRAIL" in said and "CHAIN BROKEN" not in said


def test_a_line_appended_outside_the_writer_is_reported_with_its_line_number(trail, capsys):
    with trail.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(APPENDED) + "\n")
    code, said = _audit(capsys)
    assert code == 0 and "CHAIN BROKEN at line 3" in said
