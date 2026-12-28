"""A critic that could not keep up is a finding, not a silent `unreviewed`.

`critic.review` fails open: past its wall the card goes to the owner with no opinion. That is
right for the card and wrong as the only record, because a reviewer that times out on every
head edit looks the same as no reviewer at all. One `findings` row per reviewer model
(`UNIQUE (fingerprint, instance)`) counts how many times it happened (`sweeps`), so a critic
that cannot keep up is seen on the findings screen. Never raises.
"""

from __future__ import annotations

import json
import sqlite3

from core import runtime as runtime_mod
from core.types import now_ms

DETECTOR = "critic"


def record(conn: sqlite3.Connection | None, *, model: str, why: str, ms: int = 0) -> None:
    """File, or bump, the finding for `model` not answering in time."""
    if conn is None:
        return
    now = now_ms()
    name = model or "the reviewer"
    try:
        with conn:
            conn.execute(
                "INSERT INTO findings (fingerprint, detector, instance, severity, headline, "
                "detail, evidence, next, first_seen, last_seen, peak, latest) "
                "VALUES (?, ?, ?, 'warn', ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(fingerprint, instance) DO UPDATE SET headline = excluded.headline, "
                "detail = excluded.detail, evidence = excluded.evidence, "
                "last_seen = excluded.last_seen, sweeps = sweeps + 1, "
                "peak = MAX(peak, excluded.latest), latest = excluded.latest",
                (f"critic-did-not-keep-up:{name}", DETECTOR, runtime_mod.instance(),
                 f"the critic ({name}) could not keep up: cards went to you unreviewed",
                 why, json.dumps([{"model": name, "ms": ms}]),
                 "Check that the reviewer model is resident and not sharing a GPU with the "
                 "model you picked, or pick a lighter reviewer model in Settings.",
                 now, now, ms, ms))
    except sqlite3.Error:
        return
