"""The only way the product writes a note (CLAUDE.md invariant 7).

Read, verify the sha, write a temp file, `os.replace`, and refuse on divergence; never a bare overwrite.
The body is written verbatim; the frontmatter block is the file's, re-rendered from `meta=`, or
`block=` verbatim. `created` is the note's provenance, so it always comes from the file.

* Temp file + `os.replace` + fsync: a crash leaves the old note or the new one, never a truncated one.
* `expected_sha256` is keyword-only with no default: a mismatch is `Diverged`, never a merge.
* Two JSONL records per write (intent, then commit) plus a retained diff of the whole file.

Not owned here: whether a write may happen (`approval_id` is recorded, not enforced), and the index
(every receipt says `index_dirty=True`; the caller runs `index.upsert`).

Residual TOCTOU: our writers serialize on a `flock` outside the vault and re-hash under it right before
`os.replace`; an outside writer holds no lock, so against it the window is microseconds, and what it
wrote survives in the intent record and the diff.
"""

from __future__ import annotations

import fcntl
import os
import re
import stat
import time
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from core import runtime
from core.security.audit import memwrite_dir
from core.memory.adapters import store as store_mod
from core.memory.adapters.store import OutsideFolder, resolve
from core.memory.adapters.write_audit import (
    _append_record,
    _audit_file,
    _open_lock,
    _diff_text,
    _fsync,
    _fsync_dir,
    _retain_diff,
    _with_inline_diff,
    audit_records,
)
from core.types import MEMORY_NS, now_ms
from core.util import rootfd
from core.memory.adapters import store as _store
from core.util import shape
from core.util.fingerprint import sha256_hex

__all__ = [
    "NEW_FILE",
    "GONE",
    "IMMUTABLE_KEYS",
    "SafeWriteError",
    "Diverged",
    "ImmutableKey",
    "NotUTF8",
    "WriteReceipt",
    "safe_write",
    "safe_delete",
    "read_for_write",
    "audit_records",
    "split_frontmatter",
]

# "I expect nothing here yet". Not a hex digest, so creating and overwriting are different calls.
NEW_FILE = "NEW_FILE"

# A delete's `sha256_after`: "nothing here now", distinct from `NEW_FILE`'s "nothing here yet".
GONE = "GONE"

# Keys a caller never sets: `created` is provenance, authored only on a new note. Compared as
# `store._parse_frontmatter` reads them (stripped, lowercased).
IMMUTABLE_KEYS: frozenset[str] = frozenset({"created"})

# Exactly 64 lowercase hex, so a truncated prefix is refused.
_SHA_RE = re.compile(r"\A[0-9a-f]{64}\Z")

# The frontmatter boundary is the reader's (`store._FRONTMATTER`), so the two never disagree.
_STORE_FRONTMATTER = store_mod._FRONTMATTER

# A lock wait has a limit: a job hung on a crashed writer's lock is invisible; a refusal is recorded.
_LOCK_TIMEOUT_S = 10.0


class SafeWriteError(Exception):
    """Base for every refusal this primitive makes. Nothing was written."""


class Diverged(SafeWriteError):
    """What is on disk is not what the caller said was on disk.

    `expected`/`found` are the full digests: `NEW_FILE` when a create found a file, `None` when nothing is there.
    """

    def __init__(self, message: str, *, expected: str | None = None,
                found: str | None = None) -> None:
        super().__init__(message)
        self.expected = expected
        self.found = found


class ImmutableKey(SafeWriteError):
    """An attempt to author `created` (IMMUTABLE_KEYS) — by name or by effect."""


class NotUTF8(SafeWriteError):
    """The target does not decode losslessly; rewriting it would replace bytes with U+FFFD."""


@dataclass(frozen=True)
class WriteReceipt:
    """What happened, enough to find it in the audit log. `path` is folder-relative, posix."""

    path: str
    created_note: bool
    sha256_before: str  # NEW_FILE when created_note
    sha256_after: str
    bytes_before: int
    bytes_after: int
    audit_id: str
    audit_path: str
    diff_path: str
    trace_id: str
    approval_id: str | None
    # None means "there was none", a fact about the write and not a gap in the record.
    grant_id: str | None
    grant_sha256: str | None
    artifact_sha256: str | None
    # Always True on success. The caller indexes the note; this module never touches SQLite.
    index_dirty: bool


# --------------------------------------------------------------------------- bytes and paths


def _store_sha(data: bytes) -> str:
    """The digest `store.read().sha256` produces, computed from bytes.

    Identical on purpose (`errors="replace"`, universal newlines), since a caller's `expected_sha256`
    comes from `store.read()`; otherwise every CRLF note is unwritable. Only the fingerprint is normalised.
    """
    text = data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    return sha256_hex(text, "replace")


def _assert_contained(root: Path, path: Path) -> None:
    """Re-assert containment after every path mutation."""
    if path == root or not path.is_relative_to(root):
        raise OutsideFolder(f"{path} is not inside the memory folder {root}.")


def _canonical_segment(parent: Path, name: str) -> str:
    """The name the filesystem stores for the name the caller typed.

    APFS matches case-insensitively and HFS+ stores NFD, so replacing `note.md` over an entry spelled
    `Note.md` would rename the note; the matched entry's name is used.
    """
    try:
        entries = os.listdir(parent)
    except OSError:
        return name  # parent does not exist yet: a new file, the caller's name stands
    if name in entries or not os.path.lexists(parent / name):
        return name
    nfc = unicodedata.normalize("NFC", name)
    exact = [e for e in entries if unicodedata.normalize("NFC", e) == nfc]
    folded = [e for e in entries if unicodedata.normalize("NFC", e).casefold() == nfc.casefold()]
    for candidates in (exact, folded):
        if len(candidates) == 1:
            return candidates[0]
    raise SafeWriteError(
        f"cannot determine the on-disk name for {name!r} in {parent}: it exists but matches "
        f"{len(folded)} directory entries. Refusing to guess."
    )


def _lock_path_for(path: Path) -> Path:
    """The lock for one note, kept out of the vault so refusals do not litter it; keyed by a path digest."""
    directory = memwrite_dir() / "locks"       # made by `_open_lock`, by handle: a `mkdir` of this path would run through a link the agent put at the folder
    digest = sha256_hex(str(path), "replace")
    return directory / f"{digest}.lock"


def _target(relative: str) -> tuple[Path, Path]:
    """(the folder root, the exact file we would write). Every path refusal is here.

    No suffix coercion: `read_for_write` and `safe_write` must name the same file.
    """

    root = _store.root().resolve()
    path = resolve(relative)  # raises OutsideFolder for `..`, an absolute path, a symlink out
    if path == root:
        raise SafeWriteError(f"{relative!r} names the memory folder itself, not a note.")
    _assert_contained(root, path)
    current = root
    for part in path.relative_to(root).parts:
        current = current / _canonical_segment(current, part)
    path = current
    _assert_contained(root, path)  # a canonical segment differs only in case or unicode form
    if path.is_dir():
        raise SafeWriteError(f"{relative} is a directory, not a note. Refusing to write it.")
    return root, path


def _rel(root: Path, path: Path) -> str:
    return str(path.relative_to(root)).replace(os.sep, "/")


def _read_bytes(path: Path) -> bytes | None:
    """Current content, or None if there is nothing there. FileNotFoundError only."""
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _decode_strict(data: bytes, relative: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NotUTF8(
            f"{relative} is not valid UTF-8 at byte {exc.start}: {exc.reason}. "
            f"Refusing to rewrite a file we cannot read losslessly."
        ) from exc


def split_frontmatter(raw: str) -> tuple[str, str]:
    """(frontmatter block, body), with `block + body == raw`, split by the reader's own regex."""
    match = _STORE_FRONTMATTER.match(raw)
    if not match:
        return "", raw
    return raw[: match.end()], raw[match.end():]


# ------------------------------------------------------------------------------- arguments


def _checked_sha(expected_sha256: object) -> str:
    if not isinstance(expected_sha256, str):
        raise SafeWriteError(
            f"expected_sha256 must be a 64-char hex digest or NEW_FILE; got "
            f"{type(expected_sha256).__name__}"
        )
    if expected_sha256 == NEW_FILE:
        return NEW_FILE
    if not _SHA_RE.match(expected_sha256.lower()):
        raise SafeWriteError(
            f"expected_sha256 {expected_sha256!r} is neither NEW_FILE nor a 64-char hex digest"
        )
    return expected_sha256.lower()


def _checked_text(name: str, value: object) -> str:
    """A `body` or `block` that is a string and encodes as UTF-8 (a lone surrogate is refused before any file exists)."""
    if not isinstance(value, str):
        raise SafeWriteError(f"{name} must be a string; got {type(value).__name__}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise SafeWriteError(
            f"{name} is not encodable as UTF-8 ({exc.reason} at position {exc.start}). Decode "
            f"surrogate-decoded text before writing it to a note."
        ) from None
    return value


def _checked_provenance(trace_id, approval_id, grant_id, grant_sha256, artifact_sha256, actor
                        ) -> tuple[str | None, str | None]:
    """The audit fields, validated. `grant_id`/`grant_sha256` come both or neither."""
    if not isinstance(trace_id, str) or not trace_id.strip():
        raise SafeWriteError("trace_id is required: an unattributable write is not an audited one")
    if not isinstance(actor, str) or not actor.strip():
        raise SafeWriteError("actor is required")
    for name, value in (("approval_id", approval_id), ("grant_id", grant_id)):
        if value is not None and not isinstance(value, str):
            raise SafeWriteError(f"{name} must be a string or None; got {type(value).__name__}")
    if (grant_id is None) != (grant_sha256 is None):
        raise SafeWriteError(
            "grant_id and grant_sha256 go together: pass both or neither (the audit row carries "
            "the hash)."
        )
    for name, value in (("grant_sha256", grant_sha256), ("artifact_sha256", artifact_sha256)):
        if value is None:
            continue
        if not isinstance(value, str) or not _SHA_RE.match(value.lower()):
            raise SafeWriteError(
                f"{name} must be a 64-char hex digest or None; got {value!r}. A malformed digest "
                f"recorded verbatim would read as provenance and compare against nothing."
            )
    return (grant_sha256.lower() if grant_sha256 else None,
            artifact_sha256.lower() if artifact_sha256 else None)


def _checked_shape(meta, block, frontmatter, *, creating: bool
                   ) -> tuple[Mapping[str, object] | None, str | None]:
    """Which frontmatter shape this call is (`meta`/`frontmatter`, `block`, or neither), and the by-name `created` check."""
    if frontmatter is not None:
        if meta is not None:
            raise SafeWriteError("frontmatter= is the older name of meta=; pass one of them")
        meta = frontmatter
    if meta is not None and block is not None:
        raise SafeWriteError("meta= re-renders the block and block= writes one verbatim; pass one")
    if block is not None:
        block = _checked_text("block", block)
    if meta is not None:
        if not hasattr(meta, "items"):
            raise SafeWriteError(
                f"meta must be a mapping of key -> string or list of strings; got "
                f"{type(meta).__name__}")
        never = IMMUTABLE_KEYS - ({"created"} if creating else set())
        for key in meta:
            if isinstance(key, str) and key.strip().casefold() in never:
                raise ImmutableKey(
                    f"{key!r} is immutable through safe_write (IMMUTABLE_KEYS = "
                    f"{sorted(IMMUTABLE_KEYS)}). `created` is the note's provenance and may "
                    f"be authored only on a new note.")
    return meta, block


# ------------------------------------------------------------------------------- composing


def _verify(path: Path, expected: str, rel: str) -> tuple[str, str, int]:
    """(content before, its sha, its size) under the lock, or `Diverged`.

    The strict decode runs after the sha agrees, so a stale caller hears it is stale."""
    data = _read_bytes(path)
    if data is None:
        if expected != NEW_FILE:
            raise Diverged(
                f"{rel}: expected {expected[:12]}… but the file does not exist. "
                f"It was deleted after you read it.",
                expected=expected, found=None,
            )
        return "", NEW_FILE, 0
    actual = _store_sha(data)
    if expected == NEW_FILE:
        raise Diverged(
            f"{rel}: expected to CREATE this note but it already exists "
            f"(sha {actual[:12]}…). Read it and pass its sha to overwrite it.",
            expected=NEW_FILE, found=actual,
        )
    if actual != expected:
        raise Diverged(
            f"{rel}: expected {expected[:12]}… but found {actual[:12]}…. "
            f"The note changed after you read it; re-read and decide again.",
            expected=expected, found=actual,
        )
    return _decode_strict(data, rel), actual, len(data)


def _compose(before_raw: str, body: str, meta, block: str | None, *, creating: bool,
             rel: str) -> tuple[str, list[str]]:
    """(the whole file after this write, the keys whose parsed value changed).

    Checked on the output, which input validation cannot cover: the file must split into exactly the
    block this write authored (a body cannot forge frontmatter), and its parsed `created` must equal
    the file's.
    """
    old_block, _ = split_frontmatter(before_raw)
    if block is not None:
        new_block = block
    elif meta is not None:
        try:
            new_block = store_mod.render_block(meta, old_block)
        except ValueError as exc:
            raise SafeWriteError(f"{rel}: {exc}") from None
    else:
        new_block = old_block
    after_raw = new_block + body
    composed, _ = split_frontmatter(after_raw)
    if composed != new_block:
        raise SafeWriteError(
            f"{rel}: refusing — the composed note's frontmatter is not the block this "
            f"write authored. A `body` that begins with a `---` block would set keys nobody "
            f"asked for; pass metadata through `meta=`, not through `body`."
        )
    before_keys = store_mod._parse_frontmatter(old_block)[0]
    after_keys = store_mod._parse_frontmatter(new_block)[0]
    for key in sorted(IMMUTABLE_KEYS):
        if before_keys.get(key) == after_keys.get(key):
            continue
        if creating and key == "created":
            continue
        raise ImmutableKey(
            f"{rel}: the composed frontmatter changes {key!r} "
            f"({before_keys.get(key)!r} -> {after_keys.get(key)!r}). `created` "
            f"come from the file, never from a caller. Nothing was written."
        )
    changed = sorted(key for key in set(before_keys) | set(after_keys)
                     if before_keys.get(key) != after_keys.get(key))
    return after_raw, changed


def _acquire(lock_fd: int, rel: str) -> None:
    deadline = time.monotonic() + _LOCK_TIMEOUT_S
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise SafeWriteError(
                    f"{rel}: another writer has held the lock for "
                    f"{_LOCK_TIMEOUT_S:.0f}s. Refusing rather than blocking a job forever."
                )
            time.sleep(0.02)


def _swap_in(root: Path, rel: str, after_bytes: bytes, *, sha_before: str) -> None:
    """Temp file in the same folder, fsync, re-hash the target under the lock, rename over it, fsync the folder.

    Every step is relative to a folder handle opened from `root` without following links
    (`core/util/rootfd.py`), so a folder swapped for a link refuses. The temp is a hidden `.…tmp` that
    `store.walk` skips."""
    *folders, name = rel.split("/")
    with rootfd.opened(root) as top:
        if top is None:
            raise OSError(f"{root} is not a plain folder")
        below = rootfd.descend(top, folders) if folders else os.dup(top)
        temp: str | None = f".{name[:80]}.{uuid.uuid4().hex[:12]}.tmp"
        try:
            out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=below)
            with os.fdopen(out, "wb") as handle:
                handle.write(after_bytes)
                handle.flush()
                os.fchmod(handle.fileno(), 0o640 if runtime.in_container() else 0o644)  # table: memory 0640 (the console writes it, the room reads it); host 0644
                _fsync(handle.fileno())
            current = _read_below(below, name)
            current_sha = NEW_FILE if current is None else _store_sha(current)
            if current_sha != sha_before:
                raise Diverged(
                    f"{rel}: changed while we were preparing the write "
                    f"({sha_before[:12]}… -> {current_sha[:12]}…). Nothing was written.",
                    expected=sha_before, found=current_sha,
                )
            os.replace(temp, name, src_dir_fd=below, dst_dir_fd=below)
            temp = None
            _fsync(below)
        finally:
            # Every exit path, including the refusals: no temp file survives a failed write.
            if temp is not None:
                try:
                    os.unlink(temp, dir_fd=below)
                except OSError:
                    pass
            os.close(below)


def _read_below(below: int, name: str) -> bytes | None:
    """The note `name` in the opened folder, or None when it is not there. A link or anything but a file at the name is `OSError`."""
    try:
        out = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=below)
    except FileNotFoundError:
        return None
    with os.fdopen(out, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"{name!r} is not a file")
        return handle.read()


def _unlink_verified(root: Path, path: Path, *, sha_before: str, rel: str) -> None:
    """The re-hash right before an `unlink`, which has no temp file to make it atomic.

    The unlink is relative to folder handles opened without following links, so a folder swapped for a
    link after the re-hash refuses."""
    current = _read_bytes(path)
    current_sha = NEW_FILE if current is None else _store_sha(current)
    if current_sha != sha_before:
        raise Diverged(
            f"{rel}: changed while we were preparing the delete "
            f"({sha_before[:12]}… -> {current_sha[:12]}…). Nothing was deleted.",
            expected=sha_before, found=current_sha,
        )
    *folders, name = rel.split("/")
    with rootfd.opened(root) as fd:
        if fd is None:
            raise OSError(f"{root} is not a plain folder")
        below = rootfd.descend(fd, folders) if folders else os.dup(fd)
        try:
            os.unlink(name, dir_fd=below)
        finally:
            os.close(below)
    _fsync_dir(path.parent)


# ------------------------------------------------------------------------------- the primitive


def read_for_write(relative: str) -> tuple[str, str, str]:
    """(expected_sha256, frontmatter block, body): the read half, `(NEW_FILE, "", "")` for no file.

    Decodes strictly (`NotUTF8`): it never hands back what the write half would refuse.
    """
    _, path = _target(relative)
    data = _read_bytes(path)
    if data is None:
        return NEW_FILE, "", ""
    raw = _decode_strict(data, relative)
    block, body = split_frontmatter(raw)
    return _store_sha(data), block, body


def safe_write(
    relative: str,
    *,
    expected_sha256: str,
    body: str,
    meta: Mapping[str, object] | None = None,
    block: str | None = None,
    frontmatter: Mapping[str, object] | None = None,
    trace_id: str,
    approval_id: str | None = None,
    grant_id: str | None = None,
    grant_sha256: str | None = None,
    artifact_sha256: str | None = None,
    actor: str = "product",
    reverts_audit_id: str | None = None,
) -> WriteReceipt:
    """Write one note, or refuse.

    `reverts_audit_id` names the write this one undoes (`revert`), so the undo is a link on the chain.
    The block is the file's own with neither `meta` nor `block`, rendered from `meta=`, or `block=` verbatim.

    Raises `Diverged`, `ImmutableKey`, `NotUTF8`, `SafeWriteError` or `store.OutsideFolder`; in every
    case nothing is written, no temp file is left and no `commit` is recorded.
    """
    # Arguments first: no lock file until the call is well-formed.
    expected = _checked_sha(expected_sha256)
    body = _checked_text("body", body)
    grant_sha256, artifact_sha256 = _checked_provenance(
        trace_id, approval_id, grant_id, grant_sha256, artifact_sha256, actor)
    creating = expected == NEW_FILE
    meta, block = _checked_shape(meta, block, frontmatter, creating=creating)

    root, path = _target(relative)
    rel = _rel(root, path)
    if creating:
        shape.ensure_folder(path.parent)
    elif not path.parent.is_dir():
        raise Diverged(
            f"{rel}: expected {expected[:12]}… but the containing directory does not exist"
        )

    # One exclusive lock for read-verify-replace; never unlinked (that hands out a lock on an orphan inode).
    lock_fd = _open_lock(_lock_path_for(path).name)
    try:
        _acquire(lock_fd, rel)
        before_raw, sha_before, bytes_before = _verify(path, expected, rel)
        after_raw, changed_keys = _compose(before_raw, body, meta, block, creating=creating,
                                           rel=rel)
        after_bytes = after_raw.encode("utf-8")
        sha_after = _store_sha(after_bytes)

        audit_id = f"{re.sub(r'[^A-Za-z0-9._-]', '_', trace_id)[:40]}-{uuid.uuid4().hex}"
        diff = _diff_text(before_raw, after_raw, rel)
        diff_path = _retain_diff(audit_id, diff)
        audit_file = _audit_file()  # chosen once: both records land in the same file
        record = _with_inline_diff({
            "audit_id": audit_id,
            "phase": "intent",
            "ts_ms": now_ms(),
            "ns": MEMORY_NS,
            "path": rel,
            "abs_path": str(path),
            "trace_id": trace_id,
            "approval_id": approval_id,
            "grant_id": grant_id,
            "grant_sha256": grant_sha256,
            "artifact_sha256": artifact_sha256,
            "actor": actor,
            "sha256_before": sha_before,
            "sha256_after": sha_after,
            "bytes_before": bytes_before,
            "bytes_after": len(after_bytes),
            "created_note": creating,
            "reverts_audit_id": reverts_audit_id,
            "frontmatter_keys_changed": changed_keys,
            "diff_path": str(diff_path),
            "diff_sha256": sha256_hex(diff),
        }, diff)
        _append_record(audit_file, record)

        _assert_contained(root, path)  # last check before we open anything for writing
        _swap_in(root, rel, after_bytes, sha_before=sha_before)

        _append_record(audit_file, dict(record, phase="commit", ts_ms=now_ms()))
        return WriteReceipt(
            path=rel,
            created_note=creating,
            sha256_before=sha_before,
            sha256_after=sha_after,
            bytes_before=bytes_before,
            bytes_after=len(after_bytes),
            audit_id=audit_id,
            audit_path=str(audit_file),
            diff_path=str(diff_path),
            trace_id=trace_id,
            approval_id=approval_id,
            grant_id=grant_id,
            grant_sha256=grant_sha256,
            artifact_sha256=artifact_sha256,
            index_dirty=True,
        )
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def safe_delete(
    relative: str,
    *,
    expected_sha256: str,
    trace_id: str,
    approval_id: str | None = None,
    grant_id: str | None = None,
    grant_sha256: str | None = None,
    artifact_sha256: str | None = None,
    actor: str = "product",
    reverts_audit_id: str | None = None,
) -> WriteReceipt:
    """Remove one note, or refuse: `safe_write`'s twin (same lock, compare-and-swap, re-verify, records, diff).

    The record says `op="delete"` and `sha256_after=GONE`. `expected_sha256` is required and `NEW_FILE` is
    refused: a delete must state what it deletes. `reverts_audit_id` marks it an undo.

    Raises `Diverged`, `NotUTF8`, `SafeWriteError` or `store.OutsideFolder`; nothing is deleted then.
    """
    expected = _checked_sha(expected_sha256)
    if expected == NEW_FILE:
        raise SafeWriteError(
            "expected_sha256 must name what is currently on disk; NEW_FILE means \"nothing "
            "here yet\", which is never a fact a delete can act on."
        )
    grant_sha256, artifact_sha256 = _checked_provenance(
        trace_id, approval_id, grant_id, grant_sha256, artifact_sha256, actor)

    root, path = _target(relative)
    rel = _rel(root, path)

    lock_fd = _open_lock(_lock_path_for(path).name)
    try:
        _acquire(lock_fd, rel)
        before_raw, sha_before, bytes_before = _verify(path, expected, rel)

        audit_id = f"{re.sub(r'[^A-Za-z0-9._-]', '_', trace_id)[:40]}-{uuid.uuid4().hex}"
        diff = _diff_text(before_raw, "", rel)
        diff_path = _retain_diff(audit_id, diff)
        audit_file = _audit_file()  # chosen once: both records land in the same file
        record = _with_inline_diff({
            "audit_id": audit_id,
            "phase": "intent",
            "ts_ms": now_ms(),
            "ns": MEMORY_NS,
            "path": rel,
            "abs_path": str(path),
            "trace_id": trace_id,
            "approval_id": approval_id,
            "grant_id": grant_id,
            "grant_sha256": grant_sha256,
            "artifact_sha256": artifact_sha256,
            "actor": actor,
            "sha256_before": sha_before,
            "sha256_after": GONE,
            "bytes_before": bytes_before,
            "bytes_after": 0,
            "created_note": False,
            "reverts_audit_id": reverts_audit_id,
            "op": "delete",
            "path_before": rel,
            "path_after": None,
            "frontmatter_keys_changed": None,
            "diff_path": str(diff_path),
            "diff_sha256": sha256_hex(diff),
        }, diff)
        _append_record(audit_file, record)

        _assert_contained(root, path)  # last check before the destructive step
        _unlink_verified(root, path, sha_before=sha_before, rel=rel)

        _append_record(audit_file, dict(record, phase="commit", ts_ms=now_ms()))
        return WriteReceipt(
            path=rel,
            created_note=False,
            sha256_before=sha_before,
            sha256_after=GONE,
            bytes_before=bytes_before,
            bytes_after=0,
            audit_id=audit_id,
            audit_path=str(audit_file),
            diff_path=str(diff_path),
            trace_id=trace_id,
            approval_id=approval_id,
            grant_id=grant_id,
            grant_sha256=grant_sha256,
            artifact_sha256=artifact_sha256,
            index_dirty=True,
        )
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)
