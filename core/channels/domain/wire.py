"""The channel shapes as JSON, for the hop between the console and the host (`service.py`, `adapters/client.py`).

One function per direction per shape, and the decoders are strict: a field of the wrong type, an unknown kind or a missing key is a
`WireError`, never a default, so a host and a console that disagree fail loudly. The three shapes that cross the hop on their own (a read of
the events, an operation and its result) carry `v` (`VERSION`), and another version is refused whole. Inside a read of the events each item is
decoded alone: one that does not decode is a dead letter (`Events.dead`), read past so the reader's cursor moves, never retried for ever. Nothing here carries a token: `Binding` goes as ids, and
the token enrolled with it never leaves the host. A file's bytes ride as base64.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import Any

from core.channels.domain.binding import Binding
from core.channels.domain.enrolled import Enrolled
from core.channels.domain.inbound import (
    Answer,
    AttachmentMeta,
    Event,
    Events,
    Inbound,
    Numbered,
    Outside,
    Sender,
    Status,
    StatusKind,
)
from core.channels.domain.ops import EditOp, Op, PromptOp, RetireOp, SendOp, ThreadOp, TypingOp
from core.channels.domain.outbound import Body, Choice, ChoiceStyle, ErrorKind, OutFile, Prompt, Sent
from core.channels.domain.platform import Identity, Limits
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef

__all__ = ["VERSION", "WireError", "binding_in", "binding_out", "enrolled_in", "enrolled_out", "events_in", "events_out", "identity_in", "identity_out",
           "op_in", "op_out", "sent_in", "sent_out"]

Json = dict[str, Any]

#: The hop's version. Both ends ship from one tree; a change to a shape that crosses it moves this, and the other side refuses the old one.
VERSION = 2


class WireError(ValueError):
    """A shape that is not what the other side sends."""


def _get(d: Any, key: str, kind: type | tuple[type, ...]) -> Any:
    if not isinstance(d, Mapping) or key not in d:
        raise WireError(f"{key!r} is missing")
    value = d[key]
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, kind) or (isinstance(value, bool) and kind in (int, float)):
        raise WireError(f"{key!r} is not a {kind}")
    return value


def _opt(d: Any, key: str, kind: type) -> Any:
    if isinstance(d, Mapping) and d.get(key, 0) is None:
        return None
    return _get(d, key, kind)


def _enum(enum: Any, d: Any, key: str) -> Any:
    try:
        return enum(_get(d, key, str))
    except ValueError:
        raise WireError(f"{key!r} is not one of {[e.value for e in enum]}") from None


def _versioned(d: Any) -> Any:
    got = _get(d, "v", int)
    if got != VERSION:
        raise WireError(f"wire version {got} is not {VERSION}: the host and the console are from different builds")
    return d


def _strs(d: Any, key: str) -> tuple[str, ...]:
    items = _get(d, key, list)
    if not all(isinstance(i, str) for i in items):
        raise WireError(f"{key!r} is not a list of strings")
    return tuple(items)


# ----------------------------------------------------------------------------- refs --
def _chat_out(c: ChatRef) -> Json:
    return {"platform": c.platform, "kind": c.kind.value, "chat_id": c.chat_id, "scope_id": c.scope_id, "thread_id": c.thread_id}


def _chat_in(d: Any) -> ChatRef:
    return ChatRef(_get(d, "platform", str), _enum(ChatKind, d, "kind"), _get(d, "chat_id", str), _get(d, "scope_id", str),
                   _get(d, "thread_id", str))


def _msg_out(m: MessageRef) -> Json:
    return {"chat": _chat_out(m.chat), "message_id": m.message_id}


def _msg_in(d: Any) -> MessageRef:
    return MessageRef(_chat_in(_get(d, "chat", dict)), _get(d, "message_id", str))


def _opt_msg_in(d: Any, key: str) -> MessageRef | None:
    raw = _opt(d, key, dict)
    return None if raw is None else _msg_in(raw)


# --------------------------------------------------------------------------- events --
def _sender_out(s: Sender) -> Json:
    return {"user_id": s.user_id, "name": s.name, "is_bot": s.is_bot, "is_webhook": s.is_webhook}


def _sender_in(d: Any) -> Sender:
    return Sender(_get(d, "user_id", str), _get(d, "name", str), _get(d, "is_bot", bool), _get(d, "is_webhook", bool))


def _event_out(e: Event) -> Json:
    if isinstance(e, Inbound):
        return {"type": "inbound", "event_id": e.event_id, "sender": _sender_out(e.sender), "chat": _chat_out(e.chat), "text": e.text,
                "sent_ms": e.sent_ms, "outside": {"count": e.outside.count, "kinds": list(e.outside.kinds)},
                "attachments": [{"name": a.name, "size": a.size, "type": a.type} for a in e.attachments], "command": e.command}
    if isinstance(e, Answer):
        return {"type": "answer", "nonce": e.nonce, "sender": _sender_out(e.sender), "message": _msg_out(e.message)}
    return {"type": "status", "platform": e.platform, "kind": e.kind.value, "detail": e.detail}


def _event_in(d: Any) -> Event:
    kind = _get(d, "type", str)
    if kind == "inbound":
        outside = _get(d, "outside", dict)
        files = tuple(AttachmentMeta(_get(a, "name", str), _get(a, "size", int), _get(a, "type", str)) for a in _get(d, "attachments", list))
        return Inbound(_get(d, "event_id", str), _sender_in(_get(d, "sender", dict)), _chat_in(_get(d, "chat", dict)), _get(d, "text", str),
                       sent_ms=_get(d, "sent_ms", int), outside=Outside(_get(outside, "count", int), _strs(outside, "kinds")),
                       attachments=files, command=_opt(d, "command", str))
    if kind == "answer":
        return Answer(_get(d, "nonce", str), _sender_in(_get(d, "sender", dict)), _msg_in(_get(d, "message", dict)))
    if kind == "status":
        return Status(_get(d, "platform", str), _enum(StatusKind, d, "kind"), _get(d, "detail", str))
    raise WireError(f"event type {kind!r} is not inbound, answer or status")


def events_out(e: Events) -> Json:
    return {"v": VERSION, "epoch": e.epoch, "gap": e.gap, "events": [{"seq": n.seq, "event": _event_out(n.event)} for n in e.items]}


def events_in(d: Any) -> Events:
    """A read of the events. An item whose event does not decode is a dead letter at its `seq`; one with no `seq` is not an item at all."""
    _versioned(d)
    items: list[Numbered] = []
    dead: list[int] = []
    for n in _get(d, "events", list):
        seq = _get(n, "seq", int)
        try:
            items.append(Numbered(seq, _event_in(_get(n, "event", dict))))
        except WireError:
            dead.append(seq)
    return Events(_get(d, "epoch", str), tuple(items), _get(d, "gap", bool), tuple(dead))


# ---------------------------------------------------------------------------- sends --
def _choice_out(c: Choice) -> Json:
    return {"nonce": c.nonce, "label": c.label, "style": c.style.value}


def _body_out(b: Body) -> Json:
    file = None if b.file is None else {"name": b.file.name, "data": base64.b64encode(b.file.data).decode("ascii")}
    return {"text": b.text, "file": file, "reply_to": None if b.reply_to is None else _msg_out(b.reply_to)}


def _body_in(d: Any) -> Body:
    raw = _opt(d, "file", dict)
    file = None
    if raw is not None:
        try:
            file = OutFile(_get(raw, "name", str), base64.b64decode(_get(raw, "data", str), validate=True))
        except binascii.Error:
            raise WireError("'data' is not base64") from None
    return Body(_get(d, "text", str), file, _opt_msg_in(d, "reply_to"))


def op_out(op: Op) -> Json:
    match op:
        case SendOp():
            return {"v": VERSION, "op": "send", "to": _chat_out(op.to), "body": _body_out(op.body)}
        case EditOp():
            return {"v": VERSION, "op": "edit", "msg": _msg_out(op.msg), "text": op.text, "final": op.final}
        case TypingOp():
            return {"v": VERSION, "op": "typing", "to": _chat_out(op.to)}
        case ThreadOp():
            return {"v": VERSION, "op": "thread", "at": _msg_out(op.at), "title": op.title}
        case PromptOp():
            card = op.card
            return {"v": VERSION, "op": "prompt", "to": _chat_out(op.to), "card": {"title": card.title, "action": card.action, "link": card.link,
                                                                     "choices": [_choice_out(c) for c in card.choices]}}
        case RetireOp():
            return {"v": VERSION, "op": "retire", "msg": _msg_out(op.msg), "outcome": op.outcome}


def op_in(d: Any) -> Op:
    kind = _get(_versioned(d), "op", str)
    if kind == "send":
        return SendOp(_chat_in(_get(d, "to", dict)), _body_in(_get(d, "body", dict)))
    if kind == "edit":
        return EditOp(_msg_in(_get(d, "msg", dict)), _get(d, "text", str), _get(d, "final", bool))
    if kind == "typing":
        return TypingOp(_chat_in(_get(d, "to", dict)))
    if kind == "thread":
        return ThreadOp(_msg_in(_get(d, "at", dict)), _get(d, "title", str))
    if kind == "prompt":
        card = _get(d, "card", dict)
        choices = tuple(Choice(_get(c, "nonce", str), _get(c, "label", str), _enum(ChoiceStyle, c, "style")) for c in _get(card, "choices", list))
        return PromptOp(_chat_in(_get(d, "to", dict)), Prompt(_get(card, "title", str), _get(card, "action", str), choices, _get(card, "link", str)))
    if kind == "retire":
        return RetireOp(_msg_in(_get(d, "msg", dict)), _get(d, "outcome", str))
    raise WireError(f"op {kind!r} is not one the host runs")


def sent_out(s: Sent) -> Json:
    return {"v": VERSION, "ok": s.ok, "message": None if s.message is None else _msg_out(s.message),
            "error_kind": None if s.error_kind is None else s.error_kind.value, "retry_after_s": s.retry_after_s,
            "chat": None if s.chat is None else _chat_out(s.chat)}


def sent_in(d: Any) -> Sent:
    kind = _opt(_versioned(d), "error_kind", str)
    try:
        error = None if kind is None else ErrorKind(kind)
    except ValueError:
        raise WireError(f"error_kind {kind!r} is not known") from None
    chat = _opt(d, "chat", dict)
    return Sent(_get(d, "ok", bool), _opt_msg_in(d, "message"), error, _opt(d, "retry_after_s", float),
                None if chat is None else _chat_in(chat))


# ---------------------------------------------------------------------- enrolment --
def binding_out(b: Binding) -> Json:
    return {"platform": b.platform, "owner_id": b.owner_id, "scope_id": b.scope_id, "channel_ids": sorted(b.channel_ids), "dm": b.dm,
            "dm_chat": b.dm_chat}


def binding_in(d: Any) -> Binding:
    return Binding(_get(d, "platform", str), _get(d, "owner_id", str), _get(d, "scope_id", str), frozenset(_strs(d, "channel_ids")),
                   _get(d, "dm", bool), _get(d, "dm_chat", str))


def identity_out(i: Identity) -> Json:
    return {"bot_user_id": i.bot_user_id, "application_id": i.application_id, "bot_name": i.bot_name, "scopes_seen": list(i.scopes_seen),
            "intents": list(i.intents), "owner_dm": i.owner_dm}


def identity_in(d: Any) -> Identity:
    return Identity(_get(d, "bot_user_id", str), _get(d, "application_id", str), _get(d, "bot_name", str), _strs(d, "scopes_seen"),
                    _strs(d, "intents"), _get(d, "owner_dm", str))


def _limits_out(limits: Limits) -> Json:
    return {"max_chars": limits.max_chars, "min_edit_s": limits.min_edit_s, "edits": limits.edits, "buttons": limits.buttons,
            "threads": limits.threads, "files": limits.files}


def _limits_in(d: Any) -> Limits:
    return Limits(_get(d, "max_chars", int), _get(d, "min_edit_s", float), _get(d, "edits", bool), _get(d, "buttons", bool),
                  _get(d, "threads", bool), _get(d, "files", bool))


def enrolled_out(e: Enrolled) -> Json:
    return {"binding": binding_out(e.binding), "limits": _limits_out(e.limits), "connected": e.connected,
            "identity": None if e.identity is None else identity_out(e.identity), "closed": e.closed}


def enrolled_in(d: Any) -> Enrolled:
    identity = _opt(d, "identity", dict)
    return Enrolled(binding_in(_get(d, "binding", dict)), _limits_in(_get(d, "limits", dict)), _get(d, "connected", bool),
                    None if identity is None else identity_in(identity), _opt(d, "closed", str) or "")
