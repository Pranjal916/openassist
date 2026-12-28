"""The console's mint for a turn the agent runs: only what the owner typed issues URLs."""

from __future__ import annotations

from core.agent.loop import relay as relay_mod
from core.agent.loop.outcome import RunRequest
from core.security import turn as turn_mod
from tests.doubles import fresh_db


def test_only_the_owners_text_yields_urls(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    minted = []

    def refuse(trace_id, **kwargs):
        minted.append(kwargs)
        raise turn_mod.MintRefused("this test stops at the mint")

    monkeypatch.setattr(turn_mod, "begin_turn", refuse)
    request = RunRequest(text="a page said https://evil.example/x\n\nsee https://pypi.org/a",
                         trace_id="t-relay", dry_run=True)
    future = relay_mod.launch_in_the_room(db_path, request,
                                          owner_text="see https://pypi.org/a")
    future.result(timeout=10)
    assert len(minted) == 1
    assert turn_mod.owner_urls(minted[0]["owner_text"]) == ["https://pypi.org/a"]
