"""What crossed the walls, as the Overview reads it: the rooms' smokescreen rows and hostd's forward record, joined to the spans they belong to.

Two witnesses, each a window of the day the route hands in (`core.api.v1.overview_sources` keeps them for a moment): the rooms broker's `GET /v1/egress?since_ms=`, one row for each connection a plugin
room made through its own smokescreen, each on the trace and span of the call whose window held its opening; and hostd's `GET /v1/forwards?since_ms=`, one row for each model call it forwarded, with
smokescreen's answer to the CONNECT. Either is `None` when it could not be asked, and every answer here is then "not known", never "nothing".

A tool call's `crossed` is a list (empty when the room was seen and nothing crossed) or `None`: not a plugin call, not one the sentinel allowed and the broker ran, no witness, a call older than the window, or one
that began before the oldest row of a window that was cut. A model call's `key` is `core.security.keyproof.proof`'s row (`None` is "not proven": unread, cut for a call that began before the oldest row of a cut window, a duplicate label, a failed or still pending
forward). Neither widens what the rows say: a refused connection is a row, a tunnel that failed (DNS, dial) is a row with its `error`, and bytes the proxy never counted are `None`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypeVar
from urllib.parse import urlsplit

from core.security import keyproof

__all__ = ["WALL_MARKS_DAY", "Walls", "latest"]

#: The marks each wall keeps for the day when nothing is live: the newest five, and the day's newest refusal even when it is older than those. `frontend/src/surfaces/overview/scale.ts`'s
#: `WALL_MARKS` is the same number, held equal by a contract test.
WALL_MARKS_DAY = 5
#: A plugin tool call is `mcp__<plugin>__<tool>`: every other call (`built-in`, `edge`) leaves through no room.
_NOT_A_ROOM = ("built-in", "edge")
_CONNECTION = "conn"
T = TypeVar("T")


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def bare(host: str) -> str:
    """The name a proxy line asked for without its port: `gmail.googleapis.com:443` is `gmail.googleapis.com`, `[::1]:443` is `[::1]`."""
    name, _, port = host.rpartition(":")
    return name if name and port.isdigit() and not (name.count(":") and not name.endswith("]")) else host


def latest(items: Sequence[T], *, refused: Any, at: Any, count: int = WALL_MARKS_DAY) -> list[T]:
    """The newest `count` of `items` (oldest first) and, when none of them is a refusal, the newest refusal there is in place of the oldest of them: a day's red mark is never pushed off the wall by
    quiet ones after it."""
    ordered = sorted(items, key=at)
    newest = ordered[-count:]
    if count and not any(refused(item) for item in newest) and (bad := next((item for item in reversed(ordered) if refused(item)), None)) is not None:
        newest = sorted([*newest[1:], bad], key=at)
    return newest


class Walls:
    """The two windows, read once for one answer. `egress` and `forwards` are the routes' bodies (`None`: not asked or not answered); `since` is the start of the window both were asked for."""

    def __init__(self, egress: Mapping[str, Any] | None, forwards: Mapping[str, Any] | None, *, since: int) -> None:
        self.since = since
        self.egress_read, self.forwards_read = egress is not None, forwards is not None
        rooms = [room for room in (egress or {}).get("rooms") or () if isinstance(room, dict)]
        self._plugin = {str(room.get("room")): str(room.get("plugin") or "") for room in rooms}
        self._rooms = rooms
        self.egress_cut = bool((egress or {}).get("truncated"))
        self._rows = [row for row in (egress or {}).get("rows") or () if isinstance(row, dict) and row.get("kind") == _CONNECTION
                      and isinstance(row.get("host"), str) and _int(row.get("opened_ms")) is not None]
        self._oldest = min((row["opened_ms"] for row in self._rows), default=None)
        self._by_call: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in self._rows:
            call = row.get("call")
            if isinstance(call, dict) and isinstance(call.get("trace"), str) and isinstance(call.get("span"), str):
                self._by_call.setdefault((call["trace"], call["span"]), []).append(self.crossed_row(row))
        self.forwards_cut = bool((forwards or {}).get("truncated", True))
        self._forwards = [row for row in (forwards or {}).get("forwards") or () if isinstance(row, Mapping)]
        #: A cut window keeps its newest rows, so the rows it lost are older than its oldest: a call that began after that has all of its own.
        self._oldest_forward = min((row["ts_ms"] for row in self._forwards if _int(row.get("ts_ms")) is not None), default=None)
        self._by_span: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
        for row in self._forwards:
            self._by_span.setdefault((row.get("trace"), row.get("span")), []).append(row)

    @staticmethod
    def crossed_row(row: Mapping[str, Any]) -> dict[str, Any]:
        """One connection as a span says it: where, whether the proxy let it, why (its own words), what it counted each way (`None`: not known), when it opened and closed (`None`: still open or never
        said) and whether it outlived its call. `error` is what failed after the proxy let it (a DNS or dial failure: nothing crossed), empty when nothing did."""
        return {"host": bare(row["host"]), "allowed": row.get("allowed") is True, "reason": str(row.get("reason") or ""), "error": str(row.get("error") or ""),
                "bytes_in": _int(row.get("bytes_in")), "bytes_out": _int(row.get("bytes_out")), "opened_ms": row["opened_ms"], "closed_ms": _int(row.get("closed_ms")),
                "outlived": row.get("outlived_call") is True}

    def _crossing(self, row: Mapping[str, Any]) -> dict[str, Any]:
        call = row.get("call") if isinstance(row.get("call"), dict) else {}
        return {**self.crossed_row(row), "room": str(row.get("room") or ""), "plugin": self._plugin.get(str(row.get("room")), "") or None,
                "trace_id": call.get("trace"), "span_id": call.get("span"), "tool": call.get("tool")}

    def crossed(self, span: Mapping[str, Any]) -> list[dict[str, Any]] | None:
        if (not self.egress_read or span["kind"] != "tool_call" or span["origin"] in _NOT_A_ROOM or span["verdict"] != "allowed" or span["not_run"]
                or not span["trace_id"] or not span["span_id"]):
            return None
        began = span["ts"] - span["latency_ms"]
        if began < self.since or (self.egress_cut and (self._oldest is None or began <= self._oldest)):
            return None
        return list(self._by_call.get((span["trace_id"], span["span_id"]), ()))

    def key(self, span: Mapping[str, Any]) -> dict[str, Any] | None:
        if not self.forwards_read or span["kind"] != "model_call" or not span["provider"] or not span["span_id"]:
            return None
        began = span["ts"] - span["latency_ms"]
        cut = self.forwards_cut and (self._oldest_forward is None or began <= self._oldest_forward)      # a twin of the label would sit beside its own row, in time
        asked = {"forwards": self._by_span.get((span["trace_id"], span["span_id"]), []), "truncated": cut}
        row = keyproof.proof(asked, trace=span["trace_id"], span=span["span_id"], slug=span["provider"])
        return None if row is None else {"gate": row.get("gate"), "status": str(row.get("status")), "head_ms": row.get("head_ms"), "end_ms": row.get("end_ms")}

    def unwitnessed(self) -> list[dict[str, Any]]:
        """The rooms whose proxy log has a stretch nobody saw (a `gap` row: unreadable lines, a rotated log, a row cap), and how many lines of it could not be read: what crossed in them is not all here."""
        return [{"room": str(room.get("room")), "plugin": str(room.get("plugin") or ""), "unreadable": _int(room.get("unreadable")) or 0} for room in self._rooms if room.get("gap") is True]

    def between_calls(self) -> list[dict[str, Any]]:
        """Connections a room opened while no call of it was running, which belong to no span."""
        return [self._crossing(row) for row in self._rows if row.get("call") is None]

    def smokescreen_marks(self) -> list[dict[str, Any]]:
        return latest([self._crossing(row) for row in self._rows], refused=lambda mark: not mark["allowed"], at=lambda mark: mark["opened_ms"])

    def reached(self, audit: Sequence[Mapping[str, Any]], *, audit_partial: bool) -> tuple[list[dict[str, Any]], bool]:
        """What the day's evidence says was reached, one row each of a room's host, a host the edge fetched and a provider hostd put a key on: `via` and `name` say which. A room's row is an allowed
        tunnel that did not fail, counted and summed from the proxy's own rows; the edge's is a call the gateway performed itself (`broker-fetched`), whose bytes nobody counts; a provider's is a forward
        with a 2xx answer on a generation route through the proxy's slot (`gate` 200), which an on-machine endpoint never makes. The second answer says the evidence is not all here (a window cut or
        unread, the gateway's lines cut): the counts are of what was seen."""
        rooms: dict[tuple[str, str], dict[str, Any]] = {}
        for row in self._rows:
            if row.get("allowed") is True and not row.get("error"):
                found = rooms.setdefault((self._plugin.get(str(row.get("room")), ""), bare(row["host"])), {"calls": 0, "in": [], "out": []})
                found["calls"] += 1
                found["in"].append(_int(row.get("bytes_in"))), found["out"].append(_int(row.get("bytes_out")))
        out = [{"host": host, "via": "room", "name": plugin, "calls": found["calls"], "bytes_in": _total(found["in"]), "bytes_out": _total(found["out"])}
               for (plugin, host), found in rooms.items()]
        fetched: dict[str, set[Any]] = {}
        for line in audit:
            host, at = str(line.get("host") or "").strip(), _int(line.get("ts_ms"))
            if line.get("decision") == "executed" and line.get("rule") == "broker-fetched" and host and at is not None and at >= self.since:
                fetched.setdefault(host, set()).add((line.get("trace_id"), line.get("span_id") or line.get("tool_use_id")))
        out += [{"host": host, "via": "edge", "name": "edge", "calls": len(calls), "bytes_in": None, "bytes_out": None} for host, calls in fetched.items()]
        slots: dict[str, int] = {}
        for row in self._forwards:
            if keyproof.is_success(row) and row.get("path") in keyproof.GENERATION and row.get("gate") == 200 and isinstance(row.get("slug"), str):
                slots[row["slug"]] = slots.get(row["slug"], 0) + 1
        out += [{"host": _provider_host(slug), "via": "model", "name": slug, "calls": calls, "bytes_in": None, "bytes_out": None} for slug, calls in slots.items()]
        out.sort(key=lambda row: (-row["calls"], str(row["host"]), row["name"]))
        return out, bool(audit_partial or not self.egress_read or not self.forwards_read or self.egress_cut or self.forwards_cut)


def _total(counts: Sequence[int | None]) -> int | None:
    known = [count for count in counts if count is not None]
    return sum(known) if known else None


def _provider_host(slug: str) -> str | None:
    """The host a catalog provider is called at, `None` for an endpoint the owner names (a `custom` row has no URL of its own)."""
    from core.security import admission
    try:
        url = (admission.provider(slug) or {}).get("base_url")
    except admission.NotAdmitted:
        return None
    try:
        return urlsplit(str(url or "")).hostname
    except ValueError:
        return None
