"""The router: which model answers this turn, and a visible reason (invariant 6).

The turn's pick, else the owner's chain, else a refusal naming Settings → Models. Pure: no DB, network or
clock. Each rule id has words in `routewords.py` (`test_every_rule_id_has_words`)."""

from __future__ import annotations

from dataclasses import dataclass

#: The adapter-name vocabulary and on-machine allowlist live in `core.types`; re-exported for consumers.
from core.types import (
    Capabilities,
    Caps,
    Namespace,
    ON_MACHINE_ADAPTERS,  # noqa: F401
    Route,
    TaskSpec,
    provider_adapter,
    provider_of,
)


def keeps_a_stable_prefix(adapter: str | None) -> bool:
    """Whether this lane keeps its system prompt byte-for-byte across turns (prompt and KV caches need it):
    true for every real provider. `core/agent/context/context` reads it at two sites that must agree."""
    return provider_of(adapter) is not None


#: What a turn with nowhere to go says; it names the screen so the person can act on it.
NO_MODEL_REFUSAL = "no chat model is set — pick one in Settings → Models"


@dataclass(frozen=True)
class Policy:
    """What the caller resolved for this turn: its pick or chain, whether it may leave this machine, and its caps."""

    #: False pins the turn to this machine: `local_only`, and the gate refuses any endpoint off it.
    allow_cloud: bool = True
    default_caps: Caps = Caps()
    #: `(slug, model)` the turn's picker named. Beats `chat_model` for this turn and is shown.
    provider: tuple[str, str] | None = None
    #: A one-member chain, for a caller that names one model. `chain` wins when both are set.
    chat_model: tuple[str, str] | None = None
    #: `models.chain`, in order, as `(slug, model)`. Empty when the owner has not set one.
    chain: tuple[tuple[str, str], ...] = ()
    #: A refusal's words when the owner's own setting empties the chain; "" is the ordinary "no chat model is
    #: set".
    refusal: str = ""


def route(
    spec: TaskSpec,
    capabilities: Capabilities | None = None,
    *,
    ns_override: Namespace | None = None,
    caps: Caps | None = None,
    policy: Policy | None = None,
) -> Route:
    """The turn's pick, else `models.chain`, else a refusal. `capabilities` decides nothing."""
    policy = policy or Policy()
    fired: list[str] = []

    ns: Namespace = ns_override or spec.target_namespace
    if ns_override:
        fired.append(f"ns-explicit({ns_override})")

    local_only = not policy.allow_cloud
    if local_only:
        fired.append("policy-no-cloud")

    resolved = policy.default_caps if caps is None else caps
    if policy.provider is not None:
        slug, model = policy.provider
        fired.append(f"provider-explicit({slug}/{model})")
        reason = f"you picked {model} on {slug}"
    members = tuple(policy.chain) or ((policy.chat_model,) if policy.chat_model else ())
    chain: tuple[str, ...] = ()
    if policy.provider is None and members:
        slug, model = members[0]
        chain = tuple(f"{s}/{m}" for s, m in members)
        fired.append(f"chain({' → '.join(chain)})")
        reason = (f"the chain in Settings → Models: {', then '.join(m for _, m in members)}"
                  if len(members) > 1 else f"{model} on {slug}, the chain in Settings → Models")
    elif policy.provider is None:
        fired.append("refuse-kept-here" if policy.refusal else "refuse-no-model")
        return Route(adapter="", ns=ns, caps=resolved, model=None,
                     local_only=local_only, allowed=False, rules_fired=tuple(fired),
                     reason=policy.refusal or NO_MODEL_REFUSAL)
    return Route(adapter=provider_adapter(slug), ns=ns, caps=resolved, model=model,
                 local_only=local_only, allowed=True, rules_fired=tuple(fired),
                 reason=reason, chain=chain)


# The rule vocabulary and its renderers live in `routewords.py`, re-exported for callers of this module.
from core.inference.routewords import (                            # noqa: E402,F401
    RULE_WORDS,
    explain,
    route_words,
    rule_name,
)
