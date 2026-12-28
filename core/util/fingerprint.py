"""The Python half of the gateway's argument fingerprint (`gateway/internal/digest.InputSHA256`).

The gateway checks at spend time that a resumed call is the one a human approved. An owner who amends
the arguments mints a fingerprint here, at decide time, which the gateway later recomputes over the
re-issued arguments; so this must produce byte-identical canonical JSON to Go's `encoding/json.Marshal`
on a decoded `map[string]any`, or the owner's edit refuses itself. The parity is pinned by
`gateway/testdata/input-fingerprint.json`, read by `tests/contract/test_input_fingerprint_lockstep.py`
and `gateway/internal/digest/lockstep_test.go`.

Where the encoders cannot agree (floats past their differing exponent thresholds, integers beyond
2**53), `refuse()` names the value and the amendment is declined: a fingerprint that might match
would fail as "the model went rogue".
"""

from __future__ import annotations

import hashlib
import json
import math

__all__ = ["input_sha256", "canonical_json", "sha256_hex", "UnfingerprintableInput"]


def sha256_hex(data: str | bytes, errors: str = "strict") -> str:
    """The lowercase hex SHA-256 of `data`, the one digest helper: a str is hashed as its UTF-8 bytes, encoded with `errors`."""
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8", errors)).hexdigest()


class UnfingerprintableInput(ValueError):
    """A value whose canonical encoding Go and Python would not agree on."""


#: Integers at or beyond 2**53 do not survive Go's decode-to-float64 unchanged.
_EXACT_INT_BOUND = 1 << 53


def _check_number(value, path: str) -> None:
    """The numeric refusals, which are the whole reason `_check` exists — every other
    JSON type prints identically under the two encoders."""
    if isinstance(value, int):
        if abs(value) >= _EXACT_INT_BOUND:
            raise UnfingerprintableInput(
                f"{path}: {value} is too large to fingerprint exactly — Go decodes "
                "JSON numbers to float64, which rounds it. Send it as a string.")
        return
    if math.isnan(value) or math.isinf(value):
        raise UnfingerprintableInput(f"{path}: {value} is not a JSON number")
    if value == 0 and math.copysign(1, value) < 0:
        raise UnfingerprintableInput(f"{path}: -0.0 prints as -0 in Go and 0 here — send 0.")
    if value == int(value):
        # Integral floats become ints in `_normalise`; beyond 2**53 Python's int() and Go's shortest
        # decimal spell the value differently.
        if abs(value) >= _EXACT_INT_BOUND:
            raise UnfingerprintableInput(
                f"{path}: {value!r} is too large to fingerprint exactly — "
                "send it as a string.")
        return
    if "e" in repr(abs(value)):
        # Non-integral outside Python's plain-decimal zone: the exponent thresholds differ.
        raise UnfingerprintableInput(
            f"{path}: {value!r} would print differently in Go and Python — "
            "send it as a string, or as an integer if it is one.")


def _check(value, path: str) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        _check_number(value, path)
        return
    if isinstance(value, str):
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _check(item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise UnfingerprintableInput(f"{path}: key {k!r} is not a string")
            _check(v, f"{path}.{k}")
        return
    raise UnfingerprintableInput(f"{path}: {type(value).__name__} is not a JSON value")


def _normalise(value):
    """Integral floats become ints, so `2.0` prints as Go prints float64(2): `2`."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value == int(value):
        return int(value)
    if isinstance(value, list):
        return [_normalise(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalise(v) for k, v in value.items()}
    return value


def canonical_json(value) -> str:
    """The bytes `encoding/json.Marshal` would produce for this decoded value: sorted keys at every
    depth, compact separators, raw UTF-8, then Go's three HTML escapes and the two JS line separators,
    which Python's encoder leaves alone."""
    _check(value, "input")
    encoded = json.dumps(_normalise(value), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    for raw, escaped in (("&", "\\u0026"), ("<", "\\u003c"), (">", "\\u003e"),
                         ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        encoded = encoded.replace(raw, escaped)
    return encoded


def input_sha256(tool: str, input_map: dict, ns: str, cwd: str) -> str:
    """Mirror of `digest.InputSHA256`: sha256 over `tool NUL ns NUL cwd NUL canonical(input)`.

    `ns` and `cwd` are in the hash because the same arguments mean different things in different
    places; an approval bound to the arguments alone would authorise every place the call could point.
    They are required: a forgotten one would mint a fingerprint the gateway never matches.
    A call with no arguments hashes `{}` (`None` and `{}` are the same call), as on the Go side.
    """
    encoded = canonical_json(input_map) if input_map else "{}"
    prefix = f"{tool}\x00{ns}\x00{cwd}\x00"
    return hashlib.sha256(prefix.encode() + encoded.encode()).hexdigest()
