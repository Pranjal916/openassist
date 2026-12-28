"""`core.sandbox.runner.ticket.verify`: the runner's half of the signed exec ticket."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.sandbox.runner import ticket as ticket_mod
from tests.security.attacks import attack


@pytest.fixture(autouse=True)
def _forget_nonces_between_tests():
    """The replay guard is process-lifetime state (`core.sandbox.runner.ticket._seen_nonces`), on purpose."""
    ticket_mod._seen_nonces.clear()
    yield
    ticket_mod._seen_nonces.clear()


@pytest.fixture
def keypair(monkeypatch):
    private = Ed25519PrivateKey.generate()
    public_raw = private.public_key().public_bytes_raw()
    monkeypatch.setenv(ticket_mod.PUBLIC_KEY_ENV, base64.b64encode(public_raw).decode())
    return private


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _mint(private, **claims) -> str:
    body = json.dumps(claims).encode()
    sig = private.sign(body)
    return f"{_b64url(body)}.{_b64url(sig)}"


def _claims(**over) -> dict:
    now = time.time() * 1000
    base = {"v": 3, "kind": "shell", "trace_id": "t1", "span_id": "s1", "cwd": "/workspace",
            "command_sha256": hashlib.sha256(b"echo hi").hexdigest(),
            "issued_ms": now, "expires_ms": now + 60_000, "nonce": "n1",
            "runner_boot": ticket_mod.BOOT_ID}
    base.update(over)
    return base


def test_a_ticket_whose_signature_verifies_the_claims_and_binds_this_exact_call(keypair):
    ticket = _mint(keypair, **_claims())
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert got.ok, got.reason
    assert got.nonce == "n1"
    assert got.span_id == "s1"


def test_a_passing_twin_proves_the_refusals_below_test_the_mechanism_and_not_a_fixture(keypair):
    ticket = _mint(keypair, **_claims())
    assert ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1").ok


def test_no_ticket_at_all_is_refused_no_ticket(keypair):
    got = ticket_mod.verify("", command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "no_ticket"


def test_no_public_key_configured_refuses_everything_fail_closed(monkeypatch):
    monkeypatch.delenv(ticket_mod.PUBLIC_KEY_ENV, raising=False)
    private = Ed25519PrivateKey.generate()
    ticket = _mint(private, **_claims())
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "no_public_key"


def test_a_ticket_signed_by_a_different_key_is_refused_bad_signature(keypair):
    impostor = Ed25519PrivateKey.generate()
    ticket = _mint(impostor, **_claims())
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "bad_signature"


def test_a_tampered_body_is_refused_bad_signature(keypair):
    ticket = _mint(keypair, **_claims())
    body_b64, _, sig_b64 = ticket.partition(".")
    tampered_claims = _claims(command_sha256="0" * 64)
    tampered_body = _b64url(json.dumps(tampered_claims).encode())
    got = ticket_mod.verify(f"{tampered_body}.{sig_b64}", command="echo hi",
                            cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "bad_signature"


def test_an_expired_ticket_is_refused_expired(keypair):
    now = time.time() * 1000
    ticket = _mint(keypair, **_claims(issued_ms=now - 120_000, expires_ms=now - 61_000))
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "expired"


def test_a_ticket_just_inside_the_clock_skew_still_verifies(keypair):
    now = time.time() * 1000
    ticket = _mint(keypair, **_claims(expires_ms=now - 1_000))  # expired, within skew
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert got.ok, got.reason


@pytest.mark.parametrize("command, cwd, trace_id, reason", [
    pytest.param("echo bye", "/workspace", "t1", "fingerprint_mismatch", id="another-command"),
    pytest.param("echo hi", "/workspace/elsewhere", "t1", "fingerprint_mismatch", id="another-cwd"),
    pytest.param("echo hi", "/workspace", "somebody-elses-trace", "trace_mismatch", id="another-trace"),
])
def test_a_ticket_presented_for_another_call_is_refused(keypair, command, cwd, trace_id, reason):
    got = ticket_mod.verify(_mint(keypair, **_claims()), command=command, cwd=cwd, trace_id=trace_id)
    assert not got.ok and got.reason == reason


def test_a_ticket_presented_twice_is_replayed_on_the_second_try(keypair):
    ticket = _mint(keypair, **_claims(nonce="n-replay"))
    first = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert first.ok, first.reason
    second = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not second.ok and second.reason == "replayed"


def test_a_ticket_past_expiry_but_inside_skew_is_replayed_on_the_second_try(keypair):
    """A nonce is kept exactly as long as its ticket is accepted (`expires_ms + CLOCK_SKEW_MS`), never only until the ticket's own clock lapses."""
    now = time.time() * 1000
    ticket = _mint(keypair, **_claims(expires_ms=now - 10_000, nonce="n-skew-replay"))
    first = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert first.ok, first.reason
    second = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not second.ok and second.reason == "replayed", second


def test_two_threads_presenting_one_ticket_exactly_one_runs(keypair):
    ticket = _mint(keypair, **_claims(nonce="n-race"))
    results: list[ticket_mod.Verified] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def _present() -> None:
        barrier.wait(timeout=5)
        got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
        with lock:
            results.append(got)

    threads = [threading.Thread(target=_present) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    oks = [r for r in results if r.ok]
    refused = [r for r in results if not r.ok]
    assert len(results) == 2, results
    assert len(oks) == 1, results
    assert len(refused) == 1 and refused[0].reason == "replayed", results


def test_a_ticket_naming_an_unknown_version_is_refused_bad_signature(keypair):
    ticket = _mint(keypair, **_claims(v=4))
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "bad_signature"


@attack("gh-580")
def test_a_v1_ticket_is_refused_bad_signature(keypair):
    """V1 is not merely an unknown version in the abstract."""
    claims = _claims(v=1)
    del claims["runner_boot"], claims["kind"]  # the v1 shape carried neither claim
    ticket = _mint(keypair, **claims)
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "bad_signature"


# ------------------------------------------------------------ the runner's own boot id --

@attack("gh-580")
def test_a_ticket_minted_for_a_boot_the_runner_no_longer_has_is_refused_wrong_boot(
        keypair, monkeypatch):
    """A restart mints a new boot ID, so a ticket signed for the one before it is refused."""
    ticket = _mint(keypair, **_claims(runner_boot="boot-a"))
    monkeypatch.setattr(ticket_mod, "BOOT_ID", "boot-b")
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "wrong_boot"


def test_a_passing_twin_proves_wrong_boot_is_about_the_boot_and_not_the_ticket(
        keypair, monkeypatch):
    """The exact same ticket, presented to the boot it was actually minted for, is accepted once and then refused as an ordinary replay."""
    monkeypatch.setattr(ticket_mod, "BOOT_ID", "boot-a")
    ticket = _mint(keypair, **_claims(runner_boot="boot-a", nonce="n-boot-twin"))
    first = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert first.ok, first.reason
    second = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not second.ok and second.reason == "replayed"


@attack("gh-580")
def test_a_ticket_with_no_runner_boot_at_all_is_refused_wrong_boot(keypair):
    claims = _claims()
    del claims["runner_boot"]
    ticket = _mint(keypair, **claims)
    got = ticket_mod.verify(ticket, command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "wrong_boot"


# ------------------------------------------------------------------ what the ticket is for --

@attack("rt-45")
def test_the_runner_refuses_a_plugin_ticket(keypair):
    """A plugin ticket is not permission to run a command."""
    command = "mcp__gmail-mcp__create_draft\x00work\x00/workspace\x00" + '{"to":"a@example.com"}'
    claims = _claims(kind="plugin", tool="mcp__gmail-mcp__create_draft",
                     command_sha256=hashlib.sha256(command.encode()).hexdigest())
    got = ticket_mod.verify(_mint(keypair, **claims), command=command, cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "wrong_kind"


def test_a_passing_twin_proves_wrong_kind_is_about_the_kind_and_not_the_ticket(keypair):
    """The same command, hash, cwd, trace and boot with the kind a runner takes is accepted."""
    command = "mcp__gmail-mcp__create_draft\x00work\x00/workspace\x00" + '{"to":"a@example.com"}'
    claims = _claims(command_sha256=hashlib.sha256(command.encode()).hexdigest())
    assert ticket_mod.verify(_mint(keypair, **claims), command=command, cwd="/workspace", trace_id="t1").ok


@attack("rt-45")
def test_a_ticket_with_no_kind_is_refused_wrong_kind(keypair):
    """A ticket that names no kind is not a shell ticket: the claim is required, not defaulted."""
    claims = _claims()
    del claims["kind"]
    got = ticket_mod.verify(_mint(keypair, **claims), command="echo hi", cwd="/workspace", trace_id="t1")
    assert not got.ok and got.reason == "wrong_kind"
