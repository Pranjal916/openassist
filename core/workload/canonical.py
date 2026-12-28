"""The one canonical encoding and the one hash of it, for everything the plugin store seals, tickets or pins.

A spec's identity digest, a store file's seal, a checked entry's source digest, the tools pin and the key a build is recorded under
in the rooms broker's journal are each the sha256 of a value's canonical JSON: sorted keys, no whitespace. The plugin store and the
rooms broker both hash with these two functions, so neither imports the other to agree on a digest.
"""

from __future__ import annotations

import json
from typing import Any
from core.util.fingerprint import sha256_hex

__all__ = ["canonical", "sha256_of"]


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def sha256_of(value: Any) -> str:
    return sha256_hex(canonical(value))
