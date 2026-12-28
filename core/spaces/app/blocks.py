"""What `GET /api/v1/spaces/{name}/blocks` says: a space's blocks and its watch rules with each rule's state
now.

State is worked out at the read (`core.plugins.ports.Reads.standing`), not from the last run: a rule whose
tool is not a read at Allow is `off` with its reason and shows no data. Otherwise `ready`, `stale` (failed,
last good data shown), `failed` (no data) or `waiting`. A failed or stale rule carries `why`
(`core.spaces.domain.failure`); `says` is a record, not for the owner. `at` is when data was read, `tried`
when the latest run ended.

A block has one source: a rule (`from`, drawn from `watch`), a data feed (`feeds[<block id>]`), a file feed, a
wait, or a linked app. Missing keys are absent, never empty. `missing` names uninstalled plugins a rule reads.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from core.plugins.ports import Reads
from core.spaces.domain.failure import reason, why
from core.spaces.domain.manifest import DATA_FEEDS, Block, Watch
from core.spaces.app.watch import retry_at_ms
from core.spaces.ports import Feeds, Installed, Result, Results

__all__ = ["view"]

WAITING = "It has not been read yet. The first read comes within a minute of the rule being on."


def _reason(error: str) -> dict[str, str]:
    """`reason` beside `why`, on a rule whose room would not start and says so in the broker's words; no key for any other."""
    found = reason(error)
    return {"reason": found} if found else {}


def _rule(rule: Watch, last: Result | None, reads: Reads) -> dict[str, Any]:
    body: dict[str, Any] = {"id": rule.id, "plugin": rule.plugin, "tool": rule.tool, "every": rule.every,
                            "state": "off", "says": "", "at": None, "tried": None, "data": None}
    now = reads.standing(rule.plugin, rule.tool)
    if not now.on:
        return {**body, "says": now.says}
    if last is None:
        return {**body, "state": "waiting", "says": WAITING}
    shown = {**body, "tried": last.at_ms or None}              # a rule the owner had read again has no last try to say (its clock is zero: `Results.rearm`)
    # `retry_at` (epoch ms) is when a failing rule is read next: it waits longer after each failure, and the page says "paused, retrying at HH:MM" in the owner's clock.
    if last.data is None:
        return {**shown, "state": "failed", "says": last.error, "why": why(last.error), **_reason(last.error), "retry_at": retry_at_ms(rule, last)}
    if last.error:
        return {**shown, "state": "stale", "says": last.error, "why": why(last.error), **_reason(last.error), "at": last.read_ms, "data": dict(last.data),
                "retry_at": retry_at_ms(rule, last)}
    return {**shown, "state": "ready", "says": "", "at": last.read_ms, "data": dict(last.data)}


def _block(b: Block) -> dict[str, Any]:
    body: dict[str, Any] = {"id": b.id, "columns": list(b.columns), "today": b.today}
    if b.kind is not None:
        body["kind"] = b.kind.value
    if b.reads:
        body["from"] = b.reads
    if b.feed is not None:
        body["feed"] = b.feed.value
    if b.waits is not None:
        body["waits"] = {"on": b.waits.on, "says": b.waits.says}
    if b.app is not None:
        body["app"] = {"name": b.app.name, "open": b.app.open, "says": b.app.says}
    if b.title:
        body["title"] = b.title
    return body


def view(item: Installed, results: Results, reads: Reads, feeds: Feeds | None = None, installed: Collection[str] | None = None) -> dict[str, Any]:
    """The space's blocks, each naming the source it is drawn from, the state and last result of every rule, the rows of every data feed a block names, and (given the names
    of the installed plugins) which plugins a rule reads that are not among them. `StoreError` if the results cannot be read."""
    space = item.space
    kept = results.of(space.name)
    fed = {}
    for b in space.blocks:
        if feeds is not None and b.feed in DATA_FEEDS and b.feed is not None:
            got = feeds.read(space, b.feed)
            fed[b.id] = {"state": "ready" if got.rows is not None else "failed", "says": got.says, "note": got.note, "at": got.at_ms, "data": dict(got.rows) if got.rows is not None else None}
    body: dict[str, Any] = {"name": space.name, "blocks": [_block(b) for b in space.blocks], "watch": [_rule(w, kept.get(w.id), reads) for w in space.watch]}
    missing = sorted({w.plugin for w in space.watch} - set(installed)) if installed is not None else []
    return {**body, **({"feeds": fed} if fed else {}), **({"missing": missing} if missing else {})}
