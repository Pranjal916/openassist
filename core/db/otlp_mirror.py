"""A cursor-tailed mirror of `events` to an OTLP collector, off by default, never on the hot path.

Started only when `OPENASSIST_OTLP_ENDPOINT` is set. It reads the committed table on its own read-only
connection and keeps its place in `obs_cursor` (migration 111), so a slow collector never delays a write.

* The cursor moves on a 2xx only; anything else retries after a backoff. Nothing raises into the console.
* A row waits for its run to settle (`agent.otlp_settle_seconds`), since the audit fold rewrites `allowed`
  and `status`; released at `agent.otlp_hold_max_seconds`. A held row holds every row behind it.
* `resumed` markers are not exported. The first start begins at `MAX(id)`: no replay.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from core.db import migrate as migrations
from core.obs import otlp

__all__ = ["KNOBS", "LIVE", "export_once", "start"]

log = logging.getLogger(__name__)

#: The `agent.otlp_<knob>` policy keys, every number this module acts on.
KNOBS = ("poll_seconds", "batch_rows", "settle_seconds", "hold_max_seconds",
         "timeout_seconds", "backoff_max_seconds")
#: A run still going (`core.runs.cancel.UNSETTLED`, pinned by a test; core.runs sits above core.db).
LIVE = ("queued", "running")
_NAME = "otlp"
_PATH = "/v1/traces"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


# No proxy and no redirect: the collector is the one peer named.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _url(endpoint: str | None) -> str | None:
    base = (endpoint or "").strip().rstrip("/")
    if not base:
        return None
    if urlsplit(base).scheme not in ("http", "https"):
        log.warning("otlp: OPENASSIST_OTLP_ENDPOINT is not an http(s) URL; the mirror is off")
        return None
    return base if base.endswith(_PATH) else base + _PATH


def _post(url: str, body: dict, timeout: int) -> None:
    req = urllib.request.Request(url, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"}, method="POST")
    with _OPENER.open(req, timeout=timeout) as resp:
        if not 200 <= resp.status < 300:
            raise OSError(f"collector answered {resp.status}")


def _marks(n: int) -> str:
    return ", ".join("?" * n)


def _ready(row, run, now: int, settle_ms: int, hold_ms: int) -> bool:
    if now - row["ts"] >= hold_ms:
        return True
    if run is not None and run["status"] in LIVE:
        return False
    since = max(row["ts"], (run["ended_ts"] or 0) if run is not None else 0)
    return now - since >= settle_ms


def _advance(db: Path | str, to: int, now: int) -> None:
    conn = migrations.connect(db)
    try:
        with conn:
            conn.execute("INSERT INTO obs_cursor (name, last_id, updated_ms) VALUES (?, ?, ?) "
                         "ON CONFLICT(name) DO UPDATE SET last_id = excluded.last_id, "
                         "updated_ms = excluded.updated_ms", (_NAME, to, now))
    finally:
        conn.close()


def export_once(db: Path | str, url: str, knobs: dict[str, int], *,
                now_ms: int | None = None) -> int:
    """One pass: send the ready rows after the cursor, then move it. Returns how many rows the
    cursor passed. Raises when the collector did not answer 2xx, with the cursor where it was."""
    now = int(time.time() * 1000) if now_ms is None else now_ms
    reader = migrations.open_readonly(db, allow_immutable=False)
    try:
        at = reader.execute("SELECT last_id FROM obs_cursor WHERE name = ?", (_NAME,)).fetchone()
        if at is None:
            _advance(db, reader.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0],
                     now)
            return 0
        rows = reader.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?",
                              (at[0], knobs["batch_rows"])).fetchall()
        traces = sorted({r["trace_id"] for r in rows if r["trace_id"]})
        runs = {r["trace_id"]: dict(r) for r in reader.execute(
            f"SELECT trace_id, status, started_ts, ended_ts, tier, ns FROM runs "
            f"WHERE trace_id IN ({_marks(len(traces))})", traces)} if traces else {}
        settle, hold = knobs["settle_seconds"] * 1000, knobs["hold_max_seconds"] * 1000
        batch = []
        for r in rows:
            if not _passed_over(r) and not _ready(r, runs.get(r["trace_id"]), now, settle, hold):
                break
            batch.append(r)
        sent = [r for r in batch if not _passed_over(r)]
        if sent and traces:
            firsts = {r["trace_id"]: r["first"] for r in reader.execute(
                f"SELECT trace_id, MIN(id) AS first FROM events "
                f"WHERE trace_id IN ({_marks(len(traces))}) GROUP BY trace_id", traces)}
            ids = {r["id"] for r in sent}
            roots = [t for t, first in firsts.items() if first in ids]
            _post(url, otlp.export_request(sent, runs, roots), knobs["timeout_seconds"])
    finally:
        reader.close()
    if batch:
        _advance(db, batch[-1]["id"], now)
    return len(batch)


def _passed_over(row) -> bool:
    """A row the cursor moves past without sending: the resume marker, or one an OTLP span
    cannot be made of (no trace, no time)."""
    return not row["trace_id"] or row["ts"] is None or (row["kind"] == "model_call" and row["status"] == "resumed")


async def _forever(db: Path | str, url: str, knobs: dict[str, int]) -> None:
    failures = 0
    while True:
        try:
            moved = await asyncio.to_thread(export_once, db, url, knobs)
            if failures:
                log.warning("otlp: collector answers again")
            failures = 0
            delay = 0 if moved >= knobs["batch_rows"] else knobs["poll_seconds"]
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                            # noqa: BLE001
            failures += 1
            if failures == 1:
                log.warning("otlp: export failed, backing off: %s", type(exc).__name__)
            delay = min(knobs["poll_seconds"] * 2 ** min(failures, 16), knobs["backoff_max_seconds"])
        await asyncio.sleep(delay)


def start(db: Path | str, endpoint: str | None, read_knob) -> "asyncio.Task | None":
    """The mirror as a task on the running loop, or None without an endpoint. `read_knob` is the policy
    reader, passed in because core.security sits above this package."""
    url = _url(endpoint)
    if url is None:
        return None
    try:
        knobs = {k: read_knob(f"otlp_{k}") for k in KNOBS}
    except Exception as exc:                                                # noqa: BLE001
        log.warning("otlp: the mirror is off: %s", exc)
        return None
    return asyncio.get_running_loop().create_task(_forever(db, url, knobs))
