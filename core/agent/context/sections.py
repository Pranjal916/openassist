"""Tokens by context section: what a model call's prompt was made of, counted with the context budget's own estimate."""
from __future__ import annotations

from core.compaction.domain import units

__all__ = ["tokens_by_section"]


def _tokens(text: str | None) -> int:
    return units.estimate_tokens([{"content": text}]) if text else 0


def tokens_by_section(messages: list[dict], ctx, schemas: int | list[dict] = 0) -> dict[str, int]:
    """`{persona, memory, system, history, results, schemas}` for a call's messages: disjoint parts summing to the request.
    `schemas` is the offered tool list's count, or the list itself."""
    schemas = schemas if isinstance(schemas, int) else units.schema_tokens(schemas)
    system = [m for m in messages if m.get("role") == "system"]
    persona, memory = _tokens(ctx.persona), _tokens(ctx.memory)
    held = units.estimate_tokens(system)
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    calls = [{"content": "", "tool_calls": m["tool_calls"]} for m in messages if m.get("tool_calls")]
    rest = [m for m in messages if m.get("role") not in ("system", "tool")]
    return {"persona": persona, "memory": memory, "system": max(0, held - persona - memory),
            "history": units.estimate_tokens(rest) - units.estimate_tokens(calls),
            "results": units.estimate_tokens(tool_msgs) + units.estimate_tokens(calls), "schemas": schemas}
