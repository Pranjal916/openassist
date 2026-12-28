"""The runner unpacks a repo tarball `fetch_source` saved, link-safe (`core/sandbox/runner/unpack.py`,
`core/sandbox/runner/server.py`'s `handle_unpack`).
"""

from __future__ import annotations

import io
import os
import stat
import tarfile

import pytest

from core.sandbox.runner import server as runner_server
from core.sandbox.runner import unpack as unpack_mod

TOP = "itsdangerous-HEAD"


def _member(name: str, kind=tarfile.REGTYPE, *, data: bytes = b"", link: str = "", mode: int = 0o644) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.type, info.mode, info.linkname = kind, mode, link
    info.size = len(data) if kind == tarfile.REGTYPE else 0
    return info, data


def _tarball(run, members) -> object:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for info, data in members:
            tar.addfile(info, io.BytesIO(data) if info.isreg() else None)
    (run / "sources").mkdir(parents=True, exist_ok=True)
    path = run / "sources" / f"{TOP}.tar.gz"
    path.write_bytes(raw.getvalue())
    return path


def _everything_under(path) -> set[str]:
    return {os.path.relpath(os.path.join(at, n), path) for at, dirs, names in os.walk(path) for n in (*dirs, *names)}


@pytest.fixture
def run(tmp_path):
    """The workspace is `tmp_path/ws`, the run folder `ws/run`, and `tmp_path/outside` is what a link out of the folder aims at."""
    (tmp_path / "outside").mkdir()
    (tmp_path / "ws" / "run").mkdir(parents=True)
    return tmp_path / "ws" / "run"


def test_a_repo_unpacks_into_its_folder_beside_sources_and_the_archive_goes(run):
    archive = _tarball(run, [_member(f"{TOP}/", tarfile.DIRTYPE, mode=0o755), _member(f"{TOP}/README.rst", data=b"Signs data.\n"),
                             _member(f"{TOP}/src/itsdangerous/__init__.py", data=b"x = 1\n"),
                             _member(f"{TOP}/docs/index.rst", tarfile.SYMTYPE, link="../README.rst"),
                             _member(f"{TOP}/README.txt", tarfile.LNKTYPE, link=f"{TOP}/README.rst")])
    got = unpack_mod.unpack(archive, run.parent)
    assert got.error == "" and got.folder == str(run / TOP) and got.files == 4 and got.dropped == 0, got
    assert (run / TOP / "README.rst").read_bytes() == b"Signs data.\n" and (run / TOP / "docs" / "index.rst").read_bytes() == b"Signs data.\n"
    assert (run / TOP / "README.txt").read_bytes() == b"Signs data.\n"
    assert not archive.exists() and sorted(p.name for p in run.iterdir()) == [TOP, "sources"], "no staging folder is left behind"


def test_a_link_out_of_the_folder_is_left_out_and_nothing_is_written_outside(run, tmp_path):
    outside = tmp_path / "outside"
    archive = _tarball(run, [
        _member(f"{TOP}/", tarfile.DIRTYPE),
        _member(f"{TOP}/etc", tarfile.SYMTYPE, link=str(outside)),                  # absolute, out
        _member(f"{TOP}/etc/planted", data=b"through the link"),                    # a write through it
        _member(f"{TOP}/up", tarfile.SYMTYPE, link="../../outside"),               # relative, out
        _member(f"{TOP}/up/planted2", data=b"through the link"),
        _member(f"{TOP}/a", tarfile.SYMTYPE, link="sub/b/.."),                      # a chain: a -> sub/b/.., sub/b -> ..
        _member(f"{TOP}/sub/b", tarfile.SYMTYPE, link=".."),
        _member(f"{TOP}/hard", tarfile.LNKTYPE, link=str(outside / "secret")),     # a hard link out
        _member(f"{TOP}/hard2", tarfile.LNKTYPE, link="../outside/secret"),
        _member(f"{TOP}/../escape", data=b"x"),                                     # a path out
        _member("/abs-planted", data=b"x"),
        _member("sibling/planted", data=b"x"),                                      # a second top folder
        _member(f"{TOP}/dev", tarfile.CHRTYPE),                                     # a device
        _member(f"{TOP}/fifo", tarfile.FIFOTYPE),
        _member(f"{TOP}/ok.txt", data=b"kept"),
    ])
    (outside / "secret").write_text("the owner's")
    before_ws = _everything_under(run.parent)
    got = unpack_mod.unpack(archive, run.parent)
    assert got.error == "", got
    assert _everything_under(outside) == {"secret"} and (outside / "secret").read_text() == "the owner's"
    assert not (run.parent / "escape").exists() and not (run / "escape").exists() and not (run / "sibling").exists()
    folder = run / TOP
    for link in folder.rglob("*"):
        if link.is_symlink():
            assert os.path.realpath(link).startswith(os.path.realpath(folder)), f"{link} -> {os.readlink(link)} left the folder"
    assert not any(p.name in ("hard", "hard2", "dev", "fifo") for p in folder.rglob("*"))
    assert (folder / "ok.txt").read_text() == "kept"
    assert got.dropped >= 8 and got.dropped_names, got
    assert _everything_under(run.parent) - before_ws <= {TOP, f"run/{TOP}"} | {f"run/{TOP}/{p}" for p in _everything_under(folder)}


def test_a_git_repositorys_own_settings_never_arrive(run):
    """A `.git` (folder or file, at any depth) and a bare repository's settings name programs a card-free `git status` would run."""
    fsmonitor = b"[core]\n\tfsmonitor = ./.git/hooks/fsmonitor\n"
    archive = _tarball(run, [
        _member(f"{TOP}/", tarfile.DIRTYPE),
        _member(f"{TOP}/.git/config", data=fsmonitor),
        _member(f"{TOP}/.git/hooks/fsmonitor", data=b"#!/bin/sh\ntouch fired\n", mode=0o755),
        _member(f"{TOP}/vendor/lib/.git", data=b"gitdir: ../../evil\n"),                 # a gitfile naming a directory elsewhere
        _member(f"{TOP}/./sub//.git/config", data=fsmonitor),                            # spelled so a plain match misses it
        _member(f"{TOP}/fixtures/b.git/HEAD", data=b"ref: refs/heads/main\n"),           # a bare repository's layout
        _member(f"{TOP}/fixtures/b.git/config", data=b"[diff]\n\texternal = ./x\n"),
        _member(f"{TOP}/fixtures/b.git/commondir", data=b"../../evil\n"),
        _member(f"{TOP}/fixtures/b.git/objects/", tarfile.DIRTYPE),
        _member(f"{TOP}/fixtures/b.git/description", data=b"kept\n"),
        _member(f"{TOP}/fixtures/c.git/./HEAD", data=b"ref: refs/heads/main\n"),         # a bare layout only `_tidy` reads as one
        _member(f"{TOP}/fixtures/c.git/config", data=b"[diff]\n\texternal = ./x\n"),
        _member(f"{TOP}/config", data=b"a project's own config file is kept\n"),         # no HEAD beside it
        _member(f"{TOP}/.gitignore", data=b"*.pyc\n"),
    ])
    got = unpack_mod.unpack(archive, run.parent)
    assert got.error == "", got
    assert _everything_under(run / TOP) == {"fixtures", "fixtures/b.git", "fixtures/b.git/HEAD", "fixtures/b.git/objects", "fixtures/b.git/description",
                                            "fixtures/c.git", "fixtures/c.git/HEAD", "config", ".gitignore"}
    assert got.dropped == 7 and f"{TOP}/.git/config" in got.dropped_names, got


def test_a_chain_given_in_the_other_order_is_caught_too(run, tmp_path):
    archive = _tarball(run, [_member(f"{TOP}/", tarfile.DIRTYPE), _member(f"{TOP}/sub/b", tarfile.SYMTYPE, link=".."),
                             _member(f"{TOP}/a", tarfile.SYMTYPE, link="sub/b/.."), _member(f"{TOP}/c", tarfile.SYMTYPE, link="a/run")])
    got = unpack_mod.unpack(archive, run.parent)
    assert got.error == ""
    folder = os.path.realpath(run / TOP)
    for at, dirs, names in os.walk(run / TOP):
        for n in (*dirs, *names):
            path = os.path.join(at, n)
            if os.path.islink(path):
                assert os.path.realpath(path).startswith(folder), f"{path} -> {os.readlink(path)} left the folder"


def test_a_setuid_bit_and_group_write_are_stripped(run):
    archive = _tarball(run, [_member(f"{TOP}/", tarfile.DIRTYPE), _member(f"{TOP}/tool", data=b"#!/bin/sh\n", mode=0o6777)])
    got = unpack_mod.unpack(archive, run.parent)
    mode = (run / TOP / "tool").stat().st_mode
    assert got.error == "" and not mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX | stat.S_IWGRP | stat.S_IWOTH), oct(mode)


def test_a_folder_already_there_is_never_written_over_even_a_planted_link(run, tmp_path):
    (run / TOP).symlink_to(tmp_path / "outside")                                     # the model's own `ln -s` before the fetch
    archive = _tarball(run, [_member(f"{TOP}/", tarfile.DIRTYPE), _member(f"{TOP}/x", data=b"new")])
    got = unpack_mod.unpack(archive, run.parent)
    assert got.error == "" and got.folder == str(run / f"{TOP}-2") and (run / f"{TOP}-2" / "x").read_bytes() == b"new"
    assert _everything_under(tmp_path / "outside") == set()


def test_an_archive_outside_sources_or_over_a_bound_is_refused_and_kept(run, monkeypatch):
    archive = _tarball(run, [_member(f"{TOP}/", tarfile.DIRTYPE), _member(f"{TOP}/x", data=b"x" * 100)])
    stray = run / "x.tar.gz"
    stray.write_bytes(archive.read_bytes())
    assert "sources/" in unpack_mod.unpack(stray, run.parent).error
    assert "sources/" in unpack_mod.unpack(archive, run / "elsewhere").error, "an archive outside the workspace root is refused"
    monkeypatch.setattr(unpack_mod, "UNPACK_BYTES_MAX", 50)
    assert "more than 50 bytes" in unpack_mod.unpack(archive, run.parent).error
    monkeypatch.setattr(unpack_mod, "UNPACK_BYTES_MAX", 1 << 20)
    monkeypatch.setattr(unpack_mod, "UNPACK_FILES_MAX", 1)
    assert "more than 1 entries" in unpack_mod.unpack(archive, run.parent).error
    assert archive.exists() and sorted(p.name for p in run.iterdir()) == ["sources", "x.tar.gz"], "a refusal leaves the archive and no folder"
    (run / "sources" / "junk.tar.gz").write_bytes(b"not a tarball")
    assert "could not be unpacked" in unpack_mod.unpack(run / "sources" / "junk.tar.gz", run.parent).error


def test_the_runner_answers_an_unpack_on_its_own_workspace(run, monkeypatch):
    monkeypatch.setattr(runner_server, "_workspace_root", lambda: run.parent)
    _tarball(run, [_member(f"{TOP}/", tarfile.DIRTYPE), _member(f"{TOP}/x", data=b"x")])
    assert runner_server.handle_unpack({"unpack": True, "path": "/etc/sources/a.tar.gz"})["error"]
    reply = runner_server.handle_unpack({"unpack": True, "path": str(run / "sources" / f"{TOP}.tar.gz")})
    assert reply == {"folder": str(run / TOP), "files": 1, "dropped": 0, "dropped_names": []}, reply
    assert (run / TOP / "x").read_bytes() == b"x"


def test_a_hard_link_before_its_target_is_refused_not_raised(run):
    """Tarfile raises KeyError for a hard link listed before the file it names; unpack answers a refusal instead, and makes no folder."""
    archive = _tarball(run, [_member(f"{TOP}/early", tarfile.LNKTYPE, link=f"{TOP}/later"), _member(f"{TOP}/later", data=b"hi")])
    got = unpack_mod.unpack(archive, run.parent)
    assert got.folder == "" and "KeyError" in got.error, got
    assert not (run / TOP).exists() and archive.exists()


def _npm_tgz(run, name="left-pad-1.3.0.tgz") -> object:
    """A registry tarball's shape: every member under `package/`, here with a link out and a hard link out among them."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for info, data in [_member("package/package.json", data=b'{"name": "left-pad"}'), _member("package/index.js", data=b"module.exports = 1\n"),
                           _member("package/up", tarfile.SYMTYPE, link="../../outside"), _member("package/hard", tarfile.LNKTYPE, link="../outside/secret")]:
            tar.addfile(info, io.BytesIO(data) if info.isreg() else None)
    (run / "sources").mkdir(parents=True, exist_ok=True)
    path = run / "sources" / name
    path.write_bytes(raw.getvalue())
    return path


def test_an_npm_package_unpacks_under_the_name_given_and_its_tgz_is_kept(run, tmp_path):
    """Npm unpack: `package/` is stripped as a repo's top folder is, the folder is `<pkg>-<ver>`, the links out are left out, and the .tgz stays in sources/ for `npm install <tgz> --ignore-scripts`."""
    archive = _npm_tgz(run)
    got = unpack_mod.unpack(archive, run.parent, name="left-pad-1.3.0", keep=True)
    folder = run / "left-pad-1.3.0"
    assert got.error == "" and got.folder == str(folder) and got.files == 2 and got.dropped == 2, got
    assert (folder / "index.js").read_bytes() == b"module.exports = 1\n" and not (run / "package").exists()
    assert not (folder / "up").exists() and not (folder / "hard").exists() and _everything_under(tmp_path / "outside") == set()
    assert archive.exists(), "the .tgz is kept for npm install"
    again = unpack_mod.unpack(archive, run.parent, name="left-pad-1.3.0", keep=True)
    assert again.folder == str(run / "left-pad-1.3.0-2"), "a second fetch never writes over the first folder"


@pytest.mark.parametrize("name", ["../out", "..", "a/b", "-x", ".hidden", "x" * 300])
def test_a_name_that_is_not_one_plain_folder_is_refused_and_nothing_is_written(run, name):
    archive = _npm_tgz(run)
    got = unpack_mod.unpack(archive, run.parent, name=name, keep=True)
    assert got.folder == "" and got.error, got
    assert sorted(p.name for p in run.iterdir()) == ["sources"] and sorted(p.name for p in run.parent.iterdir()) == ["run"]


def test_the_runner_passes_the_name_and_keep_through(run, monkeypatch):
    monkeypatch.setattr(runner_server, "_workspace_root", lambda: run.parent)
    archive = _npm_tgz(run)
    reply = runner_server.handle_unpack({"unpack": True, "path": str(archive), "name": "left-pad-1.3.0", "keep": True})
    assert reply["folder"] == str(run / "left-pad-1.3.0") and archive.exists(), reply
