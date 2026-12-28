"""What a provider says it can run: the SDK's `models.list`, through hostd's forward route for the slug.
The endpoint is the one hostd admits, so a listing cannot carry the key to an arbitrary host."""

from __future__ import annotations

import functools

from core.clients import hostd as hostd_client
from core.inference import sdk


def list_models(slug: str, *, timeout_s: float = 45.0) -> dict:
    """`{provider, base_url, wire, models}`, `models` keyed by id. Raises `HostdRefused` or
    `HostdUnavailable`."""
    # Deferred: `core.security.admission` and `model` would grow the import cycle at module level.
    from core.inference.model import DIALECTS
    from core.security import admission, hoststore

    try:
        row = admission.provider(slug)
    except admission.NotAdmitted as exc:
        raise hostd_client.HostdRefused(str(exc), status=403) from None
    dialect = DIALECTS.get((row or {}).get("wire"))
    if dialect is None:
        raise hostd_client.HostdRefused(f"{slug!r} is not a provider this build can list models for", status=404)
    answer = sdk.unbilled(functools.partial(dialect.listing, slug=slug), timeout_s=timeout_s)
    try:
        base_url = hoststore.endpoint_for(slug) or row.get("base_url")
    except hoststore.StoreError:
        base_url = row.get("base_url")
    return {"provider": slug, "base_url": base_url, "wire": row["wire"],
            "models": sorted(answer["models"], key=lambda m: m["id"])}
