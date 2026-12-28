"""A Telegram album is one message to the owner (`core/channels/domain/album.py`, held by `adapters/telegram.py`): its parts wait until the group has
been quiet 1.5 s, or 5 s since its first part, and go out as one inbound. The clock is a stepped fake: no test sleeps."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from types import SimpleNamespace

from core.channels.adapters.telegram_sdk import note_of
from core.channels.domain.album import CAP_S, QUIET_S
from core.channels.domain.inbound import Cursor, Inbound
from core.channels.domain.platform import Secret
from core.channels.domain.refs import ChatKind, ChatRef
from tests.channels.clock import SteppedClock
from tests.channels.telegram_harness import GROUP, OWNER, PLATFORM, TelegramHarness, User

PHOTO = (("photo.jpg", 90_000, "image/jpeg"),)
EVE = User("1002", "Eve")
ROOM = ChatRef(PLATFORM, ChatKind.CHANNEL, GROUP, GROUP)


class Bench:
    """The channel connected to a list: what an adapter hands its sink, with the time in the test's hands."""

    def __init__(self) -> None:
        self.clock = SteppedClock()
        self.h = TelegramHarness(self.clock)
        self.out: list[Inbound] = []

    def sink(self, event: object) -> None:
        if isinstance(event, Inbound):
            self.out.append(event)

    async def up(self) -> None:
        await self.h.channel.connect(Secret("telegram-test-token"), self.sink)

    def part(self, caption: str = "", group: str = "g1", who: User = OWNER, where: ChatRef | None = None) -> str:
        return self.h.world.post(who, where or self.h.dm, caption, files=PHOTO, media_group_id=group).id


def run(body: Callable[[Bench], Awaitable[None]]) -> None:
    async def go() -> None:
        bench = Bench()
        await bench.up()
        try:
            await body(bench)
        finally:
            await bench.h.channel.disconnect()

    asyncio.run(go())


def test_three_photos_of_one_album_are_one_message_that_arrives_after_the_album_is_quiet():
    async def body(b: Bench) -> None:
        first = b.part("the trip")
        await b.clock.pass_time(0.5)
        b.part()
        await b.clock.pass_time(0.5)
        b.part()
        await b.clock.pass_time(QUIET_S - 0.25)
        assert b.out == [], "held while the album may still grow"
        await b.clock.pass_time(0.25)
        (album,) = b.out
        assert (album.event_id, album.sender.user_id, album.chat, album.text) == (first, OWNER.id, b.h.dm, "the trip")
        assert [a.name for a in album.attachments] == ["photo.jpg"] * 3, "every part's file is named"

    run(body)


def test_every_parts_caption_is_kept_in_order():
    async def body(b: Bench) -> None:
        b.part("first caption")
        b.part()
        b.part("second caption")
        await b.clock.pass_time(QUIET_S)
        (album,) = b.out
        assert album.text == "first caption\nsecond caption" and len(album.attachments) == 3

    run(body)


def test_a_photo_sent_alone_is_not_held_and_a_part_whose_album_never_grew_waits_the_quiet_window_once():
    async def body(b: Bench) -> None:
        b.h.owner_says("just one", files=PHOTO)
        assert [e.text for e in b.out] == ["just one"], "no group id, no wait"
        b.part("the others never came", group="g-lone")
        await b.clock.pass_time(QUIET_S - 0.25)
        assert len(b.out) == 1
        await b.clock.pass_time(0.25)
        assert [e.text for e in b.out] == ["just one", "the others never came"]

    run(body)


def test_a_steady_trickle_of_parts_goes_out_at_the_five_second_cap():
    async def body(b: Bench) -> None:
        for _ in range(5):                                           # a part a second: the quiet window never closes
            b.part("x")
            await b.clock.pass_time(1.0)
            if b.clock.now() - 1000.0 < CAP_S:
                assert b.out == []
        (album,) = b.out
        assert len(album.attachments) == 5
        assert b.clock.now() - 1000.0 == CAP_S

    run(body)


def test_two_senders_in_one_chat_and_two_albums_of_one_sender_stay_separate():
    async def body(b: Bench) -> None:
        b.part("mine", group="g1", who=OWNER, where=ROOM)
        b.part("hers", group="g1", who=EVE, where=ROOM)              # the same group id, another sender
        b.part("mine again", group="g2", who=OWNER, where=ROOM)
        b.part(group="g2", who=OWNER, where=ROOM)
        await b.clock.pass_time(QUIET_S)
        got = sorted((e.sender.user_id, e.text, len(e.attachments)) for e in b.out)
        assert got == [(OWNER.id, "mine", 1), (OWNER.id, "mine again", 2), (EVE.id, "hers", 1)]

    run(body)


def test_a_part_that_comes_after_its_album_went_out_is_a_message_of_its_own():
    async def body(b: Bench) -> None:
        b.part("album")
        b.part()
        await b.clock.pass_time(QUIET_S)
        late = b.part("late")
        await b.clock.pass_time(QUIET_S)
        assert [(e.text, len(e.attachments)) for e in b.out] == [("album", 2), ("late", 1)] and b.out[1].event_id == late

    run(body)


def test_a_poll_replayed_after_a_reconnect_starts_no_second_turn():
    """The first part's id names the album; a replayed part is dropped, never a second message."""
    async def body(b: Bench) -> None:
        ids = [b.part("album"), b.part(), b.part()]
        await b.clock.pass_time(QUIET_S)
        assert len(b.out) == 1
        for each in ids:
            b.h.redeliver(each)
        await b.clock.pass_time(QUIET_S)
        assert len(b.out) == 1

    run(body)


def test_a_client_that_closes_with_an_album_held_gives_none_of_it():
    """Remove, or a new token, while parts wait: nothing the owner sent to the old client is answered after it."""
    async def body(b: Bench) -> None:
        b.part("held")
        await b.h.channel.disconnect()
        await b.clock.pass_time(CAP_S)
        assert b.out == []

    run(body)


def test_a_reconnect_with_an_album_held_gives_it_once_rather_than_losing_it():
    """Telegram may count the parts delivered once polled, so a reconnect that dropped them could lose the owner's photos for good. Where the
    transport replays them instead, the replay carries the same event id, which the intake takes once."""
    async def body(b: Bench) -> None:
        first = b.part("before the blip")
        await b.h.channel.connect(Secret("telegram-test-token"), b.sink, is_reconnect=True)
        assert [(e.event_id, e.text, len(e.attachments)) for e in b.out] == [(first, "before the blip", 1)]
        await b.clock.pass_time(CAP_S)
        assert {e.event_id for e in b.out} == {first}

    run(body)


def test_the_album_reaches_the_intake_as_one_message_of_the_owner():
    async def go() -> None:
        clock = SteppedClock()
        h = TelegramHarness(clock)
        await h.host.connect(h.binding, Secret("telegram-test-token"))
        try:
            h.world.post(OWNER, h.dm, "the trip", files=PHOTO, media_group_id="g1")
            h.world.post(OWNER, h.dm, "", files=PHOTO, media_group_id="g1")
            h.world.post(User("1002", "Eve"), h.dm, "hers", files=PHOTO, media_group_id="g1")
            await clock.pass_time(QUIET_S)
            kept = [n.event for n in h.intake.events(Cursor()).items if isinstance(n.event, Inbound)]
            assert [(e.sender.user_id, e.text, len(e.attachments)) for e in kept] == [(OWNER.id, "the trip", 2)]
            assert h.intake.drops["stranger"] == 1
        finally:
            await h.host.close()

    asyncio.run(go())


def test_the_sdk_half_carries_the_albums_group_id():
    def message(group: str | None) -> SimpleNamespace:
        return SimpleNamespace(message_id=7, text=None, caption="c", from_user=SimpleNamespace(id=1001, is_bot=False, first_name="Robin",
                                                                                           last_name=None, username=None),
                               chat=SimpleNamespace(id=1001, type="private"), sender_chat=None, reply_to_message=None, quote=None,
                               forward_origin=None, document=None, photo=[SimpleNamespace(file_size=10)], audio=None, video=None,
                               voice=None, date=datetime.fromtimestamp(1), media_group_id=group)

    assert note_of(message("13")).media_group_id == "13"
    assert note_of(message(None)).media_group_id == ""
