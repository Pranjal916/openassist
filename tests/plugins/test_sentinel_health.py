"""The console's reading of the sentinel's `/healthz` for the Plugins page: which plugin it loaded."""

from __future__ import annotations

from core.plugins.adapters.sentinel import SentinelHealth
from core.plugins.ports import PluginHealth

WITH_BEARER = {"status": "ok", "policy_sha256": "ab" * 32, "namespaces": ["work"]}


def test_each_plugin_the_sentinel_loaded_is_on_or_off_with_its_code_and_sentence():
    health = SentinelHealth(lambda: {**WITH_BEARER, "plugins": [
        {"name": "widgets", "on": True, "settings_sha256": "cd" * 32},
        {"name": "gadgets", "on": False, "code": "host_not_admitted", "reason": "it reaches a host this machine does not admit"}]})
    assert health.plugins() == {"widgets": PluginHealth(True), "gadgets": PluginHealth(False, "host_not_admitted", "it reaches a host this machine does not admit")}


def test_a_sentinel_holding_no_plugin_says_none_and_is_not_a_sentinel_that_could_not_be_asked():
    assert SentinelHealth(lambda: WITH_BEARER).plugins() == {}


def test_an_answer_without_the_bearers_fields_is_no_answer():
    """The public shape names no plugin and no policy hash; reading it as 'no plugins' would turn every row to `off`."""
    assert SentinelHealth(lambda: {"status": "ok", "version": "1"}).plugins() is None


def test_a_sentinel_that_is_down_or_answers_nonsense_is_no_answer_and_raises_nothing():
    def down():
        raise ConnectionRefusedError("nobody is listening")

    for fetch in (down, lambda: {**WITH_BEARER, "plugins": "x"}, lambda: {**WITH_BEARER, "plugins": [{"on": True}]},
                  lambda: {**WITH_BEARER, "plugins": [7]}):
        assert SentinelHealth(fetch).plugins() is None
