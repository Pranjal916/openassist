"""Event rows as an OTLP/JSON trace export: a pure mapper, no socket and no SDK.

`genai.attributes` already names the columns; this adds the wire shape and what a collector needs that a row
lacks. Ids: `events.span_id` repeats within a run and a tool's id is not hex, so a span's id is `events.id`
and the raw ids ride as attributes. Time: `ts` is the call's end (`core/runs/record.py`), so start is `ts -
latency_ms`; `genai.span_of` reads it the other way and must not be reused here. Root: one `invoke_workflow`
span per run, parent of its rows.

Allowlisted, never denylisted: a new `events` column reaches a collector only when written in here. No text a
person or tool wrote leaves: not `input_summary`, a tool's input or output, `runs.task` or `runs.output`.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from core.obs import genai
from core.util.fingerprint import sha256_hex

__all__ = ["export_request", "span_id_of", "trace_id_of"]

_NS = 1_000_000
_ERROR = 2


def trace_id_of(raw: str) -> str:
    """32 hex digits from a run's trace id, which is a uuid today but is not promised to be."""
    return sha256_hex(raw)[:32]


def span_id_of(event_id: int) -> str:
    """16 hex digits from `events.id`, which never repeats."""
    return f"{event_id:016x}"


def _root_id(trace: str) -> str:
    return sha256_hex(f"root:{trace}")[:16]


def _value(v: Any) -> dict[str, Any]:
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def _attrs(bag: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"key": k, "value": _value(v)} for k, v in bag.items() if v is not None and v != ""]


def _span(name: str, trace: str, span: str, parent: str | None, start_ms: int, end_ms: int,
          bag: Mapping[str, Any], failed: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "traceId": trace_id_of(trace), "spanId": span, "name": name, "kind": 1,
        "startTimeUnixNano": str(start_ms * _NS), "endTimeUnixNano": str(end_ms * _NS),
        "attributes": _attrs(bag), "status": {"code": _ERROR if failed else 0}}
    if parent:
        out["parentSpanId"] = parent
    return out


def _event_span(row: Mapping[str, Any]) -> dict[str, Any]:
    trace = row["trace_id"]
    end = int(row["ts"])
    bag = genai.attributes(dict(row))
    bag.update({
        f"{genai.OPENASSIST_PREFIX}.trace_id": trace,
        f"{genai.OPENASSIST_PREFIX}.span_id": row["span_id"],
        f"{genai.OPENASSIST_PREFIX}.parent_span_id": row["parent_id"],
        f"{genai.OPENASSIST_PREFIX}.event_id": int(row["id"]),
        f"{genai.OPENASSIST_PREFIX}.overhead": bool(row["overhead"]),
        f"{genai.OPENASSIST_PREFIX}.purpose": row["purpose"]})
    return _span(genai.otel_name(str(row["kind"] or ""), row["tool"] or row["model"]), trace,
                 span_id_of(int(row["id"])), _root_id(trace),
                 end - int(row["latency_ms"] or 0), end, bag,
                 str(row["status"] or "").startswith("error"))


def _root_span(trace: str, run: Mapping[str, Any] | None, seen_end: int) -> dict[str, Any]:
    run = run or {}
    start = run.get("started_ts")
    bag = {f"{genai.OPENASSIST_PREFIX}.trace_id": trace,
           f"{genai.OPENASSIST_PREFIX}.status": run.get("status"),
           f"{genai.OPENASSIST_PREFIX}.tier": run.get("tier"),
           f"{genai.OPENASSIST_PREFIX}.namespace": run.get("ns"),
           "gen_ai.operation.name": genai.OPERATIONS["run"]}
    status = str(run.get("status") or "")
    return _span(genai.otel_name("run"), trace, _root_id(trace), None,
                 int(start if start is not None else seen_end),
                 int(run.get("ended_ts") or seen_end), bag, status == "error")


def export_request(events: Iterable[Mapping[str, Any]], runs: Mapping[str, Mapping[str, Any]],
                   roots: Iterable[str]) -> dict[str, Any]:
    """One `ExportTraceServiceRequest` body. `runs` maps trace id to its `runs` row; a root
    span goes out for each trace in `roots` (the caller says which, so a run is rooted once)."""
    rows = list(events)
    last: dict[str, int] = {}
    for r in rows:
        last[r["trace_id"]] = max(last.get(r["trace_id"], 0), int(r["ts"]))
    spans = [_root_span(t, runs.get(t), last.get(t, 0)) for t in roots if t in last]
    spans += [_event_span(r) for r in rows]
    return {"resourceSpans": [{
        "resource": {"attributes": _attrs({"service.name": "openassist"})},
        "scopeSpans": [{"scope": {"name": "openassist.obs.otlp"}, "spans": spans}]}]}
