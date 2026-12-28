"""A message with an image at the chat door: refused before anything is written unless the model takes images, kept beside the question
otherwise, and served back to its own chat only."""
from __future__ import annotations

import base64
from contextlib import closing

import pytest

from core.db import migrate as migrations
from tests.api.test_steer_door import _first_frame, door, launched  # noqa: F401 - fixtures

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
IMAGE = f"data:image/png;base64,{base64.b64encode(PNG).decode()}"


def _count(door, table: str) -> int:
    with closing(migrations.connect(door.db_path)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.fixture
def auto_is(monkeypatch):
    def pick(slug: str, model: str) -> None:
        monkeypatch.setattr("core.inference.chain.asked_first", lambda conn, now=None: (slug, model))
    return pick


@pytest.fixture
def chain_is(monkeypatch):
    """The chat chain is `members`, each admitted; what cools is the door's own `model_health`."""
    from core.inference import chain as chain_mod
    from core.inference import resolve as resolve_mod

    def set_to(*members: tuple[str, str]) -> None:
        monkeypatch.setattr(resolve_mod, "resolve", lambda role, **kw: resolve_mod.Resolved(tuple(members), role, "test", resolve_mod.RULE_ROLE_CHAIN))
        monkeypatch.setattr(chain_mod, "_endpoint_refusal", lambda member: None)
    return set_to


def _cool(door, slug: str, model: str) -> None:
    from core.inference import chain as chain_mod

    with closing(migrations.connect(door.db_path)) as conn:
        chain_mod.mark_failed(conn, chain_mod.Member(slug, model), reason="rate-limited", dead=False, retry_after_s=600, line="busy")


def test_auto_is_judged_on_the_member_the_turn_asks_first_not_a_cooling_head(launched, chain_is):
    chain_is(("ollama-local", "llama3.1:8b"), ("anthropic", "claude-sonnet-5-5"))
    _cool(launched, "ollama-local", "llama3.1:8b")
    session = launched.session()
    name, _ = _first_frame(launched.chat(session, content="what is this?", images=[IMAGE]))
    assert name == "accepted" and len(launched.launched) == 1
    described = launched.client.get("/api/v1/models/chain").json()
    assert described["asked_first"] == "anthropic/claude-sonnet-5-5", "the composer's note reads the same member"


def test_auto_with_a_head_that_takes_no_images_and_answers_is_refused(launched, chain_is):
    chain_is(("ollama-local", "llama3.1:8b"), ("anthropic", "claude-sonnet-5-5"))
    session = launched.session()
    answer = launched.chat(session, content="what is this?", images=[IMAGE])
    assert answer.status_code == 422 and "llama3.1:8b does not take images" in answer.json()["detail"]
    assert launched.client.get("/api/v1/models/chain").json()["asked_first"] == "ollama-local/llama3.1:8b"


def test_an_image_for_a_model_that_takes_none_is_refused_before_anything_is_written(launched, auto_is):
    auto_is("ollama-local", "llama3.1:8b")
    session = launched.session()
    answer = launched.chat(session, content="what is this?", images=[IMAGE])
    assert answer.status_code == 422 and "llama3.1:8b does not take images" in answer.json()["detail"]
    assert launched.launched == [] and _count(launched, "messages") == 0 and _count(launched, "message_images") == 0


def test_an_image_for_a_model_that_takes_one_is_kept_with_the_question_and_served_to_its_chat_only(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    session = launched.session()
    name, frame = _first_frame(launched.chat(session, content="what is this?", images=[IMAGE]))
    assert name == "accepted" and len(launched.launched) == 1
    (shown,) = [m for m in launched.client.get(f"/api/v1/sessions/{session}").json()["messages"] if m["id"] == frame["message_id"]]
    (image,) = shown["images"]
    served = launched.client.get(f"/api/v1/sessions/{session}/images/{image['id']}")
    assert served.status_code == 200 and served.content == PNG and served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"] == "private, no-store", "a chat's image stays out of the browser's disk cache after the chat is deleted"
    other = launched.session()
    assert launched.client.get(f"/api/v1/sessions/{other}/images/{image['id']}").status_code == 404


def test_a_regenerate_sends_the_questions_images_again(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    session = launched.session()
    first = _first_frame(launched.chat(session, content="what is this?", images=[IMAGE]))[1]
    again = _first_frame(launched.chat(session, content="what is this?", replaces=first["message_id"]))[1]
    with closing(migrations.connect(launched.db_path)) as conn:
        kept = conn.execute("SELECT message_id FROM message_images ORDER BY id").fetchall()
    assert [r["message_id"] for r in kept] == [first["message_id"], again["message_id"]]


def test_a_link_is_not_an_image_the_door_takes(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    session = launched.session()
    answer = launched.chat(session, content="what is this?", images=["https://example.test/cat.png"])
    assert answer.status_code == 400 and "nothing is fetched from a link" in answer.json()["detail"]


def test_an_image_sent_while_a_run_goes_is_a_turn_of_its_own_and_not_a_steer(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    session = launched.session()
    launched.running_run(session)
    name, _ = _first_frame(launched.chat(session, content="and this one?", images=[IMAGE]))
    assert name != "steered" and launched.steer_rows(session) == []


JPEG = b"\xff\xd8\xff\xe0" + bytes(range(40))
OTHER = f"data:image/jpeg;base64,{base64.b64encode(JPEG).decode()}"


def _kept(door) -> list[tuple[int, int, int]]:
    """`(message id, bytes held, repeats)` per image row."""
    with closing(migrations.connect(door.db_path)) as conn:
        return [tuple(r) for r in conn.execute("SELECT message_id, length(data), same_as IS NOT NULL FROM message_images ORDER BY id")]


def test_an_edit_that_sends_no_images_drops_them(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    session = launched.session()
    first = _first_frame(launched.chat(session, content="what is this?", images=[IMAGE]))[1]
    edited = _first_frame(launched.chat(session, content="what is a cat?", replaces=first["message_id"], images=[]))[1]
    assert [m for m, _, _ in _kept(launched)] == [first["message_id"]] and edited["message_id"] != first["message_id"]


def test_an_edit_keeps_an_image_by_its_id_and_adds_one_and_holds_no_second_copy_of_the_same_bytes(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    session = launched.session()
    first = _first_frame(launched.chat(session, content="what is this?", images=[IMAGE]))[1]
    (image,) = [m for m in launched.client.get(f"/api/v1/sessions/{session}").json()["messages"] if m["id"] == first["message_id"]][0]["images"]
    edited = _first_frame(launched.chat(session, content="and these?", replaces=first["message_id"], images=[image["id"], OTHER]))[1]
    assert _kept(launched) == [(first["message_id"], len(PNG), 0), (edited["message_id"], 0, 1), (edited["message_id"], len(JPEG), 0)]
    again = _first_frame(launched.chat(session, content="and these?", replaces=edited["message_id"]))[1]
    assert [held for m, held, _ in _kept(launched) if m == again["message_id"]] == [0, 0], "a regenerate repeats the rows, not the bytes"
    shown = [m for m in launched.client.get(f"/api/v1/sessions/{session}").json()["messages"] if m["id"] == again["message_id"]][0]["images"]
    assert [launched.client.get(f"/api/v1/sessions/{session}/images/{i['id']}").content for i in shown] == [PNG, JPEG]


def test_an_edit_cannot_name_another_chats_image(launched, auto_is):
    auto_is("anthropic", "claude-sonnet-5-5")
    other = launched.session()
    first = _first_frame(launched.chat(other, content="what is this?", images=[IMAGE]))[1]
    (image,) = [m for m in launched.client.get(f"/api/v1/sessions/{other}").json()["messages"] if m["id"] == first["message_id"]][0]["images"]
    session = launched.session()
    answer = launched.chat(session, content="and this?", images=[image["id"]])
    assert answer.status_code == 400 and "not an image of this chat" in answer.json()["detail"]
