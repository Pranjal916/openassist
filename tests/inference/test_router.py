"""The router: the turn's pick, else `models.chain`, else a refusal (invariant 6)."""

from __future__ import annotations


from core.inference.router import (NO_MODEL_REFUSAL, Policy, explain,
                              route)
from core.types import (Capabilities, Caps, TaskSpec)

CHAT = ("custom", "gemini-3.6-flash")


def spec(**kw) -> TaskSpec:
    return TaskSpec(goal=kw.pop("goal", "do the thing"), raw="raw", **kw)


def test_a_pick_beats_the_chat_model_and_is_shown():
    """The turn's pick answers instead of the chat model, and the reason names it."""
    decision = route(spec(), policy=Policy(provider=("ollama-local", "qwen2.5:7b"), chat_model=CHAT))
    assert decision.adapter == "provider:ollama-local" and decision.model == "qwen2.5:7b"
    assert "provider-explicit(ollama-local/qwen2.5:7b)" in decision.rules_fired
    assert "qwen2.5:7b" in decision.reason


def test_nothing_else_picks():
    """With nobody picking, the chat model answers whatever the machine could run."""
    decision = route(spec(), Capabilities(ram_gb=64.0), policy=Policy(chat_model=CHAT))
    assert (decision.adapter, decision.model) == ("provider:custom", "gemini-3.6-flash")
    assert decision.chain == ("custom/gemini-3.6-flash",)


def test_explicit_namespace_beats_the_compiled_guess():
    """A namespace the caller named wins over the one guessed from the goal."""
    decision = route(spec(target_namespace="work"), ns_override="health", policy=Policy(chat_model=CHAT))
    assert decision.ns == "health"
    assert "ns-explicit(health)" in decision.rules_fired


def test_no_chat_model_is_a_refusal_naming_the_screen():
    decision = route(spec(), policy=Policy())
    assert not decision.allowed and decision.model is None
    assert decision.reason == NO_MODEL_REFUSAL
    assert "Settings → Models" in decision.reason
    assert "refuse-no-model" in decision.rules_fired


def test_a_pinned_run_is_marked_contained_for_the_gate():
    """`allow_cloud=False` picks no other model; it marks the route and the gate refuses off-box endpoints."""
    decision = route(spec(), policy=Policy(chat_model=CHAT, allow_cloud=False))
    assert decision.local_only and decision.model == "gemini-3.6-flash"
    assert "policy-no-cloud" in decision.rules_fired


def test_caps_ride_the_route():
    caps = Caps(max_tokens=10, max_tool_calls=2, max_wall_clock_s=5.0)
    decision = route(spec(), caps=caps, policy=Policy(chat_model=CHAT))
    assert decision.caps == caps
    assert "gemini-3.6-flash" in explain(decision)


def test_every_rule_id_has_words():
    """A rule minted without a words entry is a codename leaking into a conversation."""
    import re
    from pathlib import Path

    from core.inference.router import RULE_WORDS, route_words

    source = (Path(__file__).parent.parent.parent / "core" / "inference" / "router.py").read_text()
    body = source[:source.index("RULE_WORDS")]
    minted = set(re.findall(r'fired\.append\(f?"([a-zA-Z][\w-]*)', body))
    assert minted, "the extraction sees no rules — the pin has gone vacuous"
    missing = minted - set(RULE_WORDS)
    assert not missing, f"rules with no words: {sorted(missing)}"
    line = route_words(("chain(custom/gemini-3.6-flash → custom/gpt-oss-120b)", "mystery"))
    assert "the chain you set — custom/gemini-3.6-flash → custom/gpt-oss-120b" in line
    assert "mystery" in line, "an unknown rule must stay visible, never vanish"


def test_the_router_does_not_import_the_subscription_runner():
    """Read as SOURCE: an import edge already followed is invisible to `sys.modules`."""
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[2] / "core" / "inference" / "router.py")
                     .read_text(encoding="utf-8"))
    offenders = [node.lineno for node in ast.walk(tree)
                 if isinstance(node, ast.ImportFrom)
                 and (node.module or "") in ("core.inference.model", "core.inference.rows")]
    assert not offenders, f"the router reaches into the model seam: {offenders}"
