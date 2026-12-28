"""The Telegram transport on `python-telegram-bot` (pinned in `uv.lock`, LGPL-3.0, unmodified): the one module that imports it, lazily.
Its `Application` runs the long poll, its retries and backoff, over httpx through `proxy` (the channels service's smokescreen, which admits
`api.telegram.org` alone); this file turns its updates into `Note`s and `Tap`s (an album's parts share a `media_group_id`, which `adapters/telegram.py` groups) and runs
the five sends.

- **The token** is checked by `getMe` at start: Telegram's refusal is `BadToken`, said plainly and never echoed.
- **What is sent** is plain text (no parse mode, so nothing in an answer is markup) with link previews off. A card's buttons carry
  `oa:<nonce>`; a press is acknowledged at once and handed on.
- **Polling ended for good** (the token revoked, or another client polling the same bot) is a `closed` status, and the poll stops.
- **Errors** become `Refused` with a kind; the SDK's own text never leaves this file.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from core.channels.adapters.telegram import Button, Listener, Me, Note, Refused, Tap
from core.channels.domain.inbound import AttachmentMeta, StatusKind
from core.channels.domain.outbound import ErrorKind, OutFile
from core.channels.domain.platform import BadToken

__all__ = ["POLL_S", "PtbTransport", "note_of", "refused_of", "tap_of"]

log = logging.getLogger(__name__)

#: How long one `getUpdates` waits for an update: under smokescreen's idle timeout.
POLL_S = 25
UPDATES = ("message", "callback_query")


def _sdk() -> Any:
    import telegram  # noqa: PLC0415 - lazily, so only a live Telegram client loads the SDK

    return telegram


def _name(user: Any) -> str:
    if user is None:
        return ""
    return " ".join(p for p in (user.first_name, user.last_name) if p) or (user.username or "")


def _files(message: Any) -> tuple[AttachmentMeta, ...]:
    found = []
    if message.document is not None:
        doc = message.document
        found.append(AttachmentMeta(doc.file_name or "document", doc.file_size or 0, doc.mime_type or ""))
    if message.photo:
        found.append(AttachmentMeta("photo.jpg", message.photo[-1].file_size or 0, "image/jpeg"))
    for kind in ("audio", "video", "voice"):
        if (media := getattr(message, kind, None)) is not None:
            found.append(AttachmentMeta(getattr(media, "file_name", None) or kind, media.file_size or 0, media.mime_type or ""))
    return tuple(found)


def note_of(message: Any) -> Note:
    user, chat = message.from_user, message.chat
    return Note(str(message.message_id), str(chat.id), str(user.id) if user is not None else "", message.text or message.caption or "",
                private=chat.type == "private", author_name=_name(user), author_bot=bool(user is not None and user.is_bot),
                on_behalf=message.sender_chat is not None, replied=message.reply_to_message is not None or message.quote is not None,
                forwarded=message.forward_origin is not None, attachments=_files(message),
                created_ms=int(message.date.timestamp() * 1000) if message.date else 0, media_group_id=str(message.media_group_id or ""))


def tap_of(query: Any) -> Tap | None:
    message = query.message
    if message is None or not query.data:
        return None
    user = query.from_user
    return Tap(str(query.data), str(user.id), str(message.chat.id), str(message.message_id), private=message.chat.type == "private",
               user_name=_name(user), user_bot=bool(user.is_bot))


def refused_of(exc: BaseException) -> Refused:
    error = _sdk().error
    if isinstance(exc, error.RetryAfter):
        wait = exc.retry_after
        return Refused(ErrorKind.RATE_LIMITED, wait.total_seconds() if hasattr(wait, "total_seconds") else float(wait))
    if isinstance(exc, error.Forbidden):
        return Refused(ErrorKind.FORBIDDEN)
    if isinstance(exc, error.BadRequest):                   # before NetworkError, its base
        said = str(exc).lower()
        return Refused(ErrorKind.NOT_FOUND if "not found" in said else ErrorKind.TOO_LONG if "too long" in said else ErrorKind.FORBIDDEN)
    return Refused(ErrorKind.TRANSIENT)


class PtbTransport:
    """`api` is a Bot API server other than Telegram's (`<url>/bot`, as a self-hosted one is reached); tests run one."""

    def __init__(self, *, proxy: str | None = None, api: str | None = None) -> None:
        self._proxy, self._api = proxy, api
        self._app: Any = None
        self._listener: Listener | None = None

    async def start(self, token: str, listener: Listener, *, resume: bool = False) -> Me:
        """`resume` needs nothing here: an update not yet confirmed is polled again."""
        telegram = _sdk()
        from telegram.ext import ApplicationBuilder, CallbackQueryHandler, MessageHandler, filters  # noqa: PLC0415

        build = ApplicationBuilder().token(token)
        if self._proxy:
            build = build.proxy(self._proxy).get_updates_proxy(self._proxy)
        if self._api:
            build = build.base_url(self._api)
        app = build.get_updates_read_timeout(POLL_S + 10).build()
        app.add_handler(MessageHandler(filters.UpdateType.MESSAGE, self._on_message))
        app.add_handler(CallbackQueryHandler(self._on_tap))
        self._app, self._listener = app, listener
        try:
            await app.initialize()
        except telegram.error.InvalidToken:
            raise BadToken from None
        except telegram.error.TelegramError as exc:
            raise refused_of(exc) from None
        await app.start()
        assert app.updater is not None                      # the builder makes one unless told not to
        await app.updater.start_polling(timeout=POLL_S, allowed_updates=list(UPDATES), drop_pending_updates=False,
                                        error_callback=self._polling_failed)
        bot = app.bot
        return Me(str(bot.id), bot.username or "", bot.first_name or bot.username or "")

    async def close(self) -> None:
        app, self._app = self._app, None
        if app is None:
            return
        with contextlib.suppress(Exception):
            if app.updater is not None and app.updater.running:
                await app.updater.stop()
            if app.running:
                await app.stop()
            await app.shutdown()

    async def _on_message(self, update: Any, _context: Any) -> None:
        if update.message is not None and self._listener is not None:
            self._listener.message(note_of(update.message))

    async def _on_tap(self, update: Any, _context: Any) -> None:
        query = update.callback_query
        with contextlib.suppress(Exception):
            await query.answer()
        if (tap := tap_of(query)) is not None and self._listener is not None:
            self._listener.tap(tap)

    def _polling_failed(self, exc: Any) -> None:
        error = _sdk().error
        why = ("Telegram refused the token" if isinstance(exc, error.InvalidToken | error.Forbidden)
               else "another client is polling this bot" if isinstance(exc, error.Conflict) else "")
        if not why:
            return                                          # the SDK retries a network error itself
        if self._listener is not None:
            self._listener.status(StatusKind.CLOSED, why)
        if self._app is not None and self._app.updater is not None:
            asyncio.get_running_loop().create_task(self._app.updater.stop())

    def _bot(self) -> Any:
        if self._app is None:
            raise Refused(ErrorKind.TRANSIENT)
        return self._app.bot

    async def _call(self, work: Any) -> Any:
        try:
            return await work
        except _sdk().error.TelegramError as exc:
            if "not modified" in str(exc).lower():
                return None
            raise refused_of(exc) from None

    async def send(self, chat_id: str, text: str, *, file: OutFile | None = None, reply_to: str | None = None,
                   buttons: tuple[Button, ...] = ()) -> str:
        telegram = _sdk()
        markup = telegram.InlineKeyboardMarkup([[telegram.InlineKeyboardButton(b.label, callback_data=b.data) for b in buttons]]) \
            if buttons else None
        reply = telegram.ReplyParameters(int(reply_to), allow_sending_without_reply=True) if reply_to else None
        bot = self._bot()
        if file is not None:
            sent = await self._call(bot.send_document(int(chat_id), telegram.InputFile(file.data, filename=file.name),
                                                      caption=text or None, reply_markup=markup, reply_parameters=reply))
        else:
            sent = await self._call(bot.send_message(int(chat_id), text, reply_markup=markup, reply_parameters=reply,
                                                     link_preview_options=telegram.LinkPreviewOptions(is_disabled=True)))
        return str(sent.message_id)

    async def edit(self, chat_id: str, message_id: str, text: str) -> None:
        await self._call(self._bot().edit_message_text(text, chat_id=int(chat_id), message_id=int(message_id),
                                                       link_preview_options=_sdk().LinkPreviewOptions(is_disabled=True)))

    async def retire(self, chat_id: str, message_id: str, outcome: str) -> None:
        bot = self._bot()
        await self._call(bot.edit_message_reply_markup(chat_id=int(chat_id), message_id=int(message_id), reply_markup=None))
        await self._call(bot.send_message(int(chat_id), outcome,
                                          reply_parameters=_sdk().ReplyParameters(int(message_id), allow_sending_without_reply=True)))

    async def typing(self, chat_id: str) -> None:
        await self._call(self._bot().send_chat_action(int(chat_id), "typing"))
