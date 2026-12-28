"""A custom endpoint's window: what its listing publishes, and what the owner writes when it publishes none."""

from __future__ import annotations

import json
import threading

import pytest

from core.inference import modelcache, window


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))


def _listed(slug="custom", **windows):
    modelcache.cache_the_listing(slug, {"models": [{"id": name, "context_length": size} for name, size in windows.items()]
                                        or [{"id": "claude/sonnet"}]})


def test_the_owners_window_outranks_what_the_endpoint_published():
    _listed(**{"claude/sonnet": 8_192})
    modelcache.set_owner_window("custom", "claude/sonnet", 200_000)
    assert window.window_for("claude/sonnet", provider="custom") == 200_000
    modelcache.set_owner_window("custom", "claude/sonnet", None)
    assert window.window_for("claude/sonnet", provider="custom") == 8_192
    assert window.source("claude/sonnet", provider="custom") == "listed"


def test_forgetting_the_provider_forgets_the_window():
    _listed()
    modelcache.set_owner_window("custom", "claude/sonnet", 200_000)
    modelcache.forget("custom")
    assert modelcache.owner_window_for("custom", "claude/sonnet") is None


@pytest.mark.parametrize("bad", [0, 4_095, 10_000_001, -5, 1.5, "200000", True])
def test_a_window_outside_the_bounds_or_not_a_whole_number_is_refused_and_nothing_is_kept(bad):
    _listed()
    with pytest.raises(ValueError):
        modelcache.set_owner_window("custom", "claude/sonnet", bad)
    assert modelcache.owner_window_for("custom", "claude/sonnet") is None


def test_a_window_for_a_model_the_listing_does_not_name_is_refused():
    _listed()
    with pytest.raises(LookupError):
        modelcache.set_owner_window("custom", "nothing-like-it", 200_000)
    with pytest.raises(LookupError):
        modelcache.set_owner_window("never-listed", "claude/sonnet", 200_000)


def test_a_write_of_the_cache_that_cannot_take_its_lock_raises_and_a_ceiling_is_only_dropped(monkeypatch):
    _listed()
    monkeypatch.setattr(modelcache, "_locked", lambda data_root=None: (_ for _ in ()).throw(OSError("read-only")))
    assert modelcache.remember_ceiling("custom", "claude/sonnet", 150_000) is None, "best effort, as before"
    with pytest.raises(OSError):
        modelcache.set_owner_window("custom", "claude/sonnet", 200_000)


def test_the_owners_window_is_one_models_and_survives_a_fresh_listing():
    """A fresh listing keeps the window; a model the endpoint stopped serving keeps none."""
    modelcache.cache_the_listing("custom", {"models": [{"id": "a"}, {"id": "b"}]})
    modelcache.set_owner_window("custom", "a", 100_000)
    modelcache.cache_the_listing("custom", {"models": [{"id": "a"}, {"id": "b"}]})
    assert modelcache.owner_window_for("custom", "a") == 100_000
    assert modelcache.owner_window_for("custom", "b") is None
    modelcache.cache_the_listing("custom", {"models": [{"id": "b"}]})
    assert modelcache.owner_window_for("custom", "a") is None


def test_the_trigger_window_follows_the_owners_window_and_a_refusals_ceiling_lowers_it():
    """Compaction measures against the owner's window, lowered by a ceiling a refusal taught, which never erases it."""
    _listed()
    modelcache.set_owner_window("custom", "claude/sonnet", 200_000)
    listed = window.window_for("claude/sonnet", provider="custom")
    assert window.trigger_window_for("claude/sonnet", provider="custom", listed=listed) == 200_000
    modelcache.remember_ceiling("custom", "claude/sonnet", 120_000)
    assert window.trigger_window_for("claude/sonnet", provider="custom", listed=listed) == 120_000
    assert modelcache.owner_window_for("custom", "claude/sonnet") == 200_000


@pytest.mark.parametrize("junk", [{"claude/sonnet": "200000"}, {"claude/sonnet": -5}, {"claude/sonnet": True}, ["claude/sonnet"], "nope", None])
def test_a_cache_file_with_a_malformed_window_reads_as_none_and_a_fresh_listing_drops_it(junk):
    """A hand-edited or older cache file with a bad window is no window, and is not carried forward."""
    _listed()
    data = json.loads(modelcache.path().read_text())
    data["providers"]["custom"]["owner_windows"] = junk
    modelcache.path().write_text(json.dumps(data))
    assert modelcache.owner_window_for("custom", "claude/sonnet") is None
    assert window.window_for("claude/sonnet", provider="custom") is None
    _listed()
    assert modelcache.owner_window_for("custom", "claude/sonnet") is None


def test_a_refresh_that_read_before_the_owners_write_does_not_write_the_window_away(monkeypatch):
    """Boot's refresh and the owner's write race on one file; the owner's window survives."""
    _listed()
    real, inside, release = modelcache._write, threading.Event(), threading.Event()

    def slow(data, data_root=None):
        if threading.current_thread().name == "refresh":
            inside.set()
            release.wait(5)
        real(data, data_root)

    monkeypatch.setattr(modelcache, "_write", slow)
    refresh = threading.Thread(target=_listed, name="refresh")
    refresh.start()
    assert inside.wait(5), "the refresh has read the file and is about to write it"
    owner = threading.Thread(target=modelcache.set_owner_window, args=("custom", "claude/sonnet", 200_000))
    owner.start()
    owner.join(0.3)
    assert owner.is_alive(), "the owner's write waits for the refresh's"
    release.set()
    refresh.join(5)
    owner.join(5)
    assert modelcache.owner_window_for("custom", "claude/sonnet") == 200_000
