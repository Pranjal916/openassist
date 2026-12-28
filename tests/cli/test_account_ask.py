"""`_ask` turns every transport failure into the 'not answering' sentence, never a traceback."""

from __future__ import annotations

import http.client
import urllib.request

import pytest

from core.cli import account


@pytest.mark.parametrize("failure", [http.client.RemoteDisconnected("closed"), TimeoutError("timed out")])
def test_ask_reports_a_dropped_or_slow_door(monkeypatch, failure):
    monkeypatch.setattr(account.apiv1, "api_token", lambda: "t")

    def boom(*a, **k):
        raise failure

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    status, payload = account._ask("POST", "/api/v1/password", {})
    assert status == 0
    assert "not answering" in payload["detail"]


def test_doctor_prints_each_row_with_its_fix_and_fails_on_a_fail_row(monkeypatch, capsys):
    from core.cli import ops as cli_ops
    from core.cli.parser import build_parser

    rows = [{"id": "service:vault", "name": "Vault", "state": "fail", "sentence": "is not answering", "fix": "docker compose up -d --wait vault"},
            {"id": "embedder", "name": "Memory search", "state": "unknown", "sentence": "not known"}]
    asked = []
    monkeypatch.setattr(cli_ops, "_host_checks", lambda answered: [])
    monkeypatch.setattr(account, "_ask", lambda method, path, body=None: asked.append((method, path)) or (200, {"rows": rows}))
    args = build_parser().parse_args(["doctor"])
    assert args.func(args) == 1 and asked == [("GET", "/api/v1/health/checks")]
    said = capsys.readouterr().out
    assert "FAIL  Vault" in said and "fix: docker compose up -d --wait vault" in said and "UNKNOWN Memory search" in said
    monkeypatch.setattr(account, "_ask", lambda *a, **k: (0, {"detail": "the door is not answering"}))
    assert cli_ops._cmd_doctor(build_parser().parse_args(["doctor", "--json"])) == 1
    assert "the door is not answering" in capsys.readouterr().out


def test_doctor_adds_only_the_host_checks_it_can_make_from_where_it_runs(monkeypatch, capsys):
    from core.cli import ops as cli_ops
    from core.cli.parser import build_parser

    ran = []
    answers = {"version": (0, "29.1.3\n"), "ps": (0, '{"Service": "agent", "State": "exited", "ExitCode": 137}\n'
                                                       '{"Service": "volume-init-room", "State": "exited", "ExitCode": 0}\n')}
    monkeypatch.setattr(cli_ops, "_run", lambda argv: ran.append(argv) or answers[argv[4] if argv[1] == "compose" else argv[1]])
    monkeypatch.setattr(cli_ops.runtime, "in_container", lambda: False)
    monkeypatch.setenv("OPENASSIST_PORT", "8123")
    monkeypatch.delenv("OPENASSIST_BIND_ADDR", raising=False)
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    monkeypatch.setenv("OPENASSIST_PROJECT", "oa")
    monkeypatch.setattr(account, "_ask", lambda *a, **k: (200, {"rows": [{"id": "disk", "name": "Disk", "state": "ok", "sentence": "9.0 GiB free"}]}))
    doctor = build_parser().parse_args(["doctor"])
    assert doctor.func(doctor) == 1
    said = capsys.readouterr().out
    assert "OK    Disk" in said and "OK    Port             127.0.0.1:8123 answers as OpenAssist" in said
    assert "OK    Docker           engine 29.1.3 answers" in said
    assert "FAIL  Compose project  oa: agent is exited (137)" in said and "fix: docker compose -p oa up -d --wait" in said

    answers["ps"] = (0, '[{"Service": "agent", "State": "running", "ExitCode": 0}, {"Service": "volume-init-room", "State": "exited", "ExitCode": 0}]')
    assert doctor.func(doctor) == 0 and "OK    Compose project  oa: 1 running, 1 one-shot done" in capsys.readouterr().out
    answers["ps"] = (0, '{"Service": "agent", "State": "running", "ExitCode": 0}\n{"Service": "worker", "State": "restarting", "ExitCode": 1}\n')
    assert doctor.func(doctor) == 1 and "FAIL  Compose project  oa: worker is restarting" in capsys.readouterr().out, "one container down is not ok"
    answers["ps"] = (0, "")
    assert doctor.func(doctor) == 1 and "FAIL  Compose project  no project oa on this machine" in capsys.readouterr().out
    monkeypatch.delenv("OPENASSIST_PROJECT")
    answers["version"] = (1, "Cannot connect to the Docker daemon")
    assert doctor.func(doctor) == 1
    said = capsys.readouterr().out
    assert "FAIL  Docker           the engine does not answer" in said and "Compose project" not in said, "no project named: nothing to check"

    monkeypatch.setattr(cli_ops, "_listening", lambda host, port: True)
    for status in (401, 503):
        monkeypatch.setattr(account, "_ask", lambda *a, status=status, **k: (status, {"detail": "the door said no"}))
        assert doctor.func(doctor) == 1
        said = capsys.readouterr().out
        assert f"WARN  Port             OpenAssist answered on 127.0.0.1:8123 with an error ({status})" in said and "something holds" not in said

    ran.clear()
    monkeypatch.setattr(cli_ops.runtime, "in_container", lambda: True)
    monkeypatch.setattr(cli_ops, "_listening", lambda host, port: False)
    monkeypatch.setattr(account, "_ask", lambda *a, **k: (0, {"detail": "the door is not answering"}))
    assert doctor.func(doctor) == 1 and not ran, "a container has no Docker to ask"
    said = capsys.readouterr().out
    assert "FAIL  Port             nothing listens on 127.0.0.1:8123" in said
    assert "UNKNOWN Host" in said and "fix: ./install.sh doctor" in said
    assert cli_ops._cmd_doctor(build_parser().parse_args(["doctor", "--json"])) == 1 and "Port" not in capsys.readouterr().out
