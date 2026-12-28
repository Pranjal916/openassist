"""The images the owner sends with a message: read from the request, kept beside the message, and put back into a model call.

An image is the owner's content, kept and deleted with its message (migration 166). The loop's messages carry only
the ids (`images: [id, ...]`), so a checkpoint or a kept call text never holds the bytes; `inlined` puts the bytes in
just before a call, and the model client leaves them out for a model that takes none (`core.inference.model`).
Only a `data:` URL is read: the server fetches no image from anywhere.
"""

from __future__ import annotations

import base64
import binascii
import re
import sqlite3
from typing import NamedTuple

from core.config import wire as wire_cfg
from core.types import now_ms

__all__ = ["MAX_PER_MESSAGE", "CALL_BYTES_MAX", "Image", "Refused", "read", "resolved", "keep", "forget", "of_message", "ids_of", "listed", "one",
           "attach", "inlined"]

#: The most images one message may carry.
MAX_PER_MESSAGE = 4

#: The most image bytes one model call carries, newest first: under hostd's body cap once base64 (`hostd.wire_shape.MAX_BODY_BYTES`).
CALL_BYTES_MAX = 16 * 1024 * 1024

#: The first bytes of each type, so a file is the type it says it is.
_MAGIC = {"image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",), "image/gif": (b"GIF87a", b"GIF89a")}
_DATA_URL = re.compile(r"data:([a-z/+.-]+);base64,(.*)", re.DOTALL)


class Image(NamedTuple):
    media_type: str
    data: bytes


class Refused(ValueError):
    """An image the door does not take; the message says why in the owner's words."""


def _is(media_type: str, data: bytes) -> bool:
    if media_type == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return data.startswith(_MAGIC[media_type])


def _an_id(item: object) -> bool:
    return isinstance(item, int) and not isinstance(item, bool) and item > 0


def read(raw: object) -> list[Image | int]:
    """The request's `images`: a list of `data:` URLs of an allowed type, at most `MAX_PER_MESSAGE`, each at most `wire.IMAGE_BYTES_MAX`
    and holding the type it names, or ids of images this chat keeps (an edit keeping one; `resolved` reads them). Anything else is `Refused`."""
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) or _an_id(item) for item in raw):
        raise Refused("images must be a list of data: URLs or ids of this chat's images")
    if len(raw) > MAX_PER_MESSAGE:
        raise Refused(f"a message can carry at most {MAX_PER_MESSAGE} images")
    out: list[Image | int] = []
    for n, item in enumerate(raw, 1):
        if isinstance(item, int):
            out.append(item)
            continue
        found = _DATA_URL.fullmatch(item)
        if found is None:
            raise Refused(f"image {n} is not a data: URL; nothing is fetched from a link")
        media_type = found.group(1)
        if media_type not in wire_cfg.IMAGE_TYPES:
            raise Refused(f"image {n} is {media_type}; a message takes PNG, JPEG, GIF or WebP")
        try:
            data = base64.b64decode(found.group(2), validate=True)
        except (binascii.Error, ValueError):
            raise Refused(f"image {n} is not readable base64") from None
        if len(data) > wire_cfg.IMAGE_BYTES_MAX:
            raise Refused(f"image {n} is {len(data) / 1_048_576:.1f} MB; the most an image can be is {wire_cfg.IMAGE_BYTES_MAX / 1_048_576:.2f} MB, "
                          "5 MB once encoded for the model")
        if not _is(media_type, data):
            raise Refused(f"image {n} is not the {media_type} it says it is")
        out.append(Image(media_type, data))
    return out


#: Image rows with their bytes: a repeat's (`same_as`, migration 168) are those of the row it repeats, in the same chat.
_ROWS = ("SELECT i.id, i.message_id, i.session_id, i.media_type, COALESCE(o.data, i.data) AS data FROM message_images i "
         "LEFT JOIN message_images o ON o.id = i.same_as AND o.session_id = i.session_id")


def resolved(conn: sqlite3.Connection, session_id: str, images: list[Image | int]) -> list[Image]:
    """`read`'s list with each id made the image this chat keeps under it; an id of no image of this chat is `Refused`."""
    out = []
    for n, item in enumerate(images, 1):
        if isinstance(item, int) and (item := one(conn, session_id, item)) is None:
            raise Refused(f"image {n} is not an image of this chat")
        out.append(item)
    return out


def keep(conn: sqlite3.Connection, session_id: str, message_id: int, images: list[Image]) -> None:
    """Keep `images` with the message. Bytes this chat already holds are a repeat of that row, never a second copy."""
    if not images:
        return
    with conn:
        for image in images:
            held = conn.execute("SELECT id FROM message_images WHERE session_id = ? AND same_as IS NULL AND media_type = ? AND length(data) = ? "
                                "AND data = ? ORDER BY id LIMIT 1", (session_id, image.media_type, len(image.data), image.data)).fetchone()
            conn.execute("INSERT INTO message_images (message_id, session_id, media_type, data, created_ms, same_as) VALUES (?, ?, ?, ?, ?, ?)",
                         (message_id, session_id, image.media_type, b"" if held else image.data, now_ms(), held["id"] if held else None))


def forget(conn: sqlite3.Connection, message_id: int) -> None:
    """Delete a message's images inside the caller's transaction. Bytes another row repeats move to the first repeat first."""
    for row in conn.execute("SELECT id, data FROM message_images WHERE message_id = ? AND same_as IS NULL", (message_id,)).fetchall():
        heir = conn.execute("SELECT id FROM message_images WHERE same_as = ? AND message_id != ? ORDER BY id LIMIT 1", (row["id"], message_id)).fetchone()
        if heir is not None:
            conn.execute("UPDATE message_images SET data = ?, same_as = NULL WHERE id = ?", (row["data"], heir["id"]))
            conn.execute("UPDATE message_images SET same_as = ? WHERE same_as = ?", (heir["id"], row["id"]))
    conn.execute("DELETE FROM message_images WHERE message_id = ?", (message_id,))


def of_message(conn: sqlite3.Connection, message_id: int) -> list[Image]:
    """A message's images, in the order sent (an edit or a regenerate sends them again)."""
    return [Image(r["media_type"], bytes(r["data"])) for r in conn.execute(f"{_ROWS} WHERE i.message_id = ? ORDER BY i.id", (message_id,))]


def ids_of(conn: sqlite3.Connection, message_ids: list[int]) -> dict[int, list[int]]:
    """`{message id: [image id, ...]}` for those of `message_ids` that carry images. A database older than migration 166 (the room
    does not migrate) has none."""
    if not message_ids:
        return {}
    out: dict[int, list[int]] = {}
    try:
        rows = conn.execute(f"SELECT id, message_id FROM message_images WHERE message_id IN ({','.join('?' * len(message_ids))}) ORDER BY id",
                            list(message_ids)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return {}
        raise
    for row in rows:
        out.setdefault(int(row["message_id"]), []).append(int(row["id"]))
    return out


def listed(conn: sqlite3.Connection, message_ids: list[int]) -> dict[int, list[dict]]:
    """`{message id: [{id, media_type}, ...]}`: what the thread shows a thumbnail of, without the bytes."""
    if not message_ids:
        return {}
    out: dict[int, list[dict]] = {}
    for row in conn.execute(f"SELECT id, message_id, media_type FROM message_images WHERE message_id IN ({','.join('?' * len(message_ids))}) "
                            "ORDER BY id", list(message_ids)):
        out.setdefault(int(row["message_id"]), []).append({"id": int(row["id"]), "media_type": row["media_type"]})
    return out


def one(conn: sqlite3.Connection, session_id: str, image_id: int) -> Image | None:
    row = conn.execute(f"{_ROWS} WHERE i.id = ? AND i.session_id = ?", (image_id, session_id)).fetchone()
    return Image(row["media_type"], bytes(row["data"])) if row is not None else None


def attach(conn: sqlite3.Connection, entries: tuple[tuple[dict, int | None], ...]) -> tuple[tuple[dict, int | None], ...]:
    """Each user row of `entries` (`history_entries`) that carries images, with their ids as `images`."""
    held = ids_of(conn, [row_id for message, row_id in entries if row_id is not None and message.get("role") == "user"])
    if not held:
        return entries
    return tuple(({**message, "images": held[row_id]} if message.get("role") == "user" and row_id in held else message, row_id)
                 for message, row_id in entries)


def _note(content: object, count: int, why: str) -> str:
    said = f"[The owner sent {count} image{'s' if count > 1 else ''} here that {'are' if count > 1 else 'is'} {why}.]"
    return f"{content}\n\n{said}" if content else said


def inlined(conn: sqlite3.Connection | None, messages: list[dict], session_id: str) -> list[dict]:
    """`messages` with each message's image ids turned into `{media_type, data}` (base64), newest first up to `CALL_BYTES_MAX`.
    Only `session_id`'s own images are read: an id reused after its chat was deleted names another chat's image. An image
    no longer kept, or past the cap, is a line in the message's text instead. `messages` itself is not changed."""
    if conn is None or not any(m.get("images") for m in messages):
        return messages
    wanted = [i for m in messages for i in m.get("images") or () if isinstance(i, int)]
    try:
        rows = {int(r["id"]): r for r in conn.execute(
            f"{_ROWS} WHERE i.session_id = ? AND i.id IN ({','.join('?' * len(wanted))})",
            [session_id, *wanted])} if wanted else {}
    except sqlite3.OperationalError:
        rows = {}
    out, room = list(messages), CALL_BYTES_MAX
    for at in range(len(out) - 1, -1, -1):
        message = out[at]
        if not message.get("images"):
            continue
        sent, gone, over = [], 0, 0
        for image_id in message["images"]:
            row = rows.get(image_id) if isinstance(image_id, int) else None
            if row is None:
                gone += 1
            elif len(row["data"]) > room:
                over += 1
            else:
                room -= len(row["data"])
                sent.append({"media_type": row["media_type"], "data": base64.b64encode(row["data"]).decode("ascii")})
        content = message.get("content")
        if gone:
            content = _note(content, gone, "no longer kept")
        if over:
            content = _note(content, over, "left out of this call, which already carries as many image bytes as one can")
        out[at] = {**{k: v for k, v in message.items() if k != "images"}, "content": content, **({"images": sent} if sent else {})}
    return out
