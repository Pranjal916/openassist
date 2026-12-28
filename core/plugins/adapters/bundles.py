"""A package's skills between install and the owner's tap: staged under `<data>/plugin-skills/<job>/<name>` and hashed, so accept registers
a bundle only if the folder still hashes to what the card was made from.

Only the console writes here, and paths were already held to plain names. Staging is cleared when its card ends (answered, declined, a
failed install, or a withdrawn or expired card at the next install, the hourly sweep, or console start). `scripts/` is staged and hashed but
never registered. In compose the folder is on the console-only `skills` volume; elsewhere the agent can write it, so
everything acts through a
handle opened without following links (`rootfd`): a planted link stops the install and removes nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from core import datadir
from core.plugins.domain.package import Skill
from core.plugins.domain.skill import Bundle
from core.skills import bundled as bundled_mod
from core.skills import frontmatter, registry
from core.util import rootfd, shape

__all__ = ["StagedBundles", "asks_always", "asked_tools"]


def _front(text: str) -> list[str]:
    """The frontmatter's lines, as `core.agent.context.skillblock` reads them: from an opening `---` to the next."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    out = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        out.append(line)
    return out


def asks_always(text: str) -> bool:
    """Does the frontmatter name `always:`, in any case and with any value? Such a skill would ride every turn's prompt; a package's may not."""
    return any(line.partition(":")[1] and line.partition(":")[0].strip().lower() == "always" for line in _front(text))


def asked_tools(text: str) -> tuple[str, ...] | None:
    """The `allowed-tools` the frontmatter names, or None when it names none (then the plugin's own tools, `adapters/skills.narrowed`)."""
    match = frontmatter.FENCE.match(text)
    asked = frontmatter.parse(match.group(1)).get("allowed-tools") if match else None
    return tuple(asked.replace(",", " ").split()) if isinstance(asked, str) and asked.strip() else None


def staging_root() -> Path:
    """Where bundles are staged: the one place accept reads them from, whatever a card's `Bundle.path` says."""
    return datadir.skills_dir("staging", "plugin-skills")


class StagedBundles:
    """Where the skills of a package are staged between the install and the owner's tap (`adapters/bundles.py`), on the console's own disk."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    def _where(self) -> Path:
        return self._root or staging_root()

    def stage(self, job: str, files: Mapping[str, bytes], skills: Sequence[Skill]) -> tuple[Bundle, ...]:
        """Write each skill's folder out of the package's files and hash it: the bundles accept registers. `OSError` if they cannot be written."""
        root = self._where()
        shape.ensure_folder(root)
        made = []
        try:
            with rootfd.opened(root) as fd:
                if fd is None:
                    raise OSError("the folder skills are staged in is not a plain folder")
                for skill in skills:
                    held = {path.removeprefix(f"skills/{skill.name}/"): body for path, body in files.items() if path.startswith(f"skills/{skill.name}/")}
                    for path, body in held.items():
                        rootfd.write(fd, [job, skill.name, *path.split("/")], body)
                    text = held.get("SKILL.md", b"").decode("utf-8", errors="replace")
                    made.append(Bundle(skill.name, str(root / job / skill.name), bundled_mod.digest_of(held), skill.loaded, text,
                                       asks_always(text), asked_tools(text), *registry.review(registry.bundle_text(held))))
        except OSError:
            self.clear(job)
            raise
        return tuple(made)

    def clear(self, job: str) -> None:
        """Remove what `job` staged; none staged is fine. Never raises."""
        with rootfd.opened(self._where()) as fd:
            if fd is not None:
                rootfd.remove(fd, job)

    def keep(self, jobs: Collection[str]) -> None:
        """Remove what any job but `jobs` staged. Never raises."""
        with rootfd.opened(self._where()) as fd:
            if fd is not None:
                for name in rootfd.children(fd):
                    if name not in jobs:
                        rootfd.remove(fd, name)

    def clear_all(self) -> None:
        self.keep(())
