"""The picker's provider rows: what gets offered, what gets greyed, and what never appears."""

from __future__ import annotations

import pytest

from core.inference import rows as modelrows


@pytest.fixture
def clean(tmp_path, monkeypatch):
    """A data root whose only listing is `ollama-local`: two chat models and an embedder."""
    from core.inference import modelcache

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", ["qwen2.5:7b-instruct", "qwen3.8", "nomic-embed-text"])
    return tmp_path


def _rows(**kw):
    return modelrows.provider_rows(**kw)


def test_the_embedder_is_never_offered_as_something_that_answers(clean):
    """The embedder answers nothing; `include_all_local` is the embeddings lever's way to get it back."""
    from core.cost import metering

    for name, spec in _rows().items():
        assert metering.chat_capable(spec["provider_model"]), name
    assert "ollama-local/nomic-embed-text" in _rows(include_all_local=True)


def test_every_row_names_its_provider_and_a_pick_resolves_to_that_provider(clean):
    """The slug decides which credential is spent, so a picked row resolves to its own provider."""
    from core.api.v1._base import model_catalog, resolve_model
    from core.inference import modelcache

    modelcache.remember("custom", ["llama-3.3-70b"])
    catalog = model_catalog()
    for name, spec in _rows().items():
        slug, _, model = name.partition("/")
        assert slug and model and spec["provider"] == slug, name
        assert name in catalog and resolve_model(name)["provider"] == slug, name


def test_an_unreadable_catalog_empties_this_and_breaks_nothing_else(clean, monkeypatch):
    """Raising would let one config typo take down every picker; refusing a CALL is admission's job."""
    from core.security import admission as admission_mod

    def _broken():
        raise admission_mod.NotAdmitted("the provider catalog could not be read")

    monkeypatch.setattr(admission_mod, "catalog", _broken)
    assert _rows() == {}


# ------------------------------------------------------------- the endpoint's own word on a model ----


def _listed(rows: list[dict]) -> dict:
    """What `list_models` hands the cache for a router that marks its rows."""
    return {"models": rows}


def test_the_flag_only_hides_it_never_lets_a_model_through(clean):
    import importlib

    from core.inference import modelcache

    chat_api = importlib.import_module("core.api.v1.chat")   # `core.api.v1` re-exports the route under the module's name

    modelcache.cache_the_listing("custom", _listed([{"id": "agnes-1", "available": False, "unavailable_reason": "no_key"}]))

    assert chat_api._pinned_model({"model": "custom/agnes-1"}) == (True, "custom/agnes-1")


def test_a_fresh_listing_replaces_what_was_down_so_a_new_key_shows(clean):
    """A model the router could not serve is offered again once its listing says it can."""
    from core.inference import modelcache

    modelcache.cache_the_listing("custom", _listed([{"id": "agnes-1", "available": False, "unavailable_reason": "no_key"}]))
    assert _rows()["custom/agnes-1"]["available"] is False
    modelcache.cache_the_listing("custom", _listed([{"id": "agnes-1", "available": True}]))
    assert _rows()["custom/agnes-1"]["available"] is True and modelcache.unavailable_for("custom") == {}


def test_an_endpoint_that_says_nothing_about_availability_leaves_every_model_available(clean):
    """No `available` field is not a refusal: an ordinary listing greys nothing out."""
    from core.inference import modelcache

    modelcache.cache_the_listing("custom", _listed([{"id": "plain"}]))
    assert _rows()["custom/plain"]["available"] is True
    assert modelcache.unavailable_for("ollama-local") == {}
    assert all(spec["available"] for name, spec in _rows().items() if name.startswith("ollama-local/"))
