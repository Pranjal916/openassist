"""A spec's identity digest: the seal over its canonical JSON (`core.workload.canonical`) and the check that a spec still carries it."""

from __future__ import annotations

from dataclasses import replace

from core.plugins.domain.workload_spec import WorkloadSpec
from core.workload.canonical import sha256_of

__all__ = ["SpecError", "intact", "seal"]


class SpecError(ValueError):
    """No spec can be made, or the owner's edit of one is not a narrowing. The message is a sentence for the owner and never echoes a value a
    manifest field may have held. The rooms broker's own refusal of a request is `core.workload.spec.RoomSpecError`."""


def seal(spec: WorkloadSpec) -> WorkloadSpec:
    """`spec` with its identity digest: the sha256 of its canonical JSON without that digest field, so the digest covers every
    other field, `pins` and `narrows` included."""
    body = spec.to_dict()
    del body["identity"]["digest"]
    return replace(spec, identity=replace(spec.identity, digest=sha256_of(body)))


def intact(spec: WorkloadSpec) -> bool:
    """Whether the spec still hashes to the digest it carries: false for a file edited by hand."""
    return seal(spec).identity.digest == spec.identity.digest
