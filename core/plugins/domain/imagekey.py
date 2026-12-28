"""The key the rooms broker holds a plugin's image under (`openassist-image:<key>`), in one place for the broker, which names the image a room
runs by it, and the console, which removes the image with the plugin that no other plugin shares it with."""

from __future__ import annotations

from core.plugins.domain.image import ImageKind
from core.plugins.domain.workload_spec import WorkloadSpec

__all__ = ["image_key"]


def image_key(spec: WorkloadSpec) -> str | None:
    """An `oci` image's digest without its `sha256:`, a built image's closure (`pins.closure`, the tree hash the broker reported). `None`
    when the spec names no image or pins nothing: the broker starts nothing for it either."""
    if spec.image is None or spec.pins is None:
        return None
    return spec.image.digest.removeprefix("sha256:") if spec.image.kind is ImageKind.OCI else spec.pins.closure
