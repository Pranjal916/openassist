"""The provider lane (`provider:<slug>`): OpenAssist's own loop against a catalog row."""

from __future__ import annotations


import pytest

from core.agent.loop import executors as executors_mod
from core.inference import router as router_mod
from core.inference import routewords as routewords_mod
from core.types import TaskSpec
from tests.doubles import fresh_db

SPEC = TaskSpec(goal="answer this", raw="answer this", target_namespace="work")


def test_a_provider_lane_is_not_in_the_containment_allowlist():
    assert router_mod.provider_adapter("openai") not in router_mod.ON_MACHINE_ADAPTERS
    assert router_mod.ON_MACHINE_ADAPTERS == frozenset(
        {router_mod.provider_adapter("ollama-local")})


def test_a_contained_turn_asks_the_gate_to_refuse_an_off_box_endpoint():
    import asyncio

    from core.inference import model as model_mod

    route = router_mod.route(
        SPEC, policy=router_mod.Policy(provider=("openai", "gpt-4o"), allow_cloud=False))
    assert route.local_only is True
    assert "policy-no-cloud" in route.rules_fired

    seen = {}

    def _refuse(*a, **kw):
        seen.update(kw)
        raise model_mod.ModelUnavailable("openai is off this machine")

    original = model_mod.client_for
    model_mod.client_for = _refuse
    try:
        status, output, _ = asyncio.run(executors_mod.execute_provider(
            None, route, None, None, conn=None))
    finally:
        model_mod.client_for = original
    assert seen.get("contained") is True
    assert status == "refused" and "off this machine" in output


def test_no_pick_runs_the_chat_model_and_nothing_set_refuses():
    chat = router_mod.route(SPEC, policy=router_mod.Policy(
        chat_model=("ollama-local", "qwen2.5:7b-instruct")))
    assert chat.adapter == "provider:ollama-local" and chat.allowed
    assert "chain(ollama-local/qwen2.5:7b-instruct)" in chat.rules_fired

    nothing = router_mod.route(SPEC, policy=router_mod.Policy())
    assert nothing.allowed is False and nothing.adapter == ""
    assert nothing.reason == router_mod.NO_MODEL_REFUSAL
    assert "refuse-no-model" in nothing.rules_fired


def test_a_picked_provider_wins_over_the_chat_model():
    """The turn's pick beats `models.chain`."""
    route = router_mod.route(
        SPEC, policy=router_mod.Policy(provider=("openai", "gpt-4o"),
                                       chat_model=("ollama-local", "qwen2.5:7b-instruct")))
    assert (route.adapter, route.model, route.allowed) == ("provider:openai", "gpt-4o", True)
    assert not any(r.startswith("chain") for r in route.rules_fired)


def test_the_provider_executor_refuses_a_route_that_is_not_one():
    import asyncio

    class _Route:
        adapter = "ollama"
        model = "x"
        caps = None

    status, output, n = asyncio.run(executors_mod.execute_provider(
        None, _Route(), None, None, conn=None))
    assert status == "error" and "not a provider route" in output and n == 0


@pytest.mark.parametrize("refusal", ["unavailable", "not-admitted"])
def test_a_refused_provider_ends_the_turn_and_never_falls_back(refusal):
    import asyncio

    from core.inference import model as model_mod

    built = []

    class _Route:
        adapter = "provider:custom"
        model = "stub-large"
        caps = None
        ns = "work"
        tier = ""
        local_only = False

    # Both arms: `client_for` raises `ModelUnavailable` for a lane that cannot be built, and
    # `admission.NotAdmitted` (not a subclass of it) for an unenrolled key, an unapproved
    # endpoint or an unpriced model on a metered endpoint. Those land in `execute_provider`'s
    # second, generic arm; without them that arm could be deleted with this test still green.
    from core.security import admission as admission_mod

    sentence = "custom has no key enrolled — add one in Settings → Models"

    def _refuse(*a, **kw):
        raise (model_mod.ModelUnavailable(sentence) if refusal == "unavailable"
               else admission_mod.NotAdmitted(sentence))

    original = model_mod.client_for
    model_mod.client_for = _refuse
    try:
        from core.agent import turn as loop_mod
        real_adapter = loop_mod.AgentLoop

        def _spy(*a, **kw):
            built.append(kw.get("model"))
            return real_adapter(*a, **kw)

        loop_mod.AgentLoop = _spy
        try:
            status, output, n = asyncio.run(executors_mod.execute_provider(
                None, _Route(), None, None, conn=None))
        finally:
            loop_mod.AgentLoop = real_adapter
    finally:
        model_mod.client_for = original

    assert status == "refused", (
        f"a provider the gate refused answered anyway with status {status!r}")
    assert "no key enrolled" in output, (
        f"the gate's own refusal was replaced rather than forwarded: {output!r}")
    assert not built, (
        f"a refused provider pick built a loop instead of ending the turn: "
        f"{built!r}")


def test_every_rule_this_lane_mints_has_words():
    for rule in ("provider-explicit", "chain", "refuse-no-model"):
        assert routewords_mod.RULE_WORDS.get(rule), rule
    said = routewords_mod.route_words(("provider-explicit(openai/gpt-4o)",))
    assert said and "provider-explicit" not in said


def test_the_words_and_the_rules_are_two_files_and_one_contract():
    """Every rule id minted in `router.py` has a sentence in `routewords.py`, or this reddens."""
    minted = {r.split("(")[0] for r in _rules_minted()}
    missing = sorted(r for r in minted if r not in routewords_mod.RULE_WORDS)
    assert not missing, f"minted with no sentence: {missing}"


def _rules_minted() -> set[str]:
    """Every rule id a `fired.append(..."""
    import ast
    import pathlib

    tree = ast.parse(pathlib.Path(router_mod.__file__).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "append"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "fired"):
            continue
        for arg in ast.walk(node):
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.add(arg.value)
    # A rule id is `name(detail)` or a bare name; the bare ones are checked against the vocabulary
    # because `fired.append` also carries the odd literal that is a fragment, not an id.
    return {r.split("(")[0] for r in found
            if r and ("(" in r or r in routewords_mod.RULE_WORDS)}


def test_a_metered_lane_needs_a_budget_that_somebody_established(tmp_path, monkeypatch):
    from core.agent.loop import run as run_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    try:
        assert run_mod.budget_remaining(conn) == pytest.approx(5.0), (
            "the shipped ceiling is what makes the lane usable on a fresh install")
        # A ceiling of zero is how somebody turns metered providers off entirely, and it has
        # to read as "nothing left" rather than as "no ceiling".
        from core.settings import store as settings_mod
        settings_mod.set_value(conn, "caps.metered_budget_usd_per_day", 0.0)
        assert run_mod.budget_remaining(conn) == 0.0
    finally:
        conn.close()


def test_the_budget_counts_what_cost_something_and_not_a_list_of_names(tmp_path, monkeypatch):
    """Free local work under any provider name never eats the ceiling meant for billed calls."""
    from core.agent.loop import run as run_mod
    from core.types import now_ms

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    try:
        for span, provider, cost in (("a", "ollama", 0.0), ("b", "custom", 0.0), ("c", "custom", 1.5)):
            conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, provider, cost) VALUES (?,?,?,?,?,?)",
                         ("t", span, now_ms(), "model_call", provider, cost))
        conn.commit()
        assert run_mod.budget_remaining(conn) == pytest.approx(3.5)
    finally:
        conn.close()


def test_a_budget_nobody_can_read_refuses_rather_than_guesses():
    from core.agent.loop import run as run_mod

    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("no database")

    assert run_mod.budget_remaining(_Broken()) is None


def test_a_loopback_provider_is_free_and_an_off_box_one_is_not():
    from core.cost import metering
    from core.inference.model import ChatResult

    def _priced(**kw) -> float:
        result = ChatResult(text="hi", model="qwen2.5:7b-instruct", tokens_in=3127,
                            tokens_out=2, **kw)
        return metering.event_for(result, trace_id="t").cost

    assert _priced(provider="custom", metered=False) == 0.0, (
        "a provider on this machine was billed for a turn that never left it")
    assert _priced(provider="custom", metered=True) > 0.0, (
        "a provider that bills was recorded as free, which is the ledger's one claim broken")
    # `ollama` is decided by NAME: for it the name really does answer the question.
    assert _priced(provider="ollama", metered=False) == 0.0
    assert _priced(provider="claude_code", metered=False) == 0.0


def test_the_lane_reads_the_key_from_the_vault_the_deployment_names(tmp_path, monkeypatch):
    """A key enrolled through the door lands in `OPENASSIST_VAULT_DIR`; `LocalEncryptedStore(data_root=..."""
    from core.security.vault import LocalEncryptedStore

    from hostd.routes import forward

    vault, data = tmp_path / "secrets" / "vault", tmp_path / "data"
    vault.mkdir(parents=True)
    data.mkdir(parents=True)
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(vault))
    monkeypatch.setenv("OPENASSIST_VAULT_KEY_FILE", str(tmp_path / "secrets" / ".vault-key"))
    monkeypatch.setenv("OPENASSIST_VAULT_SALT_FILE", str(tmp_path / "secrets" / ".vault-salt"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(data))

    LocalEncryptedStore().put("providers", "custom", {"key": "sk-the-owners-key"})

    assert (vault / "providers" / "custom.json").exists(), (
        "the key was not written where the deployment says the vault is")
    assert not (data / "vault").exists(), (
        "this test cannot see the defect unless the two directories differ")
    assert forward._key_for("custom") == "sk-the-owners-key", (
        "the lane cannot read a key the owner enrolled, so every cloud provider answers "
        "'needs a key and none is enrolled' to somebody who has just enrolled one")
