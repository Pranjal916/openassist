"""Which of a plugin's hosts the sentinel does not admit (`core.plugins.domain.admission`)."""

from __future__ import annotations

import pytest

from core.plugins.domain.admission import unadmitted

ALLOWLIST = ["api.anthropic.com", ".github.com"]


@pytest.mark.parametrize(("host", "admitted"), [
    ("api.anthropic.com", True),                 # exact match
    ("API.ANTHROPIC.COM", True),                 # exact match is case-insensitive
    ("gist.github.com", True),                   # suffix match
    ("raw.gist.github.com", True),               # suffix match, deeper subdomain
    ("github.com", False),                       # a suffix entry does not match the bare domain
    ("evil.example.com", False),                 # unrelated host
    ("notgithub.com", False),                    # a substring that is not a suffix
    ("api.anthropic.com.", True),                # the root dot is the same host
    ("api.anthropic.com.evil.example", False),
])
def test_a_host_is_admitted_as_the_sentinel_admits_it(host, admitted):
    assert unadmitted([host], ALLOWLIST) == (() if admitted else (host,))


@pytest.mark.parametrize("allowlist", [[], ()])
def test_an_empty_list_admits_nothing(allowlist):
    assert unadmitted(["api.anthropic.com", "localhost"], allowlist) == ("api.anthropic.com", "localhost")


def test_the_unadmitted_hosts_are_listed_in_the_order_given_and_only_those():
    assert unadmitted(["b.example", "gist.github.com", "a.example"], ALLOWLIST) == ("b.example", "a.example")
    assert unadmitted([], ALLOWLIST) == ()


PACKAGE = "package:https://downloads.example.org/gadgets-2.0.1.tgz#sha256=" + "ab" * 32


@pytest.mark.parametrize("allowlist", [[], ["api.anthropic.com"], ["api.gadgets.example"]])
def test_a_packages_hosts_are_admitted_for_its_room_by_its_tap_whatever_the_list_says(allowlist):
    """The sentinel reads them from the sealed spec of an origin that is a package, for that plugin's room alone (`pluginfile.go`)."""
    assert unadmitted(["api.gadgets.example", "cdn.gadgets.example"], allowlist, PACKAGE) == ()


@pytest.mark.parametrize("origin", [None, "checked:widgets", "registry:ai.example/server", "package"])
def test_every_other_origin_is_held_to_the_list(origin):
    assert unadmitted(["api.gadgets.example"], ["api.anthropic.com"], origin) == ("api.gadgets.example",)
