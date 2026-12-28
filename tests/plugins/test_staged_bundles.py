"""`StagedBundles`: what a package's skills are staged as between the install and the owner's tap."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.plugins.adapters.bundles import StagedBundles
from core.plugins.domain.package import Skill


def policy(tmp_path: Path) -> Path:
    """A volume the console owns, with the two folders the sweep once removed."""
    root = tmp_path / "policy"
    for name in ("plugins", "pending"):
        (root / name).mkdir(parents=True)
        (root / name / "keep.json").write_text("{}", encoding="utf-8")
    return root


def linked(tmp_path: Path, target: Path) -> Path:
    link = tmp_path / "plugin-skills"
    link.symlink_to(target, target_is_directory=True)
    return link


def survives(root: Path) -> bool:
    return all((root / name / "keep.json").exists() for name in ("plugins", "pending"))


def skill(name: str = "triage") -> Skill:
    return Skill(name=name, loaded=True)


def test_the_sweep_removes_the_jobs_nobody_waits_for_and_keeps_the_ones_a_card_waits_for(tmp_path):
    staged = StagedBundles(tmp_path / "staged")
    for job in ("aaaa", "bbbb", "cccc"):
        staged.stage(job, {"skills/triage/SKILL.md": b"---\nname: triage\n---\n"}, [skill()])
    staged.keep({"bbbb"})
    assert sorted(p.name for p in (tmp_path / "staged").iterdir()) == ["bbbb"]


def test_a_sweep_of_a_root_that_is_a_link_removes_nothing_under_the_target(tmp_path):
    """`ln -s /policy /data/plugin-skills`, then the hourly sweep keeps no job named `plugins` or `pending`."""
    volume = policy(tmp_path)
    StagedBundles(linked(tmp_path, volume)).keep(set())
    assert survives(volume)


def test_a_clear_through_a_root_that_is_a_link_removes_nothing_under_the_target(tmp_path):
    volume = policy(tmp_path)
    staged = StagedBundles(linked(tmp_path, volume))
    staged.clear("plugins")
    staged.clear_all()
    assert survives(volume)


def test_a_link_planted_at_a_job_name_is_not_followed_by_the_sweep(tmp_path):
    root, outside = tmp_path / "staged", policy(tmp_path)
    root.mkdir()
    (root / "evil").symlink_to(outside / "plugins", target_is_directory=True)
    StagedBundles(root).keep(set())
    assert survives(outside)


def test_staging_through_a_root_that_is_a_link_writes_nothing_outside_and_stops_the_install(tmp_path):
    volume = policy(tmp_path)
    before = sorted(p.name for p in volume.iterdir())
    with pytest.raises(OSError):
        StagedBundles(linked(tmp_path, volume)).stage("aaaa", {"skills/triage/SKILL.md": b"x"}, [skill()])
    assert sorted(p.name for p in volume.iterdir()) == before


def test_a_file_that_would_leave_its_skills_folder_is_refused_and_takes_back_what_was_staged(tmp_path):
    root = tmp_path / "staged"
    with pytest.raises(OSError):
        StagedBundles(root).stage("aaaa", {"skills/triage/SKILL.md": b"x", "skills/triage/../../outside": b"y"}, [skill()])
    assert not (root / "aaaa").exists() and not (tmp_path / "outside").exists()


def test_a_staged_folder_hashes_and_a_nested_file_lands_where_it_is_named(tmp_path):
    root = tmp_path / "staged"
    (made,) = StagedBundles(root).stage("aaaa", {"skills/triage/SKILL.md": b"---\nname: triage\n---\n", "skills/triage/refs/a.md": b"a"}, [skill()])
    assert (Path(made.path) / "refs" / "a.md").read_bytes() == b"a" and os.path.samefile(made.path, root / "aaaa" / "triage")
    assert made.sha256


def test_the_recorded_hash_is_of_the_bytes_the_install_held_and_not_of_the_folder_read_back(tmp_path):
    """The card is made from the files in memory, so the hash that accept compares the folder against is theirs."""
    from core.skills import bundled as bundled_mod

    files = {"skills/triage/SKILL.md": b"---\nname: triage\n---\n", "skills/triage/refs/a.md": b"a", "skills/other/SKILL.md": b"not this skill's"}
    (made,) = StagedBundles(tmp_path / "staged").stage("aaaa", files, [skill()])
    assert made.sha256 == bundled_mod.digest_of({"SKILL.md": b"---\nname: triage\n---\n", "refs/a.md": b"a"})
    assert made.path == str(tmp_path / "staged" / "aaaa" / "triage")
