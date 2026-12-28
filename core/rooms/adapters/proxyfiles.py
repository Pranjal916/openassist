"""The files a room's smokescreen is started with (`engine.py` puts them in the proxy before it starts it)."""

from __future__ import annotations

import io
import tarfile

from core.workload import egress
from core.workload.lan import Lan

__all__ = ["files"]


def files(hosts: tuple[str, ...], lan: tuple[Lan, ...] = ()) -> bytes:
    """The proxy's config and ACL as a tar for `put_archive("/")`; its directories are made here because the
    image is `scratch` and has none. `lan` is this room's own and reaches no other room's files."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name in ("etc", "etc/smokescreen"):
            folder = tarfile.TarInfo(name)
            folder.type, folder.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(folder)
        for path, text in ((egress.CONFIG_PATH, egress.config(lan)), (egress.ACL_PATH, egress.acl(hosts, lan))):
            data = text.encode()
            member = tarfile.TarInfo(path.lstrip("/"))
            member.size, member.mode = len(data), 0o444
            tar.addfile(member, io.BytesIO(data))
    return archive.getvalue()
