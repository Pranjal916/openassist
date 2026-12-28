"""The levers the owner turns, wherever their value happens to live."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.tools import overlay as overlay_mod
from core.settings import store as settings_mod
from tests.doubles import fresh_db


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """Both overlays redirected into tmp, so nothing here can write into ./data."""
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing.json"))
    monkeypatch.setenv("OPENASSIST_SCHEDULE_OVERLAY", str(tmp_path / "schedule.json"))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "policy-overlay.json"))
    from core.security import gateway_client
    from core.tools import rolelevers as rolelevers_mod

    monkeypatch.setattr(gateway_client, "reload", lambda timeout_s=5.0: "")

    monkeypatch.setattr(rolelevers_mod, "choices",
                        lambda rows=None: ("ollama-local/qwen3.8", "custom/stub-large"))
    conn = fresh_db(tmp_path / "t.db")
    return conn, tmp_path


def test_writing_the_shipped_default_removes_the_override(sandbox):
    """The property that keeps the overlay meaningful."""
    conn, tmp = sandbox
    settings_mod.set_value(conn, "models.chain", ["custom/stub-large"])
    assert json.loads((tmp / "routing.json").read_text())["models"]["chain"] == [
        "custom/stub-large"]

    default = settings_mod.registry()["models.chain"].default
    settings_mod.set_value(conn, "models.chain", default)
    assert not (tmp / "routing.json").exists(), 'an overlay holding only the shipped default is not an override'


def test_a_corrupt_overlay_degrades_to_the_repo_default(sandbox):
    """A lever that can take the box down when it is misconfigured is worse than the constant it replaced."""
    conn, tmp = sandbox
    (tmp / "routing.json").write_text("{not json", encoding="utf-8")
    assert overlay_mod.read("routing") == {}
    value = settings_mod.effective(conn)["models.chain"]
    assert value["value"] == settings_mod.registry()["models.chain"].default
    assert value["source"] == "default"


def test_a_non_utf8_overlay_degrades_to_the_repo_default(sandbox):
    """`read` promises never to raise, and UTF-8 is not the only way a file can be corrupt."""
    conn, tmp = sandbox
    (tmp / "routing.json").write_bytes(b'{"m": \xff}')
    assert overlay_mod.read("routing") == {}
    value = settings_mod.effective(conn)["models.chain"]
    assert value["value"] == settings_mod.registry()["models.chain"].default
    assert value["source"] == "default"
    """A hand-edited file is not a trusted caller. The bounds are enforced on the way IN,
    and a value that got past them some other way must not get past them on the way out."""
    conn, tmp = sandbox
    (tmp / "policy-overlay.json").write_text(
        json.dumps({"ask": {"shell": "yes"}}), encoding="utf-8")
    got = settings_mod.effective(conn)["ask.shell"]
    assert got["value"] == settings_mod.registry()["ask.shell"].default
    assert got["source"] == "default"


def test_the_write_is_atomic(sandbox, monkeypatch):
    """`os.replace` over a temp file."""
    conn, tmp = sandbox
    settings_mod.set_value(conn, "models.chain", ["custom/stub-large"])
    before = (tmp / "routing.json").read_text()

    real_replace = overlay_mod.os.replace

    def explode(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(overlay_mod.os, "replace", explode)
    with pytest.raises(OSError):
        settings_mod.set_value(conn, "models.chain", ["ollama-local/qwen3.8"])
    monkeypatch.setattr(overlay_mod.os, "replace", real_replace)

    assert (tmp / "routing.json").read_text() == before
    assert not list(tmp.glob(".routing.json.*")), "the temp file outlived the failed write"


def test_a_file_backed_lever_is_refused_the_same_as_a_stored_one(sandbox):
    conn, _ = sandbox
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(conn, "models.chain", ["gpt-4"])
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(conn, "models.chain", "custom/stub-large")
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(conn, "models.chain", ["custom/stub-large", "custom/stub-large"])
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(conn, "ask.shell", "yes")
    with pytest.raises(settings_mod.UnknownSetting):
        settings_mod.set_value(conn, "models.imaginary", "ollama-local/qwen3.8")


def test_an_enum_without_choices_is_refused_rather_than_accepting_anything():
    """An enum whose choices nobody declared validates nothing while looking like it validates something."""
    bad = settings_mod.Setting(key="x", label="x", help="x", default="a", kind="enum")
    with pytest.raises(settings_mod.BadValue):
        bad.coerce("anything")


def test_a_fraction_outside_an_int_levers_bounds_is_refused_not_floored():
    """int(8.9) is 8, so bounds checked after truncation let 8.9 past a maximum of 8."""
    lever = settings_mod.Setting(key="x", label="x", help="x", default=4, kind="int",
                                 minimum=0, maximum=8)
    for bad in (8.9, -0.5, 3.5, float("nan"), float("inf")):
        with pytest.raises(settings_mod.BadValue):
            lever.coerce(bad)
    assert lever.coerce(8.0) == 8 and lever.coerce("8") == 8
    ratio = settings_mod.Setting(key="y", label="y", help="y", default=0.5, kind="float",
                                 minimum=0, maximum=1)
    for bad in (float("nan"), "inf"):
        with pytest.raises(settings_mod.BadValue):
            ratio.coerce(bad)
    assert ratio.coerce(0.25) == 0.25
    # A JSON integer past float range: a refusal naming the key, never an OverflowError (a 500).
    with pytest.raises(settings_mod.BadValue, match="at most"):
        lever.coerce(10**400)
    with pytest.raises(settings_mod.BadValue, match="y"):
        ratio.coerce(10**400)


def test_every_declared_setting_still_describes_itself_completely():
    """The original contract, extended rather than replaced: a UI renders from this and nothing else."""
    everything = settings_mod.registry()
    assert len(everything) > len(settings_mod.REGISTRY), 'the file-backed levers are not in the registry at all'
    for key, setting in everything.items():
        assert setting.key == key
        assert setting.label and setting.help
        assert setting.binding in settings_mod.BINDINGS
        assert setting.group
        if setting.kind == "enum":
            # `models.utility`'s ONE deliberate exception: with no local model installed there is nothing to
            # choose, and an empty enum showing that honestly is the design (shown, not
            # silent), not a lever that forgot its choices.
            if key == "models.utility" and not setting.choices:
                assert setting.default == "", f'{key} has no choices but a non-empty default {setting.default!r}'
                continue
            assert setting.choices, f"{key} is an enum with nothing to choose"
            assert setting.default in setting.choices, (
                f"{key} defaults to {setting.default!r}, which the picker cannot show")
        if setting.binding != "store":
            assert setting.field, f"{key} is file-backed and names no field"
            assert setting.scopes == (settings_mod.GLOBAL,), f'{key} offers a conversation scope it cannot honour'


def test_validation_uses_the_whole_registry_not_the_declared_half(sandbox):
    """The containment bug this seam could have shipped."""
    conn, _ = sandbox
    assert "models.chain" not in settings_mod.REGISTRY
    assert "models.chain" in settings_mod.registry()
    settings_mod.set_value(conn, "models.chain", ["custom/stub-large", "ollama-local/qwen3.8"])
    assert settings_mod.get(conn, "models.chain") == ["custom/stub-large", "ollama-local/qwen3.8"]


def _tasks_door(tmp, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "tasks-token")
    client = TestClient(create_app(tmp / "t.db"))
    client.headers["Authorization"] = "Bearer tasks-token"
    return client


def test_flipping_a_schedule_switch_changes_what_the_scheduler_loads(sandbox, monkeypatch):
    """The gate, as an assertion."""
    conn, tmp = sandbox
    door = _tasks_door(tmp, monkeypatch)
    from core.jobs.scheduler.schedule import load_jobs

    def enabled(name: str) -> bool:
        return next(j for j in load_jobs() if j.name == name).enabled

    # This asserted `curator` ships off, and when the shipped default flipped the test failed
    # for a reason that had nothing to do with the thing it guards — a lever reaching its reader.
    shipped = enabled("curate")
    flip = door.put("/api/v1/schedule/jobs/curate/enabled", json={"enabled": not shipped})
    assert flip.status_code == 200, flip.text
    assert enabled("curate") is (not shipped), "the switch never reached the scheduler"
    back = door.put("/api/v1/schedule/jobs/curate/enabled", json={"enabled": shipped})
    assert back.status_code == 200
    assert enabled("curate") is shipped, "switching it back must restore the default"
    assert not (tmp / "schedule.json").exists(), "the shipped value was pinned, not removed"

    assert door.put("/api/v1/schedule/jobs/no-such-job/enabled",
                    json={"enabled": True}).status_code == 404
    assert door.put("/api/v1/schedule/jobs/curate/enabled",
                    json={"enabled": "yes"}).status_code == 400


def test_turning_a_model_role_changes_what_the_dial_reports(sandbox):
    """The gate, as an assertion, on the lever that decides who answers."""
    conn, _ = sandbox
    from core.config import routing as dial_mod

    assert dial_mod.current().model_chain("chat") == ()
    settings_mod.set_value(conn, "models.chain", ["custom/stub-large", "ollama-local/qwen3.8"])
    assert dial_mod.current().model_chain("chat") == (
        ("custom", "stub-large"), ("ollama-local", "qwen3.8"))
    settings_mod.clear(conn, "models.chain")
    assert dial_mod.current().model_chain("chat") == ()


def test_the_overlay_can_only_reach_a_jobs_enabled_flag(sandbox, monkeypatch):
    """The shape IS the rule."""
    conn, tmp = sandbox
    door = _tasks_door(tmp, monkeypatch)
    from core.jobs.scheduler.schedule import load_jobs

    shipped = next(j for j in load_jobs() if j.name == "curate").enabled
    assert door.put("/api/v1/schedule/jobs/curate/enabled",
                    json={"enabled": not shipped}).status_code == 200
    written = json.loads((tmp / "schedule.json").read_text())
    assert written == {"jobs": {"curate": not shipped}}

    curate = next(j for j in load_jobs() if j.name == "curate")
    shipped = json.loads(Path("config/schedule.json").read_text())
    entry = next(e for e in shipped["jobs"] if e["name"] == "curate")
    assert curate.allow_cloud == bool(entry.get("allow_cloud", False))
    assert curate.handler == entry.get("handler", "")


def test_the_rails_are_shown_with_a_file_that_exists_and_a_reason():
    """A screen that omits what it cannot change reads as 'there is nothing else'."""
    assert settings_mod.rails()
    for rail in settings_mod.rails():
        assert rail["name"] and rail["why"]
        first = rail["file"].split(" · ")[0]
        assert Path(first).exists(), f"the rails point at {first}, which is not there"


def test_describe_carries_the_rails_so_one_call_draws_the_whole_screen():
    described = settings_mod.describe(None)
    assert described["rails"], "the read-only half never reaches the surface"
    assert described["settings"]


