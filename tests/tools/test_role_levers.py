"""The model-role levers — `models.chain` (chat and jobs) · `models.utility` (curation and extraction, local only)."""

from __future__ import annotations

import pytest

from core.tools import rolelevers
from core.settings import store as settings_mod


@pytest.fixture
def clean(tmp_path, monkeypatch):
    """A data root whose only listing is two chat models on `ollama-local`, stated here."""
    from core.inference import modelcache

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", ["qwen2.5:7b-instruct", "qwen3.8"])
    from core.inference import chosen as chosen_mod
    chosen_mod.mirror([{"slug": "ollama-local", "model": m} for m in modelcache.models_for("ollama-local")])     # the owner chose them all
    return tmp_path


def _levers() -> dict:
    return rolelevers.levers(settings_mod.Setting)


def test_a_value_names_the_provider_as_well_as_the_model(clean):
    """`<slug>/<model>`, never a bare name. **The slug is the half that decides the bill.**"""
    offered = list(_levers()["models.chain"].choices)
    assert offered, "no model is offerable at all, with a listing seeded"
    for choice in offered:
        assert "/" in choice, choice
        slug, _, model = choice.partition("/")
        assert slug and model, choice


def test_the_chain_offers_only_models_and_never_a_word_standing_for_one(clean):
    """The chain is the owner's own ordered list (invariant 6)."""
    chain = _levers()["models.chain"]
    assert chain.kind == "list" and chain.default == []
    assert "auto" not in chain.choices and "same-as-chat" not in chain.choices


def test_every_lever_can_save_the_value_it_ships_with(clean):
    """A lever whose own default is not a legal value cannot be saved back after being changed."""
    for row in _levers().values():
        assert row.coerce(row.default) == row.default, row.key


def test_the_embedder_is_a_switch_that_is_on_and_a_model_that_is_a_local_embedder_and_never_a_chat_model_or_a_cloud_one(clean):
    from core.inference import modelcache

    modelcache.remember("ollama-local", ["qwen3.8", "nomic-embed-text", "mxbai-embed-large"])
    modelcache.remember("openai", ["gpt-4o", "text-embedding-3-small"])
    levers = _levers()
    on, model = levers["models.embedder_on"], levers["models.embedder"]
    assert (on.kind, on.default, on.binding, on.nest, on.field) == ("bool", True, "routing", "models", "embedder_on")
    assert (model.kind, model.default, model.binding, model.field) == ("enum", "nomic-embed-text", "routing", "embedder")
    assert set(model.choices) == {"nomic-embed-text", "mxbai-embed-large"}, "this machine's embedders only: no chat model, no cloud row"
    assert on.coerce(False) is False and model.coerce("mxbai-embed-large") == "mxbai-embed-large"


def test_a_cloud_model_is_never_a_choice_for_the_embedder_even_when_the_overlay_names_one(clean, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text('{"models": {"embedder": "gpt-oss:120b-cloud"}}', encoding="utf-8")
    assert not any(name.endswith("-cloud") for name in _levers()["models.embedder"].choices)


def test_the_embedder_the_owner_chose_can_still_be_saved_when_the_listing_no_longer_names_it(clean, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text('{"models": {"embedder": "bge-m3"}}', encoding="utf-8")
    assert "bge-m3" in _levers()["models.embedder"].choices


def test_an_embedder_is_never_offered_as_a_chat_model(clean, monkeypatch):
    """`nomic-embed-text` answers no chat turn, so `chat_capable` keeps it off every picker."""
    from core.inference import modelcache

    modelcache.remember("ollama-local", ["qwen3.8", "nomic-embed-text"])
    levers = _levers()
    assert "models.embed" not in levers
    assert "ollama-local/nomic-embed-text" not in levers["models.chain"].choices
    assert "ollama-local/qwen3.8" in levers["models.chain"].choices


def test_a_stored_model_can_still_be_saved_when_the_listing_no_longer_names_it(
        clean, monkeypatch):
    """A screen must be able to re-save what it is showing."""
    from core.tools import overlay as overlay_mod

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text(
        '{"models": {"chain": ["ollama-local/gone"]}}', encoding="utf-8")
    assert overlay_mod.read("routing")["models"]["chain"] == ["ollama-local/gone"]

    assert "ollama-local/gone" in _levers()["models.chain"].choices, (
        "a model the listing no longer names left the lever's choices, so the screen showing "
        "it can neither keep it nor change it")


def test_a_hand_edited_overlay_cannot_take_the_settings_registry_down(clean, monkeypatch):
    """The overlay is a rail a person edits."""
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text('{"models": "auto"}', encoding="utf-8")

    assert all(isinstance(one, str) for one in _levers()["models.chain"].choices)
    (clean / "routing.json").write_text('{"models": {"chain": "custom/x"}}', encoding="utf-8")
    assert all(isinstance(one, str) for one in _levers()["models.chain"].choices)


def test_a_provider_that_is_forgotten_stops_being_offered(clean):
    """The other direction, and the one a cache gets wrong by default."""
    from core.inference import modelcache

    modelcache.remember("custom", ["llama-3.3-70b"])
    # BOTH DIRECTIONS, or the assertion below passes on a lever that never offered a wire model
    # at all — which is what happened when the test holding this passthrough was deleted.
    assert "custom/llama-3.3-70b" in _levers()["models.chain"].choices

    modelcache.forget("custom")
    assert not [c for c in _levers()["models.chain"].choices if c.startswith("custom/")]


def test_the_lever_and_the_chat_picker_offer_the_same_models(clean):
    """THE ITEM'S HEADLINE, AND THE ONLY TEST THAT HOLDS BOTH SIDES AT ONCE."""
    from core.api.v1 import _base as apiv1_base

    picker = {name for name, spec in apiv1_base.model_catalog().items()
              if spec.get("group") == "local"}
    lever = {name for name in rolelevers.choices() if name.startswith("ollama-local/")}
    assert lever == picker, "Settings and the chat picker disagree about this machine's models.\n  only in Settings"
    assert lever, "the listing seeded in the fixture reached neither side"


def test_an_unreadable_catalog_does_not_take_the_settings_screen_down(clean, monkeypatch):
    """A catalog that will not parse admits no provider — and that refusal belongs at the admission gate, not here."""
    from core.security import admission as admission_mod

    def _broken():
        raise admission_mod.NotAdmitted("the provider catalog could not be read")

    monkeypatch.setattr(admission_mod, "catalog", _broken)
    offered = rolelevers.choices()
    assert offered == (), 'an unreadable catalog left a model name in the list'

    assert _levers()["models.chain"].choices == (), "an unreadable catalog left a name behind in the lever's choices"


def test_the_chain_is_the_only_chat_lever(clean):
    """It writes into the routing overlay under `models`, which is what `dial.model_chain` reads back."""
    registry = settings_mod.registry()
    row = registry["models.chain"]
    assert row.group == "models" and row.featured
    assert row.binding == "routing" and row.nest == "models" and row.field == "chain"
    assert sorted(k for k in registry if k.startswith("models.") and not k.startswith("models.effort.")) == [
        "models.background", "models.chain", "models.embedder", "models.embedder_on", "models.reader_class", "models.reviewer", "models.summariser", "models.utility"]


def test_the_background_chain_is_validated_and_offered_exactly_like_the_chat_chain(clean):
    """`models.background` is a second ordered chain, read by a subagent's own route."""
    registry = settings_mod.registry()
    row = registry["models.background"]
    assert row.group == "models" and row.featured
    assert row.binding == "routing" and row.nest == "models" and row.field == "background"
    assert row.kind == "list" and row.default == []
    assert row.maximum == rolelevers.MAX_CHAIN
    assert "auto" not in row.choices and "same-as-chat" not in row.choices


def test_the_background_chain_offers_the_same_rows_the_chat_chain_offers(clean):
    """THE CURATION IS ONE LIST, so a model the chat picker will not offer (an embedder, a
    provider this install has forgotten) never reaches the background picker either — and a model
    both pickers should offer reaches both, from the same `choices()` call."""
    levers = _levers()
    chat_only = set(levers["models.chain"].choices) - {"auto", "same-as-chat"}
    background_only = set(levers["models.background"].choices)
    assert chat_only and chat_only == background_only


def test_a_stored_background_model_can_still_be_saved_when_the_listing_no_longer_names_it(
        clean, monkeypatch):
    """The same rule `models.chain` gets, for the same reason."""
    from core.tools import overlay as overlay_mod

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text(
        '{"models": {"background": ["ollama-local/gone"]}}', encoding="utf-8")
    assert overlay_mod.read("routing")["models"]["background"] == ["ollama-local/gone"]

    assert "ollama-local/gone" in _levers()["models.background"].choices


def test_a_hand_edited_background_value_cannot_take_the_settings_registry_down(clean, monkeypatch):
    """The overlay is a rail a person edits by hand."""
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text('{"models": {"background": "custom/x"}}', encoding="utf-8")

    assert _levers()["models.background"].choices, "a malformed background value emptied the choices too"


def test_the_utility_lever_offers_every_enrolled_model_and_shows_a_local_default(clean):
    """`models.utility` is a role like the background chain: it offers what the chat chain offers."""
    from core.config import roles as roles_mod
    from core.inference import autos

    registry = settings_mod.registry()
    row = registry["models.utility"]
    assert row.group == "models" and row.featured
    assert row.binding == "routing" and row.nest == "models" and row.field == "utility"
    assert row.kind == "enum"
    assert row.read_only is None
    assert row.choices == rolelevers.choices()
    assert row.default == f"{roles_mod.LOCAL_PROVIDER_SLUG}/{autos.local_model()}"


def test_the_utility_lever_still_saves_when_there_are_no_local_models(tmp_path, monkeypatch):
    """A machine with no local models: `autos.local_model()` is None."""
    from core.inference import modelcache
    from core.tools.settingtypes import BadValue

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", [])
    row = _levers()["models.utility"]
    assert row.kind == "enum" and row.choices == () and row.default == "", (
        "the fixture did not reproduce the model-less state the ticket names")
    assert row.coerce(row.default) == "", "saving the shipped default raised"
    with pytest.raises(BadValue):
        row.coerce("ollama-local/qwen3.8")


def test_the_chain_and_background_levers_still_save_when_there_are_no_local_models(
        tmp_path, monkeypatch):
    """The list twin of the utility test above."""
    from core.inference import modelcache
    from core.tools.settingtypes import BadValue

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", [])
    for key in ("models.chain", "models.background"):
        row = _levers()[key]
        assert row.kind == "list" and row.choices == () and row.default == [], (
            "the fixture did not reproduce the model-less state the ticket names")
        assert row.coerce(row.default) == [], f"saving the shipped default raised for {key}"
        assert row.coerce(()) == [], f"the tuple form of the default raised for {key}"
        with pytest.raises(BadValue):
            row.coerce(["ollama-local/qwen3.8"])


def test_an_off_machine_overlay_value_is_the_owners_and_is_kept_as_a_choice(clean, monkeypatch):
    """A hand-edited overlay naming a cloud model for the utility role is a choice the owner made."""
    from core.tools import overlay as overlay_mod

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text(
        '{"models": {"utility": "anthropic/claude-opus-5"}}', encoding="utf-8")
    assert overlay_mod.read("routing")["models"]["utility"] == "anthropic/claude-opus-5"

    row = _levers()["models.utility"]
    assert "anthropic/claude-opus-5" in row.choices
    assert row.inert is None

    described = settings_mod.describe(None)
    utility = next(s for s in described["settings"] if s["key"] == "models.utility")
    assert utility["value"] == "anthropic/claude-opus-5"
    assert utility["source"] == "set"
    assert "inert" not in utility


def test_an_on_machine_overlay_value_is_offered_and_carries_no_inert_reason(clean, monkeypatch):
    """The ordinary case: a stored `ollama-local/…` value is exactly what `Dial.model_chain('utility')` honours."""
    from core.tools import overlay as overlay_mod

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text(
        '{"models": {"utility": "ollama-local/qwen3.8"}}', encoding="utf-8")
    assert overlay_mod.read("routing")["models"]["utility"] == "ollama-local/qwen3.8"

    row = _levers()["models.utility"]
    assert "ollama-local/qwen3.8" in row.choices
    assert not (callable(row.inert) and row.inert())

    described = settings_mod.describe(None)
    utility = next(s for s in described["settings"] if s["key"] == "models.utility")
    assert utility["value"] == "ollama-local/qwen3.8"
    assert utility["source"] == "set"
    assert "inert" not in utility


def test_the_roles_are_the_dials_own_list(clean):
    """Not restated."""
    from core.config import routing as dial_mod

    assert rolelevers.ROLES == dial_mod.Dial.ROLES


def test_the_roles_and_the_chain_cap_are_in_the_public_exports():
    """`ROLES` and `MAX_CHAIN` are names callers reach for off this module (the test above reads both)."""
    assert "ROLES" in rolelevers.__all__
    assert "MAX_CHAIN" in rolelevers.__all__


def test_a_list_with_no_choices_still_accepts_its_own_default():
    """An enum accepts its default with no choices declared, and the list branch does the same."""
    lever = settings_mod.Setting(key="models.chain", label="chain", help="h",
                                 default=[], kind="list", choices=())
    assert lever.coerce([]) == []
    with pytest.raises(settings_mod.BadValue):
        lever.coerce(["ollama-local/qwen3:8b"])


def test_the_summariser_lever_is_one_model_with_the_chat_model_as_its_default_and_no_local_or_cloud_rule(clean):
    """`models.summariser` writes a long chat's checkpoint. It is any enrolled model, local or cloud, as the utility model is; unset is the marker for "the model the chat runs on" and the row says so."""
    from core.config.roles import FOLLOWS_CHAT

    row = settings_mod.registry()["models.summariser"]
    assert row.binding == "routing" and row.nest == "models" and row.field == "summariser" and row.group == "models" and row.kind == "enum"
    assert row.default == FOLLOWS_CHAT and row.choices[0] == FOLLOWS_CHAT and not row.read_only
    offered = set(row.choices) - {FOLLOWS_CHAT}
    assert offered == set(settings_mod.registry()["models.background"].choices), "every model the chat chain can name"
    assert row.coerce(FOLLOWS_CHAT) == FOLLOWS_CHAT


def test_the_embedder_is_offered_once_when_the_listing_spells_it_with_its_tag(clean):
    """The Models page offered "nomic-embed-text" and "nomic-embed-text:latest", one model under two names."""
    from core.inference import modelcache

    modelcache.remember("ollama-local", ["qwen3.8", "nomic-embed-text:latest", "bge-m3:latest"])
    assert _levers()["models.embedder"].choices == ("nomic-embed-text", "bge-m3:latest")


def test_the_embedder_is_offered_once_when_the_stored_name_carries_its_tag(clean, monkeypatch):
    """A stored `nomic-embed-text:latest`."""
    from core.inference import modelcache

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(clean / "routing.json"))
    (clean / "routing.json").write_text('{"models": {"embedder": "nomic-embed-text:latest"}}', encoding="utf-8")
    modelcache.remember("ollama-local", ["qwen3.8", "nomic-embed-text:latest", "bge-m3:latest"])
    row = _levers()["models.embedder"]
    assert row.choices == ("nomic-embed-text:latest", "bge-m3:latest")
    assert row.coerce("nomic-embed-text:latest") == "nomic-embed-text:latest"
