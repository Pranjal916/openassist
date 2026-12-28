"""`core.cli.runs._decide_over_http` reading the decide route's own response shapes."""

from __future__ import annotations

import argparse
import io
import json
import urllib.error
import urllib.request

import pytest

TOKEN = "cli-decide-status-token"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)


class _Response:
    """The two things urllib's context-manager usage needs from a response."""

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def read(self) -> bytes:
        return self._raw

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> bool:
        return False


def _stub(monkeypatch, body: dict, *, status: int = 200) -> None:
    """Answer the CLI's one HTTP call with exactly this body, whatever the route did to produce it."""

    def fake_urlopen(request, timeout=None):
        raw = json.dumps(body).encode()
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "refused", {},
                                         io.BytesIO(raw))
        return _Response(raw)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def _decide(monkeypatch, capsys, body: dict, *, status: int = 200,
           decision: str = "approved") -> tuple[int, str]:
    from core.cli import runs as runs_mod

    _stub(monkeypatch, body, status=status)
    args = argparse.Namespace(id=1, shown=None)
    code = runs_mod._decide_over_http(args, decision)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _r(tapped, said, unsaid=(), **body):
    return pytest.param(tapped, {"id": 1, "trace_id": "t-1", **body}, said, unsaid)


@pytest.mark.parametrize("decision,body,said,unsaid", [
    # a withdrawn body has no `decision` key at all, and its `trace_id` is real
    _r("approved", ["withdrawn"], ["approved"], resumed=False, status="withdrawn", reason="superseded",
       note="This card was withdrawn — a later call in the same run replaced it."),
    _r("denied", ["withdrawn"], ["closed"], resumed=False, status="withdrawn", reason="challenged",
       note="This card was withdrawn — the reviewer challenged the call."),
    _r("denied", ["Already resuming"], ["closed"], decision="denied", resumed=False, status="running",
       note="Already resuming — the first tap took it."),
    # the route's ordinary success: the tap is answered when its leg is taken up
    _r("approved", ["approved", "run t-1 resumed", "its answer lands in the conversation"],
       ["already resuming", "first tap"], decision="approved", resumed=True, amended=False, status="running"),
    # a deny on a held call is a skip: the call is refused and the run goes on
    _r("denied", ["denied", "run t-1 carries on without it"], ["already resuming", "closed"],
       decision="denied", resumed=True, skipped=True, status="running"),
    _r("denied", ["the action was not performed", "the room could not be reached"], ["carries on", "closed"],
       decision="denied", resumed=True, skipped=True, status="failed", output="the room could not be reached"),
    # a stand-in or a lost claim ends before it can be called taken: the answer carries the ending
    _r("approved", ["run t-1 resumed", "64°F now."], decision="approved", resumed=True, status="ok",
       output="64°F now."),
])
def test_the_cli_prints_what_the_decide_route_answered(monkeypatch, capsys, decision, body, said, unsaid):
    code, out = _decide(monkeypatch, capsys, body, decision=decision)
    assert code == 0
    assert all(w in out for w in said) and not any(w in out for w in unsaid), out


@pytest.mark.parametrize("body,said", [
    ({"error": "not_paused", "detail": "The run has not paused on this yet — tap again in a moment."},
     "tap again in a moment"),
    ({"error": "expired", "detail": "the clock closed this card before you did"},
     "the clock closed this card before you did"),
    ({"error": "gone"}, "already decided"),
])
def test_a_409_prints_the_routes_own_detail(monkeypatch, capsys, body, said):
    code, out = _decide(monkeypatch, capsys, body, status=409, decision="approved")
    assert said in out and code == 2
