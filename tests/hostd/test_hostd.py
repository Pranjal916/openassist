"""The credential boundary — DESIGN.md's credential-boundary section and its securing-the-boundary subsection.

This file is the reason the boundary is a boundary rather than a diagram. `hostd` is the one
process that holds a credential, and anything reaching its port can spend on the owner's
keys. Every control that makes that acceptable is asserted here, and none of them requires a
credential or a network to test.

**MOST OF THIS FILE WENT WITH THE SEAT, and it is a deletion rather than a gap.** `/v1/run`
spawned a vendor CLI as the owner, in a per-task scratch directory, under an OS sandbox,
with a settings file this host wrote — and about four hundred lines here were the controls
around that one endpoint: what a caller may not smuggle into the settings, which permission
modes may not be asked for, that the scratch root cannot be walked out of, that the sandbox
fails closed. The endpoint is gone, the scratch is gone, the sandbox is gone, and a test of
a control on a mechanism nothing runs is worse than no test: it is a green light over an
empty room. What survives is what still has a subject — where this port may listen, that it
refuses to start without a bearer, and that health answers.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hostd.server import MissingToken, NonLoopbackBind, create_app, resolve_bind, resolve_token


pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

TOKEN = "test-token-not-a-real-secret"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return TestClient(create_app(token=TOKEN))


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ bind + token


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_binds_are_fine(host):
    assert resolve_bind(host) == host


@pytest.mark.parametrize("host", ["0.0.0.0", "10.123.0.20", "10.0.0.5"])
def test_it_refuses_to_expose_the_credential_port(host):
    """A config default that quietly exposes the credential port to the LAN is exactly the
    failure this design was chosen to avoid."""
    with pytest.raises(NonLoopbackBind):
        resolve_bind(host)


def test_the_override_exists_but_must_be_deliberate(monkeypatch):
    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_HOSTD", "1")
    assert resolve_bind("100.64.1.2") == "100.64.1.2"


def test_the_override_does_not_cover_a_wildcard_on_a_host(monkeypatch):
    """`OPENASSIST_BIND_ADDR=0.0.0.0` with the override set is the plausible shortcut on the day
    a tailnet address changes, and it bound this port to every interface the machine has.

    A named interface is a decision about WHICH network. A wildcard is the absence of one,
    and no amount of meaning it makes it the tailnet.

    ON A HOST. In a container the namespace is the decision — see the test below. The marker
    is cleared here rather than assumed absent, because this suite is meant to give the same
    answer wherever it runs and `/.dockerenv` is the one input it cannot clear.
    """
    from core.runtime import in_container

    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    if in_container():
        pytest.skip("this process is in a container, where the wildcard is legitimate")

    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_HOSTD", "1")
    for wildcard in ("0.0.0.0", "::", "[::]", "*"):
        with pytest.raises(NonLoopbackBind, match="wildcard"):
            resolve_bind(wildcard)
    # And the hatch still does what it is for.
    assert resolve_bind("100.64.1.2") == "100.64.1.2"


def test_a_container_may_bind_a_wildcard_because_the_namespace_is_the_decision(monkeypatch):
    """The credential boundary has to be reachable from `web` and `cell`, and in compose the
    only address that is, is the wildcard.

    A container that binds 127.0.0.1 listens inside its own namespace and nothing else can
    reach it — docker DNATs a published port to the container's interface address, not to
    its loopback. So this refusal, kept as it was, would have meant `credentials` starting,
    printing a banner, and answering nobody. The waiver is still required: a marker says
    where the process is, not that anyone meant to publish it.
    """
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_HOSTD", "1")
    for wildcard in ("0.0.0.0", "::"):
        assert resolve_bind(wildcard) == wildcard

    monkeypatch.delenv("OPENASSIST_ALLOW_REMOTE_HOSTD", raising=False)
    with pytest.raises(NonLoopbackBind, match="wildcard"):
        resolve_bind("0.0.0.0")


def test_the_banner_reports_the_address_it_resolved(monkeypatch, capsys):
    """The one moment an operator looks at where this port is listening.

    The line was a fixed string: `(loopback only)`, printed whatever `resolve_bind`
    returned. An indicator that does not observe what it reports is this project's most
    expensive recurring defect, and here it was printing the safe answer over the unsafe
    state.
    """
    import hostd.server as server_mod

    started: dict = {}
    monkeypatch.setattr(server_mod, "create_app", lambda: object())
    monkeypatch.setitem(__import__("sys").modules, "uvicorn",
                        type("U", (), {"run": staticmethod(
                            lambda app, host, port, log_level, **_: started.update(host=host))})())
    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_HOSTD", "1")
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "t")

    server_mod.serve(host="100.64.1.2", port=1)
    out = capsys.readouterr().out
    assert "100.64.1.2" in out
    assert "loopback only" not in out, "the banner claims loopback over a tailnet bind"
    assert "REACHABLE OFF THIS MACHINE" in out

    server_mod.serve(host="127.0.0.1", port=1)
    assert "loopback only" in capsys.readouterr().out


def test_no_token_means_no_service(monkeypatch):
    monkeypatch.delenv("OPENASSIST_HOST_ADAPTER_TOKEN", raising=False)
    with pytest.raises(MissingToken):
        resolve_token()
    with pytest.raises(MissingToken):
        create_app()


def test_the_env_example_placeholder_is_refused_rather_than_started(monkeypatch):
    """`.env.example` ships `OPENASSIST_HOST_ADAPTER_TOKEN=change-me-before-first-run` as an
    active default, not a comment — an install that never edited it has a real, working
    bearer that every other copy of this repo also has. The refusal names the variable and
    the fix, the same shape as the empty-token refusal above."""
    from hostd.server import PLACEHOLDER_TOKENS

    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "change-me-before-first-run")
    with pytest.raises(MissingToken, match="OPENASSIST_HOST_ADAPTER_TOKEN") as caught:
        resolve_token()
    assert "mint-secrets.sh" in str(caught.value)
    with pytest.raises(MissingToken):
        create_app()
    # THE ARGUMENT FORM TOO — `resolve_token` is called with an explicit value wherever a
    # caller already has one, and a placeholder handed in directly must refuse the same way
    # a placeholder read from the environment does.
    assert "change-me-before-first-run" in PLACEHOLDER_TOKENS
    with pytest.raises(MissingToken):
        resolve_token("change-me-before-first-run")


@pytest.mark.parametrize("variant", [
    " change-me-before-first-run",       # leading space (stray key in env file)
    "change-me-before-first-run ",       # trailing space
    "change-me-before-first-run\n",      # trailing newline some env-file writers leave
    "change-me-before-first-run\t",      # trailing tab
    '"change-me-before-first-run"',      # quotes compose's env_file parsing can leave in
    "'change-me-before-first-run'",      # single quotes
    "Change-Me-Before-First-Run",        # case variant
    "CHANGE-ME-BEFORE-FIRST-RUN",
])
def test_a_whitespace_case_or_quote_variant_of_the_placeholder_is_refused_too(
        monkeypatch, variant):
    """ADVERSARIAL FINDING: `PLACEHOLDER_TOKENS` was an exact-string frozenset with no
    normalisation, so a trailing newline, a stray quote `compose`'s own `env_file:` parsing
    can leave in, or a re-typed-in-caps copy of the shipped example value all sailed through
    `resolve_token` as though each were a real secret. Every one of these is the same
    placeholder wearing different packaging and must be refused the same way the exact
    spelling already was.
    """
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", variant)
    with pytest.raises(MissingToken, match="OPENASSIST_HOST_ADAPTER_TOKEN"):
        resolve_token()


@pytest.mark.parametrize("empty_after_stripping", ["", "   ", "\n\t", '""', "''", '  "  "  '])
def test_a_token_that_is_empty_once_normalised_is_refused(monkeypatch, empty_after_stripping):
    """Whitespace or a quote pair with nothing inside is not a secret with unusual
    formatting — it is no value at all, and gets the same refusal an unset variable does."""
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", empty_after_stripping)
    with pytest.raises(MissingToken, match="OPENASSIST_HOST_ADAPTER_TOKEN"):
        resolve_token()


def test_a_real_token_that_merely_contains_the_word_change_survives(monkeypatch):
    """The normalisation must not become a substring search: a genuine secret is refused
    only for being EXACTLY the placeholder once unwrapped, never for resembling it."""
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN",
                       "change-me-before-first-run-is-a-substring-of-this-real-token")
    assert resolve_token() == "change-me-before-first-run-is-a-substring-of-this-real-token"


def test_every_env_example_placeholder_is_on_the_refusal_list():
    """The safety net: a new `..._TOKEN=change-me-...` line added to `.env.example` later
    must be wired into `PLACEHOLDER_TOKENS` or this goes red, rather than shipping a second
    unguarded default nobody thought to check.
    """
    from hostd.server import PLACEHOLDER_TOKENS

    example = (Path(__file__).resolve().parents[2] / ".env.example").read_text(
        encoding="utf-8")
    found = re.findall(r"(?m)^[A-Z_]+=(\S*change-me\S*)\s*$", example)
    assert found, "the fixture this test pins against (OPENASSIST_HOST_ADAPTER_TOKEN) is gone"
    for value in found:
        assert value in PLACEHOLDER_TOKENS, (
            f"{value!r} is a live default in .env.example and is not refused at startup")


def test_a_wrong_token_is_a_401(client, monkeypatch):
    # THE SENTINEL ANSWERS AND SAYS NO: a pass it cannot be asked about is the 503 of `test_guard_down.py`, not this.
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (False, "", "", "", None))
    assert client.get("/v1/providers", headers=auth("wrong")).status_code == 401
    assert client.get("/v1/providers").status_code == 401
    assert client.get("/v1/providers", headers=auth("")).status_code == 401


@pytest.mark.parametrize("path", ["/v1/run", "/v1/cancel", "/v1/transcribe", "/v1/speak",
                                  "/v1/notify"])
def test_the_lane_that_ran_a_cli_on_this_mac_is_not_mounted(client, path):
    """404, not 501. A 501 says "this endpoint exists and this build cannot serve it", which
    was the right answer while the lane was an optional install; it is the wrong answer for
    an endpoint the product no longer has. The caller is looking for a route that is gone.
    """
    assert client.post(path, json={}, headers=auth()).status_code == 404
