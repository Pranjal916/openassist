"""`rootfd`: acting inside a directory the agent can write without following a link it planted."""

from __future__ import annotations

import os

import pytest

from core.util import rootfd


def folder(root, name, keep="x"):
    (root / name).mkdir(parents=True)
    (root / name / "file").write_text(keep, encoding="utf-8")
    return root / name


def test_a_plain_folder_inside_the_root_is_removed_with_what_it_holds(tmp_path):
    root = tmp_path / "root"
    folder(root, "gone")
    kept = folder(root, "kept")
    with rootfd.opened(root) as fd:
        assert fd is not None and sorted(rootfd.children(fd)) == ["gone", "kept"]
        assert rootfd.remove(fd, "gone") is True
    assert not (root / "gone").exists() and (kept / "file").exists()


def test_a_root_that_is_a_link_is_not_opened_and_nothing_under_it_is_removed(tmp_path):
    """`ln -s /policy /data/skills`: the root a path names is now the policy volume."""
    policy = tmp_path / "policy"
    victim = folder(policy, "plugins")
    link = tmp_path / "skills"
    link.symlink_to(policy, target_is_directory=True)
    with rootfd.opened(link) as fd:
        assert fd is None
    assert (victim / "file").exists()


def test_a_root_that_is_missing_or_a_file_is_not_opened(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    for root in (tmp_path / "missing", tmp_path / "file"):
        with rootfd.opened(root) as fd:
            assert fd is None


def test_a_link_at_the_name_is_not_followed_and_not_removed(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    folder(outside, "inner")
    (root / "triage").symlink_to(outside, target_is_directory=True)
    with rootfd.opened(root) as fd:
        assert fd is not None and rootfd.remove(fd, "triage") is False
    assert (outside / "inner" / "file").exists() and (root / "triage").is_symlink()


def test_a_link_below_the_name_is_not_followed(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    folder(root, "triage")
    folder(outside, "inner")
    (root / "triage" / "out").symlink_to(outside, target_is_directory=True)
    with rootfd.opened(root) as fd:
        assert fd is not None and rootfd.remove(fd, "triage") is True
    assert (outside / "inner" / "file").exists() and not (root / "triage").exists()


@pytest.mark.parametrize("name", ["", ".", "..", "../policy", "a/b", "/policy", "bad\0name"])
def test_a_name_that_is_not_a_plain_name_removes_nothing(tmp_path, name):
    root = tmp_path / "root"
    root.mkdir()
    sibling = folder(tmp_path, "policy")
    with rootfd.opened(root) as fd:
        assert fd is not None and rootfd.remove(fd, name) is False
    assert (sibling / "file").exists() and root.is_dir()


def test_the_handle_is_closed_on_leaving(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    with rootfd.opened(root) as fd:
        assert fd is not None
        os.fstat(fd)
    with pytest.raises(OSError):
        os.fstat(fd)


def test_a_file_is_written_by_handle_and_a_link_at_any_name_on_the_way_refuses(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "job").mkdir()
    (root / "job" / "swapped").symlink_to(outside, target_is_directory=True)
    with rootfd.opened(root) as fd:
        assert fd is not None
        rootfd.write(fd, ["job", "skill", "refs", "a.md"], b"a")
        with pytest.raises(OSError):
            rootfd.write(fd, ["job", "swapped", "b.md"], b"b")
        with pytest.raises(OSError):
            rootfd.write(fd, ["job", "skill", "refs", "a.md"], b"again")           # a name is made once
        for bad in (["job", "..", "x"], ["", "x"], [], ["job", "a/b"]):
            with pytest.raises(OSError):
                rootfd.write(fd, bad, b"x")
        rootfd.write(fd, ["job", "skill", "refs", "a.md"], b"over", replace=True)
        with pytest.raises(OSError):
            rootfd.write(fd, ["job", "skill", "nothing.md"], b"x", replace=True)    # replace makes nothing
    assert (root / "job" / "skill" / "refs" / "a.md").read_bytes() == b"over" and list(outside.iterdir()) == []


def test_a_folder_is_made_exclusively_and_a_link_at_the_name_is_taken(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "linked").symlink_to(outside, target_is_directory=True)
    with rootfd.opened(root) as fd:
        assert fd is not None
        rootfd.make(fd, "fresh")
        for name in ("fresh", "linked"):
            with pytest.raises(FileExistsError):
                rootfd.make(fd, name)
        with pytest.raises(OSError):
            rootfd.make(fd, "../escape")
    assert (root / "fresh").is_dir() and not (tmp_path / "escape").exists()


def test_a_folder_is_read_whole_from_the_root_down_and_filled_into_another(tmp_path):
    root = tmp_path / "root"
    (root / "job" / "skill" / "notes").mkdir(parents=True)
    (root / "job" / "skill" / "SKILL.md").write_text("skill", encoding="utf-8")
    (root / "job" / "skill" / "notes" / "a.md").write_text("a", encoding="utf-8")
    (root / "target").mkdir()
    held = rootfd.read_folder(root, ["job", "skill"])
    assert held == {"SKILL.md": b"skill", "notes/a.md": b"a"}
    with rootfd.opened(root) as fd:
        assert fd is not None
        rootfd.fill(fd, "target", held)
        with pytest.raises(OSError):
            rootfd.fill(fd, "target", held)                      # a file is made once
    assert (root / "target" / "notes" / "a.md").read_bytes() == b"a"


def test_a_folder_is_not_read_through_a_link_anywhere_from_the_root_down(tmp_path):
    """The staging root, the job's folder and the skill's folder are each names the agent can replace by a link while the console holds the
    path as a string; the read opens each relative to the one before, so none is followed, and a link inside the folder refuses too."""
    outside = tmp_path / "outside"
    (outside / "skill").mkdir(parents=True)
    (outside / "skill" / "SKILL.md").write_text("the console's own file", encoding="utf-8")
    root = tmp_path / "root"
    (root / "real" / "skill").mkdir(parents=True)
    (root / "real" / "skill" / "SKILL.md").write_text("x", encoding="utf-8")
    (root / "job").symlink_to(outside, target_is_directory=True)            # the job's folder swapped for a link
    with pytest.raises(OSError):
        rootfd.read_folder(root, ["job", "skill"])
    (root / "real" / "skill" / "out").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        rootfd.read_folder(root, ["real", "skill"])                         # a link inside the folder
    (root / "real" / "skill" / "out").unlink()
    (root / "real" / "skill" / "SKILL.md").unlink()
    (root / "real" / "skill" / "SKILL.md").symlink_to(outside / "skill" / "SKILL.md")   # a file that is a link
    with pytest.raises(OSError):
        rootfd.read_folder(root, ["real", "skill"])
    link = tmp_path / "linked-root"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(OSError):
        rootfd.read_folder(link, ["real", "skill"])                          # the root itself a link
    for bad in ([], [".."], ["real", ".."], ["real/skill"], [""]):
        with pytest.raises(OSError):
            rootfd.read_folder(root, bad)
    with pytest.raises(OSError):
        rootfd.read_folder(root, ["nothing", "here"])


def test_a_pipe_in_a_bundle_is_refused_and_does_not_hold_the_read(tmp_path):
    root = tmp_path / "root"
    (root / "job" / "skill").mkdir(parents=True)
    os.mkfifo(root / "job" / "skill" / "SKILL.md")
    with pytest.raises(OSError):
        rootfd.read_folder(root, ["job", "skill"])


def test_a_folder_that_holds_more_than_a_bundle_may_is_refused(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "job" / "skill").mkdir(parents=True)
    (root / "job" / "skill" / "big.bin").write_bytes(b"x" * 100)
    monkeypatch.setattr(rootfd, "MAX_FOLDER_BYTES", 99)
    with pytest.raises(OSError, match="more than a bundle"):
        rootfd.read_folder(root, ["job", "skill"])


def tree(root):
    (root / "people").mkdir(parents=True)
    (root / "a.md").write_text("a", encoding="utf-8")
    (root / "people" / "b.md").write_text("b", encoding="utf-8")
    (root / ".hidden.md").write_text("h", encoding="utf-8")
    return root


def read_all(walker):
    return {path: handle.read() for path, handle in walker}


def test_walk_hands_out_each_regular_file_by_its_posix_path_and_skips_what_keep_drops(tmp_path):
    root = tree(tmp_path / "memory")
    assert read_all(rootfd.walk(root, lambda name, folder: not name.startswith("."))) == {"a.md": b"a", "people/b.md": b"b"}
    assert read_all(rootfd.walk(root)) == {".hidden.md": b"h", "a.md": b"a", "people/b.md": b"b"}


def test_walk_follows_no_link_and_skips_one_rather_than_failing(tmp_path):
    root = tree(tmp_path / "memory")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("SECRET", encoding="utf-8")
    (root / "link.md").symlink_to(outside / "secret.md")
    (root / "dir").symlink_to(outside, target_is_directory=True)
    got = read_all(rootfd.walk(root))
    assert got == {".hidden.md": b"h", "a.md": b"a", "people/b.md": b"b"} and b"SECRET" not in b"".join(got.values())


def test_walk_does_not_open_a_file_swapped_for_a_link_after_the_walk_began(tmp_path):
    """The listing of a folder is taken, a file in it is replaced by a link to a file outside, and the walk reaches it: the open refuses the link."""
    root = tree(tmp_path / "memory")
    (root / "z.md").write_text("z", encoding="utf-8")
    secret = tmp_path / "secret.md"
    secret.write_text("SECRET", encoding="utf-8")
    seen = {}
    for path, handle in rootfd.walk(root):
        seen[path] = handle.read()
        if path == ".hidden.md":                                   # sorted order: the swap happens before `a.md` is opened
            (root / "a.md").unlink()
            (root / "a.md").symlink_to(secret)
            (root / "people" / "b.md").unlink()
            (root / "people").rename(tmp_path / "moved")
            (root / "people").symlink_to(tmp_path / "moved", target_is_directory=True)
    assert b"SECRET" not in b"".join(seen.values()) and "a.md" not in seen and "people/b.md" not in seen


def test_walk_skips_a_pipe_and_does_not_wait_for_it(tmp_path):
    root = tree(tmp_path / "memory")
    os.mkfifo(root / "pipe.md")
    assert read_all(rootfd.walk(root)) == {".hidden.md": b"h", "a.md": b"a", "people/b.md": b"b"}


def test_walk_of_a_root_that_is_a_link_or_missing_is_an_error(tmp_path):
    real = tree(tmp_path / "memory")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    for bad in (link, tmp_path / "missing"):
        with pytest.raises(OSError):
            list(rootfd.walk(bad))


def test_a_file_is_opened_for_append_by_handle_and_a_link_anywhere_on_the_way_refuses(tmp_path):
    root = tmp_path / "audit"
    root.mkdir()
    victim = tmp_path / "policy.json"
    victim.write_text("{}", encoding="utf-8")
    with rootfd.opened(root) as fd:
        assert fd is not None
        out = rootfd.open_file(fd, ["day.jsonl"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, make_folders=False)
        os.write(out, b"one\n")
        os.close(out)
        again = rootfd.open_file(fd, ["day.jsonl"], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        os.write(again, b"two\n")
        os.close(again)
        (root / "link.jsonl").symlink_to(victim)
        (root / "locks").symlink_to(tmp_path, target_is_directory=True)
        with pytest.raises(OSError):
            rootfd.open_file(fd, ["link.jsonl"], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        with pytest.raises(OSError):
            rootfd.open_file(fd, ["locks", "x.lock"], os.O_RDWR | os.O_CREAT)
        with pytest.raises(OSError):
            rootfd.open_file(fd, ["..", "escape"], os.O_WRONLY | os.O_CREAT)
        with pytest.raises(OSError):
            rootfd.open_file(fd, ["new", "x.lock"], os.O_RDWR | os.O_CREAT, make_folders=False)
        made = rootfd.open_file(fd, ["fresh", "x.lock"], os.O_RDWR | os.O_CREAT)
        os.close(made)
    assert (root / "day.jsonl").read_bytes() == b"one\ntwo\n" and victim.read_text(encoding="utf-8") == "{}"
    assert (root / "fresh" / "x.lock").is_file() and not (tmp_path / "x.lock").exists()


def test_a_pipe_at_the_name_is_refused_and_the_open_does_not_wait(tmp_path):
    """`mkfifo` at the day file: an open for writing would wait for a reader while the caller holds its lock. With no reader it fails at once, and with a reader it is refused."""
    import threading

    root = tmp_path / "audit"
    root.mkdir()
    os.mkfifo(root / "day.jsonl")
    outcome: list[str] = []

    def attempt(flags):
        with rootfd.opened(root) as fd:
            try:
                rootfd.open_file(fd, ["day.jsonl"], flags)
                outcome.append("opened")
            except OSError:
                outcome.append("refused")

    for flags in (os.O_WRONLY | os.O_APPEND | os.O_CREAT, os.O_RDWR | os.O_CREAT):
        worker = threading.Thread(target=attempt, args=(flags,), daemon=True)
        worker.start()
        worker.join(timeout=5)
        assert not worker.is_alive(), "the open is waiting on a pipe the agent made"
    assert outcome == ["refused", "refused"]
    reader = os.open(root / "day.jsonl", os.O_RDONLY | os.O_NONBLOCK)         # a reader present: the open succeeds at the kernel, and is still refused here
    try:
        with rootfd.opened(root) as fd, pytest.raises(OSError):
            rootfd.open_file(fd, ["day.jsonl"], os.O_WRONLY | os.O_APPEND)
    finally:
        os.close(reader)
