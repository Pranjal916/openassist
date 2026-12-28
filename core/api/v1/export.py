"""`POST /api/v1/export`: everything the owner keeps here as one zip (`manifest.json` lists the
files and what is left out). NOTHING HERE IS A SECRET AND THE ARCHIVE IS BUILT FROM NAMED SOURCES
ONLY: no vault entry, API token or session cookie is read. The audit chain comes from `audit_dir()`,
not the capped `GET /audit`.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from core.views import reads
from core.api.v1._base import _conn, guarded
from core.memory.factory import service as memory_service
from core.security import audit as audit_mod
from core.security import rails as rails_mod
from core.sessions import store as sessions_mod
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["export_everything"]

#: What the archive never holds, said in its manifest so the owner reads it rather than assumes it.
LEFT_OUT = (
    {"what": "vault entries", "why": "credentials stay in the vault; they are not data you export"},
    {"what": "API tokens", "why": "a bearer in an archive is a key to this install"},
    {"what": "session cookies", "why": "signing in again is the way back, not a file"},
)


def _bound() -> int:
    """`agent.export_bytes_max`, counted over the archive's uncompressed bytes; over it the route
    refuses with a 413 that names both figures, before any file is read."""
    return rails_mod.agent_required_positive_int("export_bytes_max")


_bound()   # a missing or bad key stops the start, naming agent.export_bytes_max


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


def _memory_files(memory_root: Path) -> Iterator[tuple[str, Path]]:
    """Skips `.`/`_`-prefixed names (the write path's temporaries, as `memory.store.walk` does) and
    anything that resolves outside the folder."""
    base = memory_root.resolve()
    if not base.is_dir():
        return
    for path in sorted(base.rglob("*")):
        relative = path.relative_to(base)
        if any(part.startswith((".", "_")) for part in relative.parts):
            continue
        if path.is_file() and path.resolve().is_relative_to(base):
            yield f"memory/{relative.as_posix()}", path


def _audit_files() -> list[tuple[str, Path]]:
    directory = audit_mod.audit_dir()
    if not directory.is_dir():
        return []
    return [(f"audit/{p.name}", p) for p in sorted(directory.glob("gateway-*.jsonl"))
            if p.is_file()]


def _json_bytes(value) -> bytes:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")


_EVERY_MESSAGE = 2**62   # messages_of defaults to 500 and walks back from the head: too few for an archive


def _database_parts(request: Request) -> list[tuple[str, bytes]]:
    """Conversations and the schedule, serialised once so their size is known before zipping."""
    with contextlib.closing(_conn(request)) as c:
        sessions = sessions_mod.listing(c, limit=-1, include_archived=True)
        parts = [(f"conversations/{one.id}.json",
                  _json_bytes({**one.to_dict(), "messages": [
                      m.to_dict() for m in sessions_mod.messages_of(c, one.id, limit=_EVERY_MESSAGE)]}))
                 for one in sessions]
        runs = reads.job_run_count(c)
        parts.append(("schedule.json", _json_bytes(reads.schedule_dict(c, limit=max(1, runs)))))
    return parts


def _section(name: str) -> str:
    return name.split("/", 1)[0] if "/" in name else name.removesuffix(".json")


@guarded.post("/export")
def export_everything(request: Request) -> StreamingResponse:
    # A POST because it does work and its answer is a file, not a page.
    limit = _bound()
    on_disk = list(_memory_files(memory_service().memory_root())) + _audit_files()
    parts = _database_parts(request)
    total = sum(path.stat().st_size for _, path in on_disk) + sum(len(b) for _, b in parts)
    if total > limit:
        raise HTTPException(413, {
            "error": "export_too_large",
            "detail": f"The archive would be {_megabytes(total)} ({total} bytes), over the "
                      f"{_megabytes(limit)} bound ({limit} bytes, agent.export_bytes_max in "
                      f"config/policy.json). Nothing was built."})

    made = now_ms()
    entries: list[dict] = []
    archive = tempfile.TemporaryFile()   # anonymous: gone when closed, never a name on disk
    try:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            def add(name: str, data: bytes) -> None:
                zf.writestr(zipfile.ZipInfo(name, datetime.fromtimestamp(
                    made / 1000, timezone.utc).timetuple()[:6]), data,
                    compress_type=zipfile.ZIP_DEFLATED)
                entries.append({"path": name, "bytes": len(data),
                                "sha256": sha256_hex(data)})

            for name, path in on_disk:
                data = path.read_bytes()
                if name.startswith("audit/") and data and not data.endswith(b"\n"):
                    data = data[:data.rfind(b"\n") + 1]   # a line still being written is not yet chain
                add(name, data)
            for name, data in parts:
                add(name, data)
            sections: dict[str, dict] = {}
            for entry in entries:
                one = sections.setdefault(_section(entry["path"]), {"files": 0, "bytes": 0})
                one["files"] += 1
                one["bytes"] += entry["bytes"]
            manifest = {"format": 1, "created_ms": made, "bytes": sum(e["bytes"] for e in entries),
                        "limit_bytes": limit, "sections": sections, "files": entries,
                        "left_out": list(LEFT_OUT)}
            zf.writestr("manifest.json", _json_bytes(manifest))
        size = archive.seek(0, 2)
        archive.seek(0)
    except BaseException:
        archive.close()
        raise

    def chunks() -> Iterator[bytes]:
        with archive:
            while block := archive.read(1 << 16):
                yield block

    stamp = datetime.fromtimestamp(made / 1000, timezone.utc).strftime("%Y%m%d-%H%M%S")
    return StreamingResponse(chunks(), media_type="application/zip", headers={
        "Content-Length": str(size),
        "Content-Disposition": f'attachment; filename="openassist-export-{stamp}.zip"',
        "Cache-Control": "no-store"})
