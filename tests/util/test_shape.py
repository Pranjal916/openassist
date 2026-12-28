"""`shape`: what a service creates on a volume is what `deploy/volume-init.py` would have made it."""

from __future__ import annotations

import fcntl
import os
import stat

import pytest

from core.util import rootfd, shape

#: A volume's top, by the row of `deploy/uids.table` it stands for: the folder mode (setgid is the initializer's, and a folder's own group bits are all `shape` reads).
VOLUMES = {"state": 0o770, "policy": 0o750, "anchor": 0o700}
FOLDER_AND_FILE = {"state": (0o770, 0o660), "policy": (0o750, 0o640), "anchor": (0o700, 0o600)}


@pytest.fixture(autouse=True)
def the_services_umask():
    was = os.umask(0o007)
    yield
    os.umask(was)


def top(tmp_path, volume):
    root = tmp_path / volume
    root.mkdir()
    root.chmod(VOLUMES[volume])
    return root


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.mark.parametrize("volume", VOLUMES)
def test_ensure_folder_makes_every_missing_folder_in_the_shape_of_the_one_it_goes_into(tmp_path, volume):
    root = top(tmp_path, volume)
    shape.ensure_folder(root / "staging" / "plugin-skills")
    assert (mode(root / "staging"), mode(root / "staging" / "plugin-skills")) == (FOLDER_AND_FILE[volume][0],) * 2


@pytest.mark.parametrize("volume", VOLUMES)
def test_a_lock_file_is_made_in_the_shape_of_its_folder_and_locks(tmp_path, volume):
    root = top(tmp_path, volume)
    with shape.open_lock(root / "ledger.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert lock.mode == "ab+" or lock.readable()
    assert mode(root / "ledger.lock") == FOLDER_AND_FILE[volume][1]


@pytest.mark.parametrize("volume", VOLUMES)
def test_rootfd_makes_folders_and_files_in_the_shape_of_the_folder_it_holds(tmp_path, volume):
    root = top(tmp_path, volume)
    folder, file = FOLDER_AND_FILE[volume]
    with rootfd.opened(root) as fd:
        rootfd.make(fd, "made")
        rootfd.write(fd, ["written", "deeper", "file.txt"], b"x")
        os.close(rootfd.open_file(fd, ["opened", "file.txt"], os.O_WRONLY | os.O_CREAT | os.O_EXCL))
        os.close(rootfd.open_file(fd, [".marker"], os.O_WRONLY | os.O_CREAT | os.O_EXCL))
    assert [mode(root / name) for name in ("made", "written", "written/deeper", "opened")] == [folder] * 4
    assert [mode(root / name) for name in ("written/deeper/file.txt", "opened/file.txt", ".marker")] == [file] * 3


def test_a_mode_the_caller_names_is_the_callers(tmp_path):
    root = top(tmp_path, "policy")
    with rootfd.opened(root) as fd:
        os.close(rootfd.open_file(fd, ["shared"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    assert mode(root / "shared") == 0o660


#: Every folder a volume's tree might be: the three rows of the table, and the shapes a folder could have been left in (group read only, group search only, group write
#: without read, open to others).
PARENTS = (0o770, 0o750, 0o700, 0o740, 0o710, 0o720, 0o755, 0o775, 0o777)


@pytest.mark.parametrize("umask", (0o000, 0o002, 0o007, 0o022))
@pytest.mark.parametrize("parent", PARENTS)
def test_nothing_is_made_wider_than_the_folder_it_goes_into_whatever_the_umask(tmp_path, parent, umask):
    """The umask only narrows what is asked for, so the modes asked for are the ceiling."""
    root = tmp_path / "volume"
    root.mkdir()
    root.chmod(parent)
    os.umask(umask)
    shape.ensure_folder(root / "folder" / "deeper")
    with shape.open_lock(root / "ledger.lock"):
        pass
    with rootfd.opened(root) as fd:
        rootfd.make(fd, "made")
        rootfd.write(fd, ["written", "file.txt"], b"x")
        os.close(rootfd.open_file(fd, ["opened", "file.txt"], os.O_WRONLY | os.O_CREAT | os.O_EXCL))
    beyond = ~parent & 0o077
    for name in ("folder", "folder/deeper", "made", "written", "opened"):
        assert mode(root / name) & beyond == 0, f"{name} is {mode(root / name):04o} in a {parent:04o} folder"
    for name in ("ledger.lock", "written/file.txt", "opened/file.txt"):
        assert mode(root / name) & (beyond | 0o111) == 0, f"{name} is {mode(root / name):04o} in a {parent:04o} folder"
    if not parent & 0o020:
        assert [mode(root / n) & ~0o755 for n in ("folder", "made")] == [0, 0]
        assert [mode(root / n) & ~0o644 for n in ("ledger.lock", "written/file.txt")] == [0, 0]


@pytest.mark.parametrize(("parent", "made"), [
    (0o770, (0o770, 0o660)), (0o750, (0o750, 0o640)), (0o700, (0o700, 0o600)),
    (0o740, (0o740, 0o640)),      # group may only read: nothing is made searchable by the group
    (0o710, (0o710, 0o600)),      # group may only search: nothing is made readable by it
    (0o755, (0o755, 0o644)), (0o775, (0o775, 0o664)),
])
def test_what_is_asked_for_is_the_shape_cut_to_the_folders_own_bits(tmp_path, parent, made):
    root = tmp_path / "volume"
    root.mkdir()
    root.chmod(parent)
    assert shape.modes(root) == made
