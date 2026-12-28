"""The waiver that covered more than the sentence above it said — and the exception it needed."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def test_all_three_services_refuse_a_wildcard_bind():
    """One rule, three implementations, and it was written three times and held nowhere."""
    from core import api as api_mod
    from hostd import server as hostd_mod

    assert api_mod.WILDCARD_HOSTS == hostd_mod.WILDCARD_HOSTS, (
        "the two Python services disagree about what a wildcard is, so one of them admits "
        "a spelling the other refuses")
    for spelling in ("0.0.0.0", "::", "[::]", "*", ""):
        assert spelling in api_mod.WILDCARD_HOSTS

    go_source = (REPO / "gateway" / "cmd" / "gateway" / "main.go").read_text()
    assert "isWildcard(host) && !inContainer()" in go_source, (
        "the gateway no longer refuses a wildcard bind outside a container")


def test_the_container_exception_has_one_predicate_and_the_go_side_has_its_twin():
    """Two copies of this rule is how it was wrong the first time."""
    from core import api as api_mod
    from core import runtime as runtime_mod
    from hostd import server as hostd_mod

    assert api_mod.in_container is runtime_mod.in_container
    assert hostd_mod.in_container is runtime_mod.in_container

    go_source = (REPO / "gateway" / "cmd" / "gateway" / "main.go").read_text()
    assert 'os.Stat("/.dockerenv")' in go_source
    assert 'os.Getenv("OPENASSIST_IN_CONTAINER") == "1"' in go_source, (
        "the Go twin of core.runtime.in_container no longer reads the marker the compose "
        "file sets, so one service would believe it is contained and another would not")


@pytest.mark.parametrize(
    "module_name, waiver",
    [("core.api", "OPENASSIST_ALLOW_REMOTE_UI"),
     ("hostd.server", "OPENASSIST_ALLOW_REMOTE_HOSTD")],
)
def test_the_exception_is_a_container_AND_a_waiver_in_both_services(
        module_name, waiver, monkeypatch):
    """A marker says where the process is. The waiver says somebody meant to publish it."""
    import importlib

    from core.runtime import in_container

    if in_container():
        pytest.skip("this process is in a container, where the wildcard is legitimate")

    module = importlib.import_module(module_name)
    resolve_bind, refusal = module.resolve_bind, module.NonLoopbackBind

    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv(waiver, "1")
    assert resolve_bind("0.0.0.0") == "0.0.0.0"

    monkeypatch.delenv(waiver, raising=False)
    with pytest.raises(refusal, match="wildcard"):
        resolve_bind("0.0.0.0")

    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    monkeypatch.setenv(waiver, "1")
    with pytest.raises(refusal, match="wildcard"):
        resolve_bind("0.0.0.0")


@pytest.mark.parametrize(
    "module_name, waiver",
    [("core.api", "OPENASSIST_ALLOW_REMOTE_UI"),
     ("hostd.server", "OPENASSIST_ALLOW_REMOTE_HOSTD")],
)
def test_the_exception_is_for_a_wildcard_and_not_for_a_name(module_name, waiver, monkeypatch):
    """`host.docker.internal` is the docker BRIDGE, not this container."""
    import importlib

    module = importlib.import_module(module_name)
    resolve_bind, refusal = module.resolve_bind, module.NonLoopbackBind

    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.delenv(waiver, raising=False)
    for host in ("host.docker.internal", "10.123.0.20", "gateway.local"):
        with pytest.raises(refusal):
            resolve_bind(host)
