"""`core/clients/cell.py`'s two-arm taxonomy: every transport failure arrives as `CellUnavailable` or `CellRefused`."""

from __future__ import annotations

import http.client

import pytest

from core.clients import cell as cell_client


def _garbled_status(*_a, **_k):
    raise http.client.BadStatusLine("bad")


def _cut_body(*_a, **_k):
    raise http.client.IncompleteRead(b"par", 10)


def _post_turn():
    cell_client.post_turn({"request": "hi"}, capability="cap")


def _post_job():
    cell_client.post_job("job", trace_id="t", capability="cap")


def _post_resume():
    cell_client.post_resume("t", capability="cap")


@pytest.mark.parametrize("post", [_post_turn, _post_job, _post_resume],
                         ids=["post_turn", "post_job", "post_resume"])
def test_a_garbled_status_line_is_unavailable_never_a_raw_escape(monkeypatch, post):
    """No valid HTTP response was read, so the agent is treated as never having taken the turn — `CellUnavailable`."""
    monkeypatch.setattr(cell_client.urllib.request, "urlopen", _garbled_status)
    with pytest.raises(cell_client.CellUnavailable):
        post()


@pytest.mark.parametrize("post", [_post_turn, _post_job, _post_resume],
                         ids=["post_turn", "post_job", "post_resume"])
def test_a_body_cut_off_after_its_status_is_a_refusal_never_unavailable(monkeypatch, post):
    """A status line arrived, so the agent may have taken the turn — `CellRefused`, the "answered" arm."""
    monkeypatch.setattr(cell_client.urllib.request, "urlopen", _cut_body)
    with pytest.raises(cell_client.CellRefused):
        post()


@pytest.mark.parametrize("frames, held", [
    ([("accepted", {}), ("routed", {}), ("live", {})], True),
    ([("accepted", {}), ("live", {})], True),
    ([("accepted", {}), ("done", {"status": "running", "from_store": True})], False),
    ([("accepted", {}), ("done", {"status": "ok", "output": "x"})], True),
    ([("accepted", {})], False),
])
def test_the_room_holds_a_run_when_it_has_a_ring_for_it_and_not_when_it_answers_from_the_stored_row(monkeypatch, frames, held):
    """A trace the room has never heard of (or lost with its process) answers one `done` read off the row (`from_store`): that is no process to follow."""
    import asyncio

    async def stream(trace_id, *, timeout=3600.0):
        for frame in frames:
            yield frame

    monkeypatch.setattr(cell_client, "stream_turn", stream)
    assert asyncio.run(cell_client.holds("t")) is held


@pytest.mark.parametrize("error", [cell_client.CellUnavailable("down"), cell_client.CellRefused("no", status=401)])
def test_a_room_that_cannot_be_asked_holds_nothing(monkeypatch, error):
    import asyncio

    async def stream(trace_id, *, timeout=3600.0):
        raise error
        yield  # pragma: no cover

    monkeypatch.setattr(cell_client, "stream_turn", stream)
    assert asyncio.run(cell_client.holds("t")) is False
