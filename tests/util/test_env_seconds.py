"""`_env_seconds` rejects what its docstring says it rejects."""

from __future__ import annotations

from core import runtime as runtime_mod


def _first_token_with(monkeypatch, raw: str) -> float:
    monkeypatch.setenv(runtime_mod.FIRST_TOKEN_ENV, raw)
    return runtime_mod.first_token_s()


def test_env_seconds_rejects_inf_to_the_default(monkeypatch):
    """Fails before the isfinite guard: `inf` read back as the deadline itself."""
    assert _first_token_with(monkeypatch, "inf") == runtime_mod.DEFAULT_FIRST_TOKEN_S


def test_env_seconds_rejects_negative_inf_to_the_default(monkeypatch):
    """`-inf` was already defaulted (`> 0` is False); pinned so the isfinite rewrite cannot regress it."""
    assert _first_token_with(monkeypatch, "-inf") == runtime_mod.DEFAULT_FIRST_TOKEN_S


def test_env_seconds_nan_stays_defaulted(monkeypatch):
    """NaN stays defaulted as today — the isfinite change must not alter it."""
    assert _first_token_with(monkeypatch, "nan") == runtime_mod.DEFAULT_FIRST_TOKEN_S


def test_env_seconds_accepts_a_finite_positive(monkeypatch):
    """The happy path: a finite positive value still reads back."""
    assert _first_token_with(monkeypatch, "2.5") == 2.5
