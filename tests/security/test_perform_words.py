"""The owner's words for a refused perform mint are true of what the sentinel said
(`core/security/turn.py::_PERFORM_WORDS`).
"""

from __future__ import annotations

import pytest

from core.security import gateway_client, turn

SAYS = {
    "the run is still going: this card can be tapped when it has finished": "The run is still going",
    "another step of this run is being run: this card can be tapped when that one has finished": "Another step of this run is being run",
    "this task was removed: nothing is minted for it": "This task was removed",
    "this task's terms can no longer be read (the terms file is not a JSON object): nothing is minted for it": "terms could not be read",
    "this park's one tap was spent": "already used",
    "no open park has that id: it was closed, it expired, or this gateway never filed it": "no longer waiting",
}


@pytest.mark.parametrize("sentinel,owner", SAYS.items())
def test_each_refusal_reads_as_what_happened(monkeypatch, sentinel, owner):
    monkeypatch.setattr(gateway_client, "_standing_bearer", lambda: "bearer")
    monkeypatch.setattr(turn, "post_status", lambda path, body, **kw: (409, {"error": sentinel}))
    with pytest.raises(turn.PerformRefused) as refused:
        turn.begin_perform("park-0")
    assert owner in refused.value.says


@pytest.mark.parametrize("sentinel,wrong", [
    ("another step of this run is being run: this card can be tapped when that one has finished", "still going"),
    ("this task's terms can no longer be read (x): nothing is minted for it", "removed"),
])
def test_a_refusal_does_not_claim_the_other(monkeypatch, sentinel, wrong):
    monkeypatch.setattr(gateway_client, "_standing_bearer", lambda: "bearer")
    monkeypatch.setattr(turn, "post_status", lambda path, body, **kw: (409, {"error": sentinel}))
    with pytest.raises(turn.PerformRefused) as refused:
        turn.begin_perform("park-0")
    assert wrong not in refused.value.says
