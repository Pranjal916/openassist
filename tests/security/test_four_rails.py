"""The containment guarantee, after ADR-031: **what leaves this box, and nothing about which brain
asked**.
"""

from __future__ import annotations

import json
import re
import socket
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

from core.inference.router import ON_MACHINE_ADAPTERS, Policy, route
from core.security import rails as policy_mod
from core.types import TaskSpec

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
OLLAMA_PORT = 11434

# The production file IS the pin: the guarantee under test is about the config this box
# actually enforces, not a fixture's idea of it.
_POLICY = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json")
                     .read_text(encoding="utf-8"))


class EgressRecorder:
    """Installs itself over `socket.socket.connect` and records every dial."""

    def __init__(self) -> None:
        self.dials: list[tuple[str, int]] = []
        self._real = socket.socket.connect

    def __enter__(self):
        recorder = self

        def connect(sock, address):  # noqa: ANN001
            if isinstance(address, tuple) and len(address) >= 2:
                recorder.dials.append((str(address[0]), int(address[1])))
            return recorder._real(sock, address)

        socket.socket.connect = connect  # type: ignore[method-assign]
        return self

    def __exit__(self, *exc):
        socket.socket.connect = self._real  # type: ignore[method-assign]
        return False

    @property
    def non_loopback(self) -> list[tuple[str, int]]:
        return [d for d in self.dials if d[0] not in LOOPBACK]

    def loopback_other_than_ollama(self, *allowed_ports: int) -> list[tuple[str, int]]:
        ok = {OLLAMA_PORT, *allowed_ports}
        return [d for d in self.dials if d[0] in LOOPBACK and d[1] not in ok]


#: The chat model as the caller resolves it from the chain's head: the one on this machine.
ON_MACHINE_CHAT = ("ollama-local", "qwen2.5:7b-instruct")


def spec_for(ns: str) -> TaskSpec:
    return TaskSpec(goal="check my numbers", raw="check my numbers", target_namespace=ns)


# ------------------------------------------------------------ the shipped file's rails


def test_the_shipped_rails_are_not_empty():
    """The global lists fail closed, which is the safe direction and the silent one."""
    assert _POLICY["version"] >= 6, "the shipped policy predates ADR-031"
    assert _POLICY.get("allow"), "no global allow list: no tool call can succeed"
    assert _POLICY.get("egress_allowlist"), "no global egress allowlist: nothing can reach out"
    assert _POLICY.get("pause_irreversible") is True, "irreversible actions would not pause"


def test_the_allowlist_says_which_hosts_may_RECEIVE_and_not_only_which_are_reachable():
    providers = _POLICY.get("model_provider_hosts") or []
    assert providers, "no host may receive a payload, so the machine cannot reach its own model"
    allowlist = _POLICY.get("egress_allowlist") or []
    for host in providers:
        assert host in allowlist, (
            f"{host} may receive content but is not reachable at all — two lists "
            f"disagreeing about one host is the state this split exists to end")
    fetch_only = [h for h in allowlist if h not in providers]
    assert fetch_only, (
        "every allowlisted host may receive brain content, which is the flat list again")


def test_no_namespace_block_carries_a_retired_rail():
    # Both spellings of the pause dial; the dial is global, so neither belongs in a namespace.
    retired = {"allow", "deny", "may_leave_box", "shadow_mode", "pause_irreversible",
               "egress_allowlist", "cloud", "skills", "sealed", "sealed_from"}
    for ns, block in _POLICY["namespaces"].items():
        left = retired & set(block)
        assert not left, f"namespace {ns!r} still carries retired rails: {sorted(left)}"


def test_the_egress_allowlist_names_hosts_and_never_a_bare_suffix():
    """The one file-level rail left, and the successor to "a sealed namespace may not allow a shell"."""
    for entry in _POLICY["egress_allowlist"]:
        if entry.startswith("."):
            assert entry.count(".") >= 2, (
                f"{entry!r} is a bare public suffix — it admits every host under it")


def test_python_and_go_read_the_same_global_rails():
    assert set(policy_mod.global_allow()) == set(_POLICY["allow"])
    assert set(policy_mod.egress_allowlist()) == set(_POLICY["egress_allowlist"])
    assert policy_mod.pause_irreversible() is bool(_POLICY["pause_irreversible"])


# ------------------------------------------------ rail: the gateway forks no command


def test_the_component_that_forked_a_command_is_gone_from_the_gateway():
    """And the fork is gone at the other end too."""
    gateway = REPO / "gateway" / "internal"
    assert not (gateway / "sandbox").exists(), "`gateway/internal/sandbox` is back"
    assert not (gateway / "broker" / "shell.go").exists(), (
        "the gateway forks a command again")


# ---------------------------------------------------- rail: the sandbox claim is true

# Retired claims, each measured false, banned as plain substrings: safe only because nothing true says them.
_RETIRED_SANDBOX_PHRASES = (
    "denies the network at the syscall",
    "both bash lanes run under a Seatbelt profile",
    "runs inside the assistant's cell container, not on the owner's machine",
    "it runs in the assistant's own container, guarded",
    "the shell has no network",
    "denies it outright",
    "denies them outright",
    "denied outright",
    "contains a shell on this machine",
    "launches it inside an OS sandbox",
    "launches the server inside an OS sandbox",
)

# Paraphrased overclaims, by regex: each needs the word next to the false claim, so a true
# sentence about something else, or naming this rule's own limit ("one of six"), cannot trip it.
_RETIRED_SANDBOX_PATTERNS = (
    # "the rule[ itself] is the enforcement" — the shell-network overclaim's own words,
    # never true of a rule that matches six names rather than a mechanism.
    re.compile(r"\bthe rule(?: itself)? is the enforcement\b", re.IGNORECASE),
    # "<rule id or 'shell'> ... is the boundary/enforcement" naming shell-network-has-a-tool
    # (or "a shell"/"the shell") as a comprehensive claim, within one clause.
    re.compile(r"shell-network-has-a-tool[^.;]{0,60}\bis the (?:boundary|enforcement)\b",
               re.IGNORECASE),
    # A "network-shaped command" sentence claiming denial in general rather than naming the six tools.
    re.compile(r"network-shaped (?:command|shell command) (?:is|gets|was) "
               r"(?:denied|refused|caught)\b", re.IGNORECASE),
    # A Seatbelt profile described as currently acting; "is gone" is the honest past-tense form.
    re.compile(r"\bthe Seatbelt profile is (?!gone\b)|"
               r"\bthe Seatbelt profile (?:denies|runs|enforces|holds|contains)\b"),
)

# Paths excluded from the sweep, each with the reason it is not a live claim.
_SANDBOX_SWEEP_ALLOWLIST = {
    # This file. The banned phrases below are literal data this test compares AGAINST, not a
    # claim this file makes about the product — sweeping it bans the ban.
    "tests/security/test_four_rails.py": "holds the banned-phrase literals themselves, as test data",
}


def _tracked_files(*suffixes: str) -> list[str]:
    """Every tracked file this checkout has with one of these suffixes, via `git ls-files`."""
    out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True,
                         check=True).stdout
    return [p for p in out.splitlines() if p.endswith(suffixes)]


def test_no_retired_sandbox_phrase_survives_in_a_live_file():
    files = _tracked_files(".md", ".html", ".go", ".py", ".json")
    swept = 0
    for rel in files:
        if rel in _SANDBOX_SWEEP_ALLOWLIST:
            continue
        # Only config/**/*.json is prose-adjacent (a manifest's "caveat", a rule's comment);
        # every other tracked .json is data (lockfiles, fixtures) with nothing to misclaim.
        if rel.endswith(".json") and not rel.startswith("config/"):
            continue
        swept += 1
        text = " ".join((REPO / rel).read_text(encoding="utf-8").split())
        for phrase in _RETIRED_SANDBOX_PHRASES:
            assert phrase not in text, f"{rel} still claims: {phrase!r}"
        for pattern in _RETIRED_SANDBOX_PATTERNS:
            found = pattern.search(text)
            assert not found, f"{rel} still claims: {found.group(0)!r}"
    # ANTI-VACUITY, same reason `test_the_shipped_rails_are_not_empty` exists: a glob that
    # silently matched nothing would make this test always green.
    assert swept > 50, f"the sweep only reached {swept} files — the glob is too narrow"


def test_the_bash_tool_description_states_the_local_enforcement():
    """The schema the model is handed, not a comment beside it."""
    from core.agent.specs import TOOL_SPECS

    spec = next(s for s in TOOL_SPECS if s["function"]["name"] == "bash")
    said = spec["function"]["description"]
    assert "no OS sandbox" in said, said
    assert "cell" in said, said


# ------------------------------------------------------- rail: routing decides nothing out


@pytest.mark.parametrize("ns", ["work", "finance", "a-brain-that-does-not-exist"])
def test_routing_makes_no_network_call_at_all(ns):
    with EgressRecorder() as recorder:
        route(spec_for(ns), policy=Policy(chat_model=ON_MACHINE_CHAT))
        route(spec_for(ns), policy=Policy())
    assert recorder.dials == []


def test_a_job_that_declares_allow_cloud_false_is_pinned_to_this_machine():
    """`allow_cloud` is per job, set in config a person wrote."""
    here = route(spec_for("work"), policy=Policy(allow_cloud=False, chat_model=ON_MACHINE_CHAT))
    assert here.local_only, "a job pinned local reached for the cloud"
    assert here.adapter in ON_MACHINE_ADAPTERS, f"{here.adapter!r} is not on this machine"

    away = route(spec_for("work"), policy=Policy(allow_cloud=False,
                                                 chat_model=("openrouter", "some/model")))
    assert away.local_only, "the pin was dropped because the chat model is off the box"


# ------------------------------------------- rail: the credential port counts as the cloud


def test_the_host_adapter_port_counts_as_cloud_not_as_loopback():
    """The hole the credential boundary opened, closed by name — and untouched by ADR-031, because it was never about a brain."""
    from core.clients.hostd import default_base_url, is_loopback

    assert is_loopback(default_base_url()), "hostd is expected to be loopback-bound"

    recorder = EgressRecorder()
    recorder.dials = [("127.0.0.1", 8787)]  # a task POSTing to the host adapter
    assert recorder.non_loopback == [], "8787 is loopback — which is exactly the trap"
    assert recorder.loopback_other_than_ollama() == [("127.0.0.1", 8787)], (
        "reaching the credential port must be counted as egress, not excused as loopback")


# ------------------------------------------------------ rail: the caller may narrow itself


def test_the_cve_job_declares_the_one_tool_it_uses(db_conn):
    from core.jobs import security as security_mod

    seen: dict = {}

    def spy(**kwargs):                                              # noqa: ANN003
        seen.update(kwargs)
        return security_mod.gateway_client.Decision("deny", "test", "not today")

    db_conn.execute(
        "INSERT INTO artifact_reviews (hash, kind, name, version, ecosystem, verdict, "
        "reviewed_ms, cve_checked_ms) "
        "VALUES ('h', 'dep', 'requests', '2.0.0', 'PyPI', 'clean', 1, NULL)")
    security_mod.recheck_cves(db_conn, authorize=spy)

    assert seen.get("declared_tools") == [security_mod.CVE_TOOL], (
        "the CVE job stopped narrowing itself, and its namespace can no longer do it for "
        f"it — it sent {seen.get('declared_tools')!r}")


def test_the_curation_job_reaches_no_tool_at_all():
    """The one job that asks a model anything asks it for JSON and nothing else."""
    import ast
    import inspect

    from core.memory.app import curate as curate_mod

    tree = ast.parse(inspect.getsource(curate_mod))
    called = {node.func.id if isinstance(node.func, ast.Name) else
              getattr(node.func, "attr", "")
              for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert "authorize" not in called and "execute" not in called, (
        "the curation job grew a tool call; it must pass declared_tools=[] to stay contained")


def test_dead_policy_readers_stay_removed():
    """`network_tools`, `global_deny`, `model_provider_hosts` and `writes_allowed` had zero callers, so they were removed rather than left as readers that look like enforcement points but enforce nothing."""
    dead = ("network_tools", "global_deny", "model_provider_hosts", "writes_allowed")
    for name in dead:
        assert name not in policy_mod.__all__, name
        assert not hasattr(policy_mod, name), name
    attr = re.compile(
        r"\b(?:policy_mod|rails_mod|rails)\."
        r"(network_tools|global_deny|model_provider_hosts|writes_allowed)\b"
    )
    hits = []
    for root in (REPO / "core", REPO / "tests"):
        for path in root.rglob("*.py"):
            if path.name == Path(__file__).name:
                continue
            if attr.search(path.read_text(encoding="utf-8")):
                hits.append(str(path.relative_to(REPO)))
    assert hits == [], hits
