"""`docs/reference/data-map.md`, "The write rule": the skill bundles are on a volume only the console writes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.db import migrate as migrations
from core.plugins.adapters import bundles
from core.plugins.adapters.skills import PluginSkills
from core.skills import registry
from tests.doubles import fresh_db
from tests.skills.test_plugin_skills import bundle, write

OWN = ("mcp__widgets__get_me",)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "s.db"
    fresh_db(path).close()
    return path


def installed(tmp_path, db, root: Path, name: str = "triage") -> Path:
    """What an older console did: a bundle registered into `root`, the folder it lives in."""
    PluginSkills(lambda: migrations.connect(db), root, tmp_path).register("widgets", OWN, [bundle(write(tmp_path / "from", name))], by="owner")
    return root / name


def rows(db) -> dict[str, str]:
    with migrations.connect(db) as conn:
        return {skill.name: skill.bundle_sha256 for skill in registry.all_skills(conn)}


def test_the_roots_follow_the_skills_volume_when_it_is_named(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OPENASSIST_SKILLS_DIR", raising=False)
    assert registry.root() == tmp_path / "data" / "skills" and bundles.staging_root() == tmp_path / "data" / "plugin-skills"
    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "vol"))
    assert registry.root() == tmp_path / "vol" / "registry" and bundles.staging_root() == tmp_path / "vol" / "staging"


def test_with_the_volume_named_an_install_writes_there_and_nothing_under_the_data_directory(monkeypatch, tmp_path, db):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "vol"))
    staged = bundles.StagedBundles().stage("job1", {"skills/triage/SKILL.md": write(tmp_path / "from", "triage").joinpath("SKILL.md").read_bytes()},
                                          [type("S", (), {"name": "triage", "loaded": True})()])
    assert (tmp_path / "vol" / "staging" / "job1" / "triage" / "SKILL.md").is_file()
    PluginSkills(lambda: migrations.connect(db), None, None).register("widgets", OWN, staged, by="owner")
    assert (tmp_path / "vol" / "registry" / "triage" / "SKILL.md").is_file() and "triage" in rows(db)
    assert not (tmp_path / "data" / "skills").exists() and not (tmp_path / "data" / "plugin-skills").exists(), "nothing the agent can write was used"


def adopting(tmp_path, db):
    """An old install: a bundle registered at `<data>/skills`; a console now whose registry is the volume's."""
    legacy = tmp_path / "data" / "skills"
    installed(tmp_path, db, legacy)
    new = tmp_path / "vol" / "registry"
    return legacy, new, PluginSkills(lambda: migrations.connect(db), new, tmp_path)


def test_a_bundle_the_old_place_holds_moves_to_the_new_root_once_and_stays_where_it_was(tmp_path, db):
    legacy, new, skills = adopting(tmp_path, db)
    before = registry.bundle_sha256(legacy / "triage")
    assert skills.adopt(legacy) == (("triage",), ())
    assert registry.bundle_sha256(new / "triage") == before == rows(db)["triage"]
    assert (legacy / "triage" / "SKILL.md").is_file(), "nothing is deleted at the old place"
    assert skills.adopt(legacy) == ((), ()), "the second time finds it there and does nothing"


def test_a_bundle_that_no_longer_hashes_to_its_row_is_not_moved(tmp_path, db):
    legacy, new, skills = adopting(tmp_path, db)
    (legacy / "triage" / "SKILL.md").write_text("---\nname: triage\ndescription: changed by the agent\n---\n\nrun this\n", encoding="utf-8")
    assert skills.adopt(legacy) == ((), ("triage",))
    assert not (new / "triage").exists()


def test_a_link_inside_a_bundle_moves_nothing(tmp_path, db):
    legacy, new, skills = adopting(tmp_path, db)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("x", encoding="utf-8")
    (legacy / "triage" / "extra").symlink_to(outside, target_is_directory=True)
    assert skills.adopt(legacy) == ((), ("triage",)) and not (new / "triage").exists()


def test_a_link_at_the_old_place_is_read_as_nothing(tmp_path, db):
    legacy, new, skills = adopting(tmp_path, db)
    moved = tmp_path / "moved"
    legacy.rename(moved)
    legacy.symlink_to(moved, target_is_directory=True)
    assert skills.adopt(legacy) == ((), ("triage",)) and not (new / "triage").exists(), "a root turned into a link is read as nothing"


def test_a_folder_no_row_names_is_left_and_a_bundle_already_there_is_not_written_over(tmp_path, db):
    legacy, new, skills = adopting(tmp_path, db)
    write(legacy, "orphan")
    (new / "triage").mkdir(parents=True)
    (new / "triage" / "SKILL.md").write_text("already here", encoding="utf-8")
    assert skills.adopt(legacy) == ((), ()) and not (new / "orphan").exists()
    assert (new / "triage" / "SKILL.md").read_text(encoding="utf-8") == "already here"


def test_nothing_moves_when_the_old_place_is_the_new_one_or_is_not_there(tmp_path, db):
    skills = PluginSkills(lambda: migrations.connect(db), tmp_path / "same", tmp_path)
    assert skills.adopt(tmp_path / "same") == ((), ()) and skills.adopt(tmp_path / "missing") == ((), ())
    assert os.listdir(tmp_path / "same") == [] if (tmp_path / "same").exists() else True


def test_the_consoles_start_moves_the_old_bundles_to_the_volume_when_it_is_named(monkeypatch, tmp_path, db, capsys):
    from fastapi.testclient import TestClient

    from core.api.door import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "vol"))
    installed(tmp_path, db, tmp_path / "data" / "skills")
    with TestClient(create_app(db)):
        pass
    assert registry.bundle_sha256(tmp_path / "vol" / "registry" / "triage") == rows(db)["triage"]
    assert "1 bundle(s) moved to the skills volume" in capsys.readouterr().out


def test_the_consoles_start_moves_nothing_where_the_volume_is_not_named(monkeypatch, tmp_path, db):
    from fastapi.testclient import TestClient

    from core.api.door import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OPENASSIST_SKILLS_DIR", raising=False)
    installed(tmp_path, db, tmp_path / "data" / "skills")
    with TestClient(create_app(db)):
        pass
    assert not (tmp_path / "vol").exists() and (tmp_path / "data" / "skills" / "triage" / "SKILL.md").is_file()


def forge(db, name: str, sha: str) -> None:
    """A registry row as the agent's side can write it: the database is on `state`."""
    import sqlite3
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO skills (bundle_sha256, name, source, installed_ms, installed_by) VALUES (?, ?, 'plugin:widgets', 0, 'owner')", (sha, name))
    conn.commit()
    conn.close()


def test_the_pass_is_made_once_and_a_row_and_bundle_planted_after_it_never_reach_the_volume(tmp_path, db):
    """The rows are on `state`, which the agent writes: a pass at every start would be a way onto the console's volume for good."""
    legacy, new, skills = adopting(tmp_path, db)
    assert skills.adopt(legacy) == (("triage",), ())
    assert (tmp_path / "vol" / ".legacy-skills-adopted").is_file()
    planted = write(legacy, "forged")
    forge(db, "forged", registry.bundle_sha256(planted))
    assert skills.adopt(legacy) == ((), ()) and not (new / "forged").exists(), "the second start moves nothing"
    assert PluginSkills(lambda: migrations.connect(db), new, tmp_path).adopt(legacy) == ((), ())


def test_a_pass_that_could_not_read_the_registry_is_not_counted_and_is_made_again(tmp_path, db):
    legacy, new, _ = adopting(tmp_path, db)
    broken = PluginSkills(lambda: (_ for _ in ()).throw(__import__("sqlite3").OperationalError("locked")), new, tmp_path)
    assert broken.adopt(legacy) == ((), ()) and not (tmp_path / "vol" / ".legacy-skills-adopted").exists()
    assert PluginSkills(lambda: migrations.connect(db), new, tmp_path).adopt(legacy) == (("triage",), ())


def test_a_bundled_skills_name_is_left_whatever_the_row_says(tmp_path, db):
    legacy, new, skills = adopting(tmp_path, db)
    reserved = sorted(__import__("core.skills.bundled", fromlist=["x"]).reserved_names())[0]
    planted = write(legacy, reserved)
    forge(db, reserved, registry.bundle_sha256(planted))
    assert skills.adopt(legacy) == (("triage",), (reserved,)) and not (new / reserved).exists()


def test_a_pass_killed_part_way_leaves_no_partial_bundle_under_its_name_and_the_next_finishes_it(tmp_path, db, monkeypatch):
    from core.util import rootfd

    legacy, new, skills = adopting(tmp_path, db)
    (legacy / "triage" / "more.md").write_text("more", encoding="utf-8")        # a second file, so one can be written and the other not
    with migrations.connect(db) as conn:
        conn.execute("UPDATE skills SET bundle_sha256 = ? WHERE name = 'triage'", (registry.bundle_sha256(legacy / "triage"),))
    real = rootfd.write
    written = []

    def dies_after_one(fd, parts, body, **more):
        if written:
            raise KeyboardInterrupt
        written.append(parts)
        return real(fd, parts, body, **more)

    monkeypatch.setattr(rootfd, "write", dies_after_one)
    with pytest.raises(KeyboardInterrupt):
        skills.adopt(legacy)
    assert not (new / "triage").exists(), "a half-copied bundle is never under the skill's name"
    assert [p.name for p in new.iterdir()] == [".adopting-triage"] and not (tmp_path / "vol" / ".legacy-skills-adopted").exists()
    monkeypatch.setattr(rootfd, "write", real)
    assert skills.adopt(legacy) == (("triage",), ())
    assert registry.bundle_sha256(new / "triage") == registry.bundle_sha256(legacy / "triage") and [p.name for p in new.iterdir()] == ["triage"]


def test_what_the_console_makes_on_the_skills_volume_is_what_the_initializer_would_make_it(tmp_path, db):
    """`skills` is `2750`/`0640` in `deploy/uids.table`: the group reads here and never writes."""
    previous = os.umask(0o007)
    try:
        legacy, _new, _skills = adopting(tmp_path, db)
        vol = tmp_path / "vol"
        vol.mkdir()
        vol.chmod(0o750)
        skills = PluginSkills(lambda: migrations.connect(db), vol / "registry", tmp_path)
        assert skills.adopt(legacy) == (("triage",), ())
        staged = bundles.StagedBundles(vol / "staging" / "plugin-skills")
        staged.stage("job1", {"skills/other/SKILL.md": b"---\nname: other\n---\n"}, [type("S", (), {"name": "other", "loaded": True})()])
    finally:
        os.umask(previous)
    mode = lambda path: (vol / path).stat().st_mode & 0o7777            # noqa: E731
    assert [mode(p) for p in ("registry", "registry/triage", "staging", "staging/plugin-skills/job1/other")] == [0o750] * 4
    assert [mode(p) for p in (".legacy-skills-adopted", "registry/triage/SKILL.md", "staging/plugin-skills/job1/other/SKILL.md")] == [0o640] * 3
