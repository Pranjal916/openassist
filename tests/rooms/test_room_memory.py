"""The Room card's memory is one engine sample without page cache, and nothing when the room is not running or the engine will not say."""

from __future__ import annotations

import pytest

from tests.rooms.conftest import PLUGIN, start

pytestmark = pytest.mark.usefixtures("fake_plugins")


@pytest.fixture(autouse=True)
def a_folder(fake_plugins):
    from core.rooms.ports import Grant
    from tests.rooms.conftest import WORKSPACE
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", WORKSPACE),)


def test_a_running_room_holds_the_engines_usage_less_the_page_cache(broker, fake_docker):
    room = start(broker)
    assert broker.memory(room) == 41_000_000


def test_cgroup_v1_names_the_cache_total_inactive_file_and_a_sample_with_none_is_the_usage(broker, fake_docker):
    room = start(broker)
    fake_docker.memory_stats = {"usage": 50_000_000, "stats": {"total_inactive_file": 10_000_000}}
    assert broker.memory(room) == 40_000_000
    fake_docker.memory_stats = {"usage": 50_000_000, "stats": {}}
    assert broker.memory(room) == 50_000_000
    fake_docker.memory_stats = {"usage": 5, "stats": {"inactive_file": 9}}
    assert broker.memory(room) == 0, "a cache larger than the usage is not a negative size"


@pytest.mark.parametrize("stats", [{}, {"usage": "41 MB"}, {"usage": -1}, {"usage": True}, {"stats": {"inactive_file": 1}}])
def test_a_sample_without_a_usage_is_not_a_number(broker, fake_docker, stats):
    room = start(broker)
    fake_docker.memory_stats = stats
    assert broker.memory(room) is None


def test_an_engine_that_will_not_say_or_a_room_that_is_gone_or_stopped_holds_no_number(broker, fake_docker):
    room = start(broker)
    fake_docker.stats_down = True
    assert broker.memory(room) is None
    fake_docker.stats_down = False
    broker.stop(room)
    assert broker.memory(room) is None
    assert broker.memory("0" * 16) is None
