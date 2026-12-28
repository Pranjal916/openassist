"""Every backend setting is a control, a named limit or a documented internal (`core/settings/surface.TABLE`)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.settings import bounds, surface
from core.settings import store as settings_store

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / "docker-compose.yml",)
#: A whole name, so `__OPENASSIST_NAME__` (a page global) and the prefix `OPENASSIST_EDGE_*` (prose) are not names.
ENV_NAME = re.compile(r"(?<![A-Za-z0-9_])OPENASSIST_[A-Z0-9_]*[A-Z0-9](?![A-Za-z0-9_])")
#: The credential shapes; `_TOKENS` (a size) is not one.
SECRET_SHAPED = re.compile(r"_TOKEN(_|$)|_KEY(_|$)|SECRET|PASSWORD|PASSPHRASE")
#: Lower-case keys are split on `.`, `_` and `-`, so `max_answer_tokens` is not a token and `api_secret` is.
SECRET_WORD = re.compile(r"(?<![a-z])(token|key|secret|password)(?![a-z])")
UNITS = {"seconds", "words", "levels", "count", "switch", "bytes", "days", "hours", "percent", "characters", "share", "mode"}


def _leaves(doc, path=()):
    """Every leaf: a scalar, a list (one leaf, never its items) or an empty object."""
    if isinstance(doc, dict) and doc:
        for key, value in doc.items():
            yield from _leaves(value, (*path, key))
    else:
        yield ".".join(path)


def _policy() -> dict:
    return json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))


def _env_files() -> list[Path]:
    files = [path for top in ("core", "hostd", "gateway") for path in (ROOT / top).rglob("*")
             if path.suffix in (".py", ".go") and not path.name.endswith("_test.go") and "testdata" not in path.parts]
    return files + [path for path in COMPOSE if path.exists()]


def sources() -> dict[str, set[str]]:
    env = {name for path in _env_files() for name in ENV_NAME.findall(path.read_text(encoding="utf-8", errors="replace"))}
    return {
        "setting": {f"setting:{key}" for key in settings_store.registry()},
        "policy": {f"policy:{key}" for key in _leaves(_policy())},
        "env": {f"env:{name}" for name in env},
    }


def _claimed_by_limits() -> dict[str, str]:
    """Env knobs a `Limit` row's `running` names: classified by that row (an `env:` row is its own knob)."""
    return {f"env:{rule.running.env}": key for key, rule in surface.TABLE.items()
            if isinstance(rule, surface.Limit) and rule.running and key != f"env:{rule.running.env}"}


def _classification(name: str) -> list[str]:
    claimed = _claimed_by_limits()
    return ([name] if name in surface.TABLE else []) + ([claimed[name]] if name in claimed else [])


@pytest.mark.parametrize("source", ["setting", "policy", "env"])
def test_every_name_has_exactly_one_classification(source):
    names = sources()[source]
    assert names, f"the {source} source enumerated nothing"
    missing = sorted(name for name in names if not _classification(name))
    twice = {name: got for name in sorted(names) if len(got := _classification(name)) > 1}
    assert not missing, f"unclassified: add each to core/settings/surface.TABLE as a control, a limit or an internal: {missing}"
    assert not twice, f"classified more than once: {twice}"


def test_every_rule_classifies_something():
    every = set().union(*sources().values())
    routing = json.loads((ROOT / "config" / "routing.json").read_text(encoding="utf-8"))
    every |= {f"routing:{key}" for key in _leaves(routing)}
    dead = sorted(key for key in surface.TABLE if key not in every)
    assert not dead, f"rules that match nothing: {dead}"
    for name, row in _claimed_by_limits().items():
        assert name in every, f"{row} reads {name}, which nothing in core/, hostd/, gateway/ or compose reads"


def test_a_running_default_is_the_code_s_own():
    """The default a Limits row prints is the number the service uses when its knob is unset."""
    from core.agent import bash
    from core.inference import attempt
    from core import runtime
    from hostd import spend

    edge = (ROOT / "gateway" / "internal" / "outbound" / "config.go").read_text(encoding="utf-8")
    go = {env: int(eval(default.replace("_", ""))) for env, default in  # noqa: S307 - literals from our own source
          re.findall(r'\{"\w+", "(OPENASSIST_EDGE_\w+)", ([0-9_<> ]+), "\w+"\}', edge)}
    want = {"OPENASSIST_BASH_SECONDS": bash.DEFAULT_BASH_SECONDS,
            "OPENASSIST_CHAIN_ATTEMPT_S": runtime.DEFAULT_CHAIN_POOL_S / attempt.POOL_SHARE,
            "OPENASSIST_CHAIN_STRIKES": attempt.DEFAULT_STRIKES,
            "OPENASSIST_JOBS_SHARE_OF_DAY": spend.JOBS_SHARE_DEFAULT, **go}
    for key, rule in surface.TABLE.items():
        if isinstance(rule, surface.Limit) and rule.running:
            assert rule.running.service in surface.SERVICES, key
            assert rule.running.env in want, f"{key}: no known default for {rule.running.env}"
            assert rule.running.default == want[rule.running.env], key


def test_a_control_is_drawn_in_the_frontend():
    text = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "frontend" / "src").rglob("*")
                     if path.suffix in (".ts", ".tsx") and ".test." not in path.name)
    absent = [f"{key} -> {rule.where}" for key, rule in surface.TABLE.items()
              if isinstance(rule, surface.Control) and not re.search(rf"[\"'`]{re.escape(rule.where)}[\"'`]", text)]
    assert not absent, f"a control whose marker no surface carries: {absent}"


def test_a_secret_shaped_name_is_only_ever_internal():
    for name in sorted(set().union(*sources().values())):
        bare = name.split(":", 1)[1]
        shaped = SECRET_SHAPED.search(bare) if name.startswith("env:") else SECRET_WORD.search(bare.lower())
        if shaped:
            got = _classification(name)
            assert all(isinstance(surface.TABLE[key], surface.Internal) for key in got), f"{name} is secret-shaped and not internal"


def test_a_limit_row_is_complete_and_the_route_serves_exactly_them():
    policy = set(_leaves(_policy()))
    for key, rule in surface.TABLE.items():
        if not isinstance(rule, surface.Limit):
            continue
        assert key.startswith(("policy:", "routing:", "env:")), key
        if key.startswith("env:"):
            assert rule.running and rule.running.env == key.removeprefix("env:"), key
        if key.startswith("policy:"):
            assert key.removeprefix("policy:") in policy, key
        assert rule.group in surface.GROUPS and rule.unit in UNITS, key
        assert rule.label and "_" not in rule.label and "." not in rule.label, key
        if rule.range_at:
            assert rule.range_at in {".".join(p) for p in _range_paths(_policy())}, key
    assert list(bounds.SERVED) == [key for key, _ in surface.limits()]
    assert set(bounds.LABELS) == set(bounds.SERVED)


def _range_paths(doc, path=()):
    if isinstance(doc, dict):
        for key, value in doc.items():
            yield from _range_paths(value, (*path, key))
    elif isinstance(doc, list) and len(doc) == 2:
        yield path


def test_no_control_yet_rows_say_so():
    """The settings that should be controls and are not yet: each names its follow-up, so the PR that adds one flips it."""
    pending = sorted(key for key, rule in surface.TABLE.items()
                     if isinstance(rule, surface.Internal) and rule.why.startswith(surface.NO_CONTROL_YET))
    assert "setting:assistant.avatar" in pending
    for key in pending:
        assert "a later change adds" in surface.TABLE[key].why, f"{key} names no follow-up"


def test_the_five_the_console_pass_drew_are_controls():
    """Sign-out aside, the settings pass drew a control for each of these; none may slip back to an internal."""
    for key in ("setting:chat.mode", "setting:subagents.slots", "setting:assistant.tz",
                "env:OPENASSIST_TZ", "env:OPENASSIST_SCHEDULE_OVERLAY"):
        assert isinstance(surface.TABLE[key], surface.Control), key
