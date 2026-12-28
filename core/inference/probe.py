"""One real call to prove a provider works: `ProviderClient.chat` with the smallest answerable question.

The call takes the turn path (gate, then SDK through hostd), so a pass proves the product can use the key."""

from __future__ import annotations

from core.clients import hostd as hostd_client
from core.inference import model as model_mod

TIMEOUT_S = 90.0


def probe(slug: str, model: str, *, contained: bool = False, budget_remaining_usd: float | None = None) -> dict:
    """`{model, wire, tokens_in, tokens_out, latency_ms, text, priced}`; `priced` is the gate's verdict
    (`on-machine`, `declared-free` or `book`). Raises `NotAdmitted` or `ModelUnavailable`; a rate limit is
    reported."""
    from core.security.admission import provider as catalog_row

    client = model_mod.client_for(provider=slug, model=model, contained=contained,
                                  budget_remaining_usd=budget_remaining_usd)
    client.wait_budget_s = 0.0
    result = client.chat(hostd_client.PROBE_MESSAGES, model=model, max_tokens=hostd_client.PROBE_MAX_TOKENS,
                         timeout_s=TIMEOUT_S)
    return {"model": result.model, "wire": (catalog_row(slug) or {}).get("wire"), "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out, "latency_ms": result.latency_ms, "text": result.text,
            "priced": "on-machine" if client.on_machine else "book" if client.metered else "declared-free"}
