"""`openassist account password` takes the new password on stdin only, posts it once to the door, and says every browser is signed out."""

from __future__ import annotations

import argparse
import io

import pytest

from core.cli import account
from core.cli.parser import build_parser


@pytest.fixture
def asked(monkeypatch):
    calls: list[tuple] = []
    answer = {"reply": (200, {})}

    def fake(method, path, body):
        calls.append((method, path, body))
        return answer["reply"]

    monkeypatch.setattr(account, "_ask", fake)
    monkeypatch.setattr("sys.stdin", io.StringIO("new-pass"))
    return calls, answer


def test_the_password_on_stdin_is_posted_once_and_the_sign_out_is_said(asked, capsys):
    calls, _ = asked
    assert account._cmd_account(argparse.Namespace(action="password")) == 0
    assert calls == [("POST", "/api/v1/password", {"new": "new-pass"})]
    assert "signed out" in capsys.readouterr().out


def test_a_refusal_from_the_door_is_exit_2_and_names_its_reason(asked, capsys):
    calls, answer = asked
    answer["reply"] = (403, {"detail": "the door says no"})
    assert account._cmd_account(argparse.Namespace(action="password")) == 2
    assert "the door says no" in capsys.readouterr().err
    assert len(calls) == 1


def test_the_account_verb_has_no_password_option_so_the_secret_never_reaches_argv():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["account", "password", "--password", "x"])
    assert parser.parse_args(["account", "password"]).action == "password"
