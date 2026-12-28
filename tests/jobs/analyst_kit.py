"""Shared bench for the analyst's tests: a migrated database, the shipped policy, a fake sentinel, a fake ntfy."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import types
from datetime import datetime, timezone
from pathlib import Path

from core.jobs import analyst as analyst_mod
from core.jobs import ntfy as ntfy_mod
from core.jobs.scheduler.job import Job
from core.settings import store as settings_mod

POLICY = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
NOW = int(datetime(2026, 10, 16, 5, 50, tzinfo=timezone.utc).timestamp() * 1000)
HOUR = 3_600_000
TOPIC = "demo-alerts"
JOBS = [Job(box="console", name="mail", task="x", handler="mail", every="day", at="06:05", tz="UTC", connector="gmail",
            catch_up_grace_min=60),
        Job(box="console", name="curate", task="x", handler="curate", every="day", at="03:00", tz="UTC", catch_up_grace_min=60)]


def row(n: int = 0, **kw) -> dict:
    """One sentinel decision as `audit_read` serves it (its allowlisted fields), an hour before `NOW`."""
    base = {"ts_ms": NOW - HOUR + n, "trace_id": f"t{n}", "span_id": f"s{n}", "ns": "memory", "tool": "memory_read",
            "decision": "allow", "rule": "allowed", "principal": "svc:console"}
    return {**base, **kw}


def policy(**analyst) -> dict:
    doc = copy.deepcopy(POLICY)
    doc["analyst"].update(analyst)
    return doc


class Ntfy:
    """A fake sentinel and a fake ntfy: records every ask and every request."""

    def __init__(self, allow=True, fail=False):
        self.asked, self.sent, self.allow, self.fail = [], [], allow, fail

    def authorize(self, **kw):
        self.asked.append(kw)
        return types.SimpleNamespace(allowed=self.allow, rule="tool-not-granted", reason="no")

    def opener(self, request, timeout):
        if self.fail:
            raise ConnectionRefusedError("down")
        self.sent.append(request)
        return contextlib.closing(io.BytesIO(b""))

    def send(self, url, topic, text, **kw):
        return ntfy_mod.post(url, topic, text, opener=self.opener, authorize=self.authorize, **kw)

    def priorities(self) -> list[str]:
        return [r.get_header("Priority") for r in self.sent]


def reader(rows: list[dict]):
    """`audit_read` over `rows`: the day's rows by UTC date of `ts_ms`, each with its `line` in that day."""
    def read(stream, day, trace_id=""):
        mine = [r for r in rows if datetime.fromtimestamp(r["ts_ms"] / 1000, tz=timezone.utc).date().isoformat() == day]
        return {"stream": stream, "day": day, "rows": [{**r, "line": i} for i, r in enumerate(mine, 1)]}
    return read


def model(*findings, text: str | None = None):
    """A `ClientAsker` over a scripted local model that answers `{"findings": [...]}` (or `text`), and
    the scripted client, whose `calls` hold the system and user messages it was sent."""
    from tests.doubles import ReplayClient, scripted_asker
    client = ReplayClient([{"text": json.dumps({"findings": list(findings)}) if text is None else text}])
    client.provider = "ollama-local"
    return scripted_asker(client, model="qwen2.5:14b"), client


def set_topic(conn, topic: str) -> None:
    """The `ntfy.topic` setting as `topic` ('' clears it), written only when it differs."""
    if settings_mod.get(conn, ntfy_mod.TOPIC_KEY) != topic:
        settings_mod.set_value(conn, ntfy_mod.TOPIC_KEY, topic) if topic else settings_mod.clear(conn, ntfy_mod.TOPIC_KEY)
        conn.commit()


def drive(conn, *, decisions=(), breaks=(), vault=(), jobs=None, ntfy=None, topic=TOPIC, doc=None, now=NOW,
          connected=frozenset(), asker=None):
    """One run over the seeded rows. Returns the sentence, that run's findings as dicts and the fake ntfy.
    No `asker` is a machine with no local model: Phase A only."""
    ntfy = ntfy or Ntfy()
    set_topic(conn, topic)
    said = analyst_mod.run(conn, "tr-1", now=now, send=ntfy.send, read=reader(list(decisions)),
                           verify=lambda c: list(breaks), vault=lambda n: list(vault),
                           jobs=JOBS if jobs is None else jobs, policy=doc or policy(), connected=connected,
                           asker=asker)
    found = [dict(r) | {"evidence": json.loads(r["evidence"])} for r in conn.execute(
        "SELECT * FROM analyst_findings WHERE run_id = (SELECT MAX(id) FROM analyst_runs) ORDER BY id")]
    return said, found, ntfy


def by_rule(found: list[dict], rule: str) -> list[dict]:
    return [f for f in found if f["rule"] == rule]
