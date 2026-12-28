"""Which calls count as this machine's own: loopback, or an on-machine row's exact address."""

from __future__ import annotations

import pytest

from core.security.admission import NotAdmitted, _host_port, on_machine_here


@pytest.fixture(autouse=True)
def _a_containers_set(monkeypatch):
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "localhost,127.0.0.1,::1,[::1]")


def test_the_shipped_local_row_is_this_machine():
    assert on_machine_here("ollama-local", "http://host.docker.internal:11434/v1")


@pytest.mark.parametrize("slug,endpoint", [
    ("ollama-local", "http://host.docker.internal:3001/v1"),
    ("custom", "http://host.docker.internal:3001/v1"),
    ("custom", "http://host.docker.internal:11434/v1"),
    ("ollama-local", "http://10.0.0.5:11434/v1"),
])
def test_another_port_another_row_or_another_host_is_not(slug, endpoint):
    assert not on_machine_here(slug, endpoint)


def test_loopback_is_this_machine_for_any_row():
    assert on_machine_here("custom", "http://127.0.0.1:1234/v1")


# --------------------------------------------- the port binds too


def test_a_row_shipped_at_the_implicit_default_port_matches_an_explicit_one():
    """`http://on-box.example/v1` and `http://on-box.example:80/v1` are the same address to every client that ever opens either."""
    row = {"on_machine": True, "base_url": "http://on-box.example/v1"}
    assert on_machine_here("custom", "http://on-box.example:80/v1", row)


def test_an_explicit_default_port_on_the_row_matches_the_implicit_endpoint_too():
    """The other direction: a row that happens to spell out `:443` must still recognise the plain `https://` a caller sends."""
    row = {"on_machine": True, "base_url": "https://on-box.example:443/v1"}
    assert on_machine_here("custom", "https://on-box.example/v1", row)


def test_a_row_shipped_with_a_non_default_port_still_refuses_another_one():
    """Not a blanket "same host is close enough" — only the default port is filled in for a URL that omitted one."""
    row = {"on_machine": True, "base_url": "http://on-box.example:9000/v1"}
    assert not on_machine_here("custom", "http://on-box.example:9001/v1", row)
    assert not on_machine_here("custom", "http://on-box.example/v1", row)


# ------------------------------------ adversarial round: scheme, port and userinfo edges


def test_the_scheme_is_now_part_of_the_match_not_just_host_and_port():
    """Adversarial finding: `_host_port` dropped the scheme entirely, so a row shipped as `https://host:443` was indistinguishable from a caller reaching `http://host:443` — admitting the encrypted grant's key onto a plaintext connection to the same host and port."""
    row = {"on_machine": True, "base_url": "https://on-box.example:443/v1"}
    assert on_machine_here("custom", "https://on-box.example:443/v1", row)
    assert not on_machine_here("custom", "http://on-box.example:443/v1", row)


def test_a_port_urlsplit_cannot_parse_is_a_clean_refusal_not_a_500():
    """Adversarial finding: `urlsplit(...).port` raises a bare `ValueError` for a port out of 0-65535, uncaught anywhere in `on_machine_here`'s call chain."""
    row = {"on_machine": True, "base_url": "http://api.example.com/v1"}
    with pytest.raises(NotAdmitted):
        on_machine_here("custom", "http://api.example.com:99999/v1", row)
    with pytest.raises(NotAdmitted):
        _host_port("http://api.example.com:-1/v1")


def test_a_url_carrying_userinfo_is_refused_rather_than_silently_stripped():
    """Adversarial finding: `.hostname` drops `user@` silently, so `http://attacker@granted-host/` and `http://granted-host/` compared equal here."""
    with pytest.raises(NotAdmitted):
        _host_port("http://attacker@granted-host:443/v1")


def test_ipv6_literal_host_and_port_still_resolve_correctly():
    assert _host_port("http://[::1]:3001/v1") == ("http", "::1", 3001)
    assert _host_port("http://[::1]/v1") == ("http", "::1", 80)
    assert _host_port("http://[2001:db8::1]:9443/v1") == ("http", "2001:db8::1", 9443)
    assert (_host_port("http://[2001:db8::1]/v1")
            != _host_port("http://[2001:db8::1]:9443/v1"))


def test_an_uppercase_host_is_normalised_to_lowercase():
    assert _host_port("HTTP://API.EXAMPLE.COM:443/v1") == ("http", "api.example.com", 443)


@pytest.mark.parametrize("endpoint", [
    "http://user:s3cret@127.0.0.1:11434",
    "http://user@localhost:11434/v1",
    "http://:s3cret@[::1]:11434/v1",
    "http://@127.0.0.1:11434",
])
def test_a_loopback_url_carrying_userinfo_is_refused_like_any_other_host(endpoint):
    """Loopback is answered before `_host_port` runs, so the userinfo refusal has to sit in front of the shortcut."""
    with pytest.raises(NotAdmitted) as excinfo:
        on_machine_here("ollama-local", endpoint)
    assert "s3cret" not in str(excinfo.value)


def test_plain_loopback_is_still_this_machine():
    assert on_machine_here("ollama-local", "http://127.0.0.1:11434") is True
