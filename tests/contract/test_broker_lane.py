"""The redeem door, against the real binary."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from core.security import gateway_client

pytestmark = pytest.mark.slow

REPO = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    """A port nobody is on, so this never reaches a running gateway."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture()
def brokering_gateway(tmp_path, monkeypatch, gateway_binary):
    """The real binary, built and listening, with /execute switched on, and no pauses."""
    yield from _gateway(tmp_path, monkeypatch, gateway_binary)


def _gateway(tmp_path, monkeypatch, binary):
    """The real binary, built and listening, with /execute switched on."""
    data = tmp_path / "data"
    scratch = data / "scratch" / "run-1"
    scratch.mkdir(parents=True)
    (data / "brains" / "work").mkdir(parents=True)

    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({
        "version": 6,
        "max_live_caller_keys": 64,
        "per_caller_queue_depth": 4,
        "max_subagent_depth": 1,
        "max_subagent_slots": 2, "max_action_len": 16384, "run_grant_ttl_secs": 1200,
        "agent": {},
        "network_tools": ["WebFetch"],
        "irreversible_tools": [],
        "irreversible_bash_patterns": [],
        "audited_bash_patterns": [],
        "allow": ["bash"],
        "deny": ["bash(rm *)"],
        "egress_allowlist": ["api.anthropic.com"],
        "model_provider_hosts": ["api.anthropic.com"],
        "pause_irreversible": False,
        "namespaces": {"work": {}},
    }, indent=2) + "\n", encoding="utf-8")

    token_file = data / "gateway_token"
    token_file.write_text("the-bearer-under-test\n", encoding="utf-8")

    port = _free_port()
    env = {**os.environ,
           "OPENASSIST_DATA_DIR": str(data),
           "OPENASSIST_BRAINS_DIR": str(data / "brains")}
    env.pop("OPENASSIST_POLICY_OVERLAY", None)
    process = subprocess.Popen(
        [str(binary), "-addr", f"127.0.0.1:{port}", "-policy", str(policy),
         "-audit-dir", str(data / "audit"), "-token-file", str(token_file), "-execute"],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    url = f"http://127.0.0.1:{port}"
    _wait_until_answering(process, url)

    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", url)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN_FILE", str(token_file))
    try:
        yield scratch, token_file
    finally:
        process.terminate()
        process.wait(timeout=10)


def _wait_until_answering(process: subprocess.Popen, url: str) -> None:
    """Poll /healthz until it answers, rather than sleeping a guessed interval."""
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"the gateway exited: {process.stdout.read()}")
        try:
            with urllib.request.urlopen(f"{url}/healthz", timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.05)
    raise AssertionError("the gateway never answered /healthz")


def test_a_ticket_nobody_minted_is_refused_in_words_the_client_reads(brokering_gateway):
    """The shim posts `ticket`, `slug`, `method` and `path`, and the server answers `ok` and `error`."""
    _scratch, _token = brokering_gateway

    for slug, method in (("room-secret", "START"), ("post", "GET")):
        ok, why_not = gateway_client.redeem(ticket="never-minted", slug=slug, method=method, path="turn-1")
        assert not ok, f"a ticket nobody minted was redeemed under {slug}"
        assert why_not, "a refused ticket came back with no reason the client could read"
