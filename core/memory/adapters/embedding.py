"""One embedding pass: the vectors no live claim says any more are dropped first (a forgotten fact keeps no meaning of itself, and that needs no model), then, once the owner's embedder answers, the vectors of any other model or width (the owner switched), then every live claim text the embedder has no vector for gets one.

The loop over `vectors` (the table) and `embedder` (the model, through hostd), in the claims index's own process and database. When it runs (after a write, at the console's start, after the
nightly curation) and how a failure is said belongs to `core.jobs.embed`. A pass for an embedder that is off, down or slow returns why and never raises.
"""

from __future__ import annotations

import sqlite3

from core.inference import embeddings as embeddings_mod
from core.memory.adapters import embedder, vectors
from core.memory.domain import caps as caps_mod
from core.memory.domain.shapes import Embedded

__all__ = ["BATCH", "coverage", "run"]

#: Claim texts in one embedding request: a failed request costs one batch, and a first pass over a large folder keeps its progress as it goes.
BATCH = 32


def run(conn: sqlite3.Connection, *, restart: bool = False) -> Embedded:
    """One pass; `restart` drops every vector first, so the whole set is made again (`memory reindex --force`)."""
    vectors.prune(conn)                                  # needs no model and no extension: a forgotten claim keeps no vector, whatever the embedder is doing
    planned = embedder.plan()
    if planned is None:
        return Embedded(why=f"memory is searched by keyword alone: {embedder.refusal()}", off=embedder.switched_off())
    if reason := vectors.availability(conn):
        return Embedded(why=f"memory is searched by keyword alone: {reason}")
    try:
        dim = embedder.probe(planned.model, planned.dim)
    except embedder.EmbedderUnavailable as exc:
        return Embedded(why=f"memory is searched by keyword alone: {exc}")
    if restart:
        vectors.clear(conn)
    vectors.keep_only(conn, model=planned.model, dim=dim)      # only now that the new embedder answers: a typo or a stopped Ollama at the switch costs the old set nothing
    done = 0
    while todo := vectors.missing(conn, model=planned.model, dim=dim, limit=BATCH):
        try:
            made = embedder.embed([text for _, text in todo], model=planned.model, dim=dim, query=False)
            vectors.put(conn, zip((key for key, _ in todo), made, strict=True), model=planned.model, dim=dim)
        except (embedder.EmbedderUnavailable, ValueError) as exc:
            return Embedded(done, f"memory is searched by keyword alone for {len(todo)} claims or more: {exc}")
        done += len(todo)
    return Embedded(done)


def coverage(conn: sqlite3.Connection) -> tuple[int, int]:
    """`(live claim texts with a vector, live claim texts)` for the owner's embedder at the width it keeps (`embed_dim`, or narrower when the model is): what the Models page shows. A struck claim needs none."""
    chosen = embeddings_mod.chosen()
    at_most = caps_mod.caps()["embed_dim"]
    return vectors.coverage(conn, model=chosen.model, dim=vectors.stored_dim(conn, chosen.model, at_most) or at_most)
