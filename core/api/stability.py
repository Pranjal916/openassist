"""What the HTTP API promises to keep: one reviewed list, not a decorator per route.

`tools/gen_openapi.py` stamps `x-stability` on every operation of `contracts/openapi.json` from this
file: `stable` for a `(method, path)` named in `STABLE`, `experimental` for every other. A stable
operation changes only additively within v1 (a new optional field, never a removed one or a tighter
rule); an experimental one may change in any release. A name here that the API does not serve fails
the generator, so the promise cannot outlive its route.

THE FILE DOES NOT TYPE THESE YET: the OpenAI-compatible bodies are open objects in the schema, so the drift
test cannot see a breaking change to their shape. The promise is held by review and by the compatibility
tests until the routes declare models.
"""
from __future__ import annotations

STABLE: frozenset[tuple[str, str]] = frozenset({
    ("GET", "/v1/models"),
    ("POST", "/v1/chat/completions"),
    ("POST", "/v1/embeddings"),
    ("GET", "/api/v1/health"),
})


def stability(method: str, path: str) -> str:
    """`stable` or `experimental` for one operation; the method in any case."""
    return "stable" if (method.upper(), path) in STABLE else "experimental"
