"""Backup and the staging of a restore (`core.db.backup`)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
from datetime import UTC, datetime

import pytest

from core.db.backup import volumes as volumes_mod
from core.db.backup.folder import MountedFolder
from core.db.backup.volumes import DiskVolumes
from core.db.backup import backup as backing
from core.db.backup import restore as restoring
from core.db.backup.archive import NAME, filename, label_of, member_ok
from core.db.backup.seal import BadSeal, Opener, Sealer
from core.db.backup.folder import FolderError

PASS = "a long enough passphrase"
NOW = 1_793_000_000.0
needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None, reason="`deploy/restore.sh` needs openssl, and so does proving this opens in it")


@pytest.fixture
def world(tmp_path):
    memory, memwrite, policy, folder = (tmp_path / n for n in ("memory", "memwrite", "policy", "folder"))
    for d in (memory / "people", memwrite / "locks", policy / "plugins", folder):
        d.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("I prefer short answers.\n")
    (memory / "people" / "dana.md").write_text("Dana: a colleague.\n")
    (memwrite / "memwrite-1.jsonl").write_text('{"write": 1}\n')
    (policy / "policy-overlay.json").write_text("{}")
    (memory / "link").symlink_to(tmp_path)           # a link out of the volume is never followed or archived
    os.mkfifo(memory / "pipe")                       # nor is anything that is not a file or a folder
    volumes = DiskVolumes({"memory": memory, "memwrite": memwrite, "policy": policy})
    return volumes, MountedFolder(str(folder)), folder, memory


def make(world, passphrase=PASS, now=NOW):
    volumes, folder, _, _ = world
    return backing.make(folder, volumes, passphrase, "demo", now)


def sealed(folder_path, name) -> bytes:
    return (folder_path / name).read_bytes()


def test_the_seal_round_trips_in_chunks_and_a_wrong_passphrase_or_a_plain_file_does_not_open():
    s = Sealer(PASS)
    blob = s.header() + b"".join(s.update(c) for c in (b"a" * 5, b"b" * 33, b"")) + s.finish()
    o = Opener(PASS)
    assert b"".join(o.update(blob[i:i + 7]) for i in range(0, len(blob), 7)) + o.finish() == b"a" * 5 + b"b" * 33
    wrong = Opener("another passphrase")
    with pytest.raises(BadSeal):
        wrong.update(blob)
        wrong.finish()
    with pytest.raises(BadSeal):
        Opener(PASS).update(b"not sealed at all, but long enough to have a header")
    with pytest.raises(BadSeal):
        Opener(PASS).finish()


@needs_openssl
def test_a_file_sealed_here_opens_in_openssl_as_restore_sh_reads_it_and_one_openssl_sealed_opens_here(tmp_path):
    s = Sealer(PASS)
    blob = s.header() + s.update(b"hello " * 1000) + s.finish()
    mine = tmp_path / "mine.enc"
    mine.write_bytes(blob)
    opened = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-pass", f"pass:{PASS}", "-in", str(mine)], capture_output=True, check=True)
    assert opened.stdout == b"hello " * 1000
    theirs = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-pass", f"pass:{PASS}"], input=b"from the script", capture_output=True, check=True).stdout
    o = Opener(PASS)
    assert o.update(theirs) + o.finish() == b"from the script"


def test_a_backup_holds_the_notes_their_write_trail_and_the_rules_and_names_what_it_holds(world):
    _, _, folder, _ = world
    made = make(world)
    assert NAME.fullmatch(made.name) and made.name == "demo-20261026T073320Z.tar.enc"
    assert made.files == {"memory": 2, "memwrite": 1, "policy": 1} and made.bytes == len(sealed(folder, made.name))
    o = Opener(PASS)
    plain = o.update(sealed(folder, made.name)) + o.finish()
    with tarfile.open(fileobj=io.BytesIO(plain)) as tar:
        names = tar.getnames()
    assert {n.split("/")[0] for n in names} == {"memory", "memwrite", "policy"}, "no vault, no state, no audit"
    assert "memory/people/dana.md" in names and "memory/MEMORY.md" in names
    assert not any("link" in n or "pipe" in n for n in names)


def test_a_backup_leaves_out_the_records_that_only_go_one_way(world):
    """Wall: `client-tokens.json` and `job-ledger.json` are on the policy volume, which a backup holds."""
    volumes, _, folder, _ = world
    policy = volumes.roots()["policy"]
    (policy / "client-tokens.json").write_text('{"tokens": [{"id": "a", "digest": "d", "revoked_ms": null}]}')
    (policy / "job-ledger.json").write_text('{"presses": {}, "claims": {}}')
    (policy / "task-terms.json").write_text('{"tasks": []}')
    made = make(world)
    held = _plain(folder, made.name)
    assert not [n for n in held if n.endswith(("client-tokens.json", "job-ledger.json"))]
    assert "policy/policy-overlay.json" in held and "policy/task-terms.json" in held
    assert made.files["policy"] == 2


def test_the_file_is_owner_only_and_a_second_in_the_same_second_is_refused_not_overwritten(world):
    _, _, folder, _ = world
    made = make(world)
    assert stat.S_IMODE((folder / made.name).stat().st_mode) == 0o600
    with pytest.raises(FolderError, match="already there"):
        make(world)


def test_a_short_passphrase_is_refused_and_nothing_is_written(world):
    _, _, folder, _ = world
    with pytest.raises(ValueError, match="8 characters or more"):
        make(world, passphrase="short")
    assert list(folder.iterdir()) == []


def test_a_backup_that_fails_half_way_is_removed(world, monkeypatch):
    _, _, folder, memory = world
    real = backing.tarfile.TarFile.addfile

    def failing(self, info, fileobj=None):
        if info.name.endswith("dana.md"):
            raise OSError(5, "Input/output error")
        return real(self, info, fileobj)
    monkeypatch.setattr(backing.tarfile.TarFile, "addfile", failing)
    with pytest.raises(FolderError, match="did not finish and was removed"):
        make(world)
    assert list(folder.iterdir()) == []


def _plain(folder, name) -> dict[str, bytes]:
    """What the sealed file holds: each regular member's name and bytes."""
    o = Opener(PASS)
    plain = o.update(sealed(folder, name)) + o.finish()
    with tarfile.open(fileobj=io.BytesIO(plain)) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar if m.isreg()}


def _after_archiving(monkeypatch, arc, then):
    """Run `then` right after the archive has measured `arc` and before anything reads it: the moment the agent, which writes the notes, swaps one."""
    real = backing.tarfile.TarFile.gettarinfo

    def measured(self, name=None, arcname=None, fileobj=None):
        info = real(self, name, arcname, fileobj)
        if arcname == arc:
            then()
        return info
    monkeypatch.setattr(backing.tarfile.TarFile, "gettarinfo", measured)


SECRET = b"OPENASSIST_APPROVAL_KEY=TOPSECRET" + b"-padding" * 20


def test_a_note_swapped_for_a_link_while_the_backup_runs_is_not_followed_and_seals_what_it_was(world, monkeypatch):
    """Wall: the notes are the agent's to write."""
    _, _, folder, memory = world
    secret = memory.parent / "environ"
    secret.write_bytes(SECRET)

    def swap():
        (memory / "MEMORY.md").unlink()
        (memory / "MEMORY.md").symlink_to(secret)
    _after_archiving(monkeypatch, "memory/MEMORY.md", swap)
    made = make(world)
    held = _plain(folder, made.name)
    assert held["memory/MEMORY.md"] == b"I prefer short answers.\n", "the note as it was when it was opened"
    assert not any(b"TOPSECRET" in body for body in held.values())


def test_a_folder_swapped_for_a_link_while_the_backup_runs_is_not_walked_through(world, monkeypatch):
    """Wall: the same swap one level up."""
    _, _, folder, memory = world
    (memory / "sub").mkdir()
    (memory / "sub" / "a.md").write_text("a\n")
    (memory / "sub" / "environ").write_text("a note that happens to be called environ\n")
    outside = memory.parent / "elsewhere"
    outside.mkdir()
    (outside / "environ").write_bytes(SECRET)

    def swap():
        (memory / "sub").rename(memory / "sub.moved")
        (memory / "sub").symlink_to(outside)
    _after_archiving(monkeypatch, "memory/sub/a.md", swap)
    made = make(world)
    held = _plain(folder, made.name)
    assert held["memory/sub/environ"] == b"a note that happens to be called environ\n"
    assert not any(b"TOPSECRET" in body for body in held.values())


def test_a_note_that_became_a_link_before_it_was_opened_stops_the_backup_in_the_owners_words_and_leaves_no_file(world, monkeypatch):
    _, _, folder, memory = world
    secret = memory.parent / "environ"
    secret.write_bytes(SECRET)

    def swap():
        (memory / "MEMORY.md").unlink()
        (memory / "MEMORY.md").symlink_to(secret)
    _after_archiving(monkeypatch, "memory/people", swap)            # the folders are measured before the files of their parent are opened
    with pytest.raises(ValueError, match=r"memory/MEMORY\.md changed while it was being read"):
        make(world)
    assert list(folder.iterdir()) == []


def test_a_tree_deeper_than_a_person_makes_one_is_refused_not_walked(world):
    _, _, folder, memory = world
    here = memory
    for _ in range(volumes_mod.DEPTH + 2):
        here = here / "d"
        here.mkdir()
    with pytest.raises(ValueError, match="folders deep"):
        make(world)
    assert list(folder.iterdir()) == []


def test_the_folder_says_why_it_cannot_be_used_in_the_owners_words(tmp_path):
    assert "No backup folder is set up" in MountedFolder(None).unavailable()
    assert "is not a folder in the console" in MountedFolder(str(tmp_path / "nowhere")).unavailable()
    assert MountedFolder(str(tmp_path)).unavailable() is None
    with pytest.raises(FolderError, match="No backup folder is set up"):
        backing.make(MountedFolder(None), DiskVolumes({}), PASS, "x", NOW)


def test_no_name_leaves_the_folder_and_only_a_backups_own_shape_is_listed(world):
    _, folder, path, _ = world
    for bad in ("../x.tar.enc", "a/b.tar.enc", "notes.txt", ""):
        with pytest.raises(FolderError):
            folder.open(bad)
        with pytest.raises(FolderError):
            folder.create(bad)
    (path / "notes.txt").write_text("not a backup")
    (path / "demo-20261026T000000Z.tar.enc").write_bytes(b"x")
    made = make(world)
    assert [e.name for e in folder.entries()] == [made.name, "demo-20261026T000000Z.tar.enc"]


def test_staging_reads_the_file_through_and_says_what_is_in_it_and_changes_nothing_else(world):
    _, folder, path, memory = world
    made = make(world)
    before = sorted(p.name for p in memory.rglob("*"))
    got = restoring.stage(folder, made.name, PASS, NOW + 5, memory)
    assert got.volumes["memory"]["files"] == 2 and set(got.volumes) == {"memory", "memwrite", "policy"}
    assert set(got.checks) == {"memory/MEMORY.md", "memory/people/dana.md"}
    assert sorted(p.name for p in memory.rglob("*")) == before
    assert restoring.staged(folder) == got and got.already == 2, "both notes were on disk as the file has them when it was staged"
    assert stat.S_IMODE((path / ".restore-staged.json").stat().st_mode) == 0o600


def test_a_wrong_passphrase_a_damaged_file_and_a_file_that_is_no_backup_are_one_sentence_and_stage_nothing(world):
    _, folder, path, _ = world
    made = make(world)
    with pytest.raises(ValueError) as wrong:
        restoring.stage(folder, made.name, "not the passphrase", NOW)
    assert str(wrong.value) == restoring.BAD
    data = sealed(path, made.name)
    (path / "demo-20260101T000000Z.tar.enc").write_bytes(data[: len(data) // 2])
    with pytest.raises(ValueError, match=restoring.BAD):
        restoring.stage(folder, "demo-20260101T000000Z.tar.enc", PASS, NOW)
    (path / "demo-20260102T000000Z.tar.enc").write_bytes(b"plain text that is no sealed file")
    with pytest.raises(ValueError, match=restoring.BAD):
        restoring.stage(folder, "demo-20260102T000000Z.tar.enc", PASS, NOW)
    with pytest.raises(ValueError, match="not the name"):
        restoring.stage(folder, "../etc/passwd", PASS, NOW)
    assert restoring.staged(folder) is None


def ok(name, link="", *, hard=False):
    """`member_ok` for a member of the type its link says it is: a hard link, a symbolic one, or a file."""
    return member_ok(name, link, hard=hard, kind=tarfile.LNKTYPE if hard else tarfile.SYMTYPE if link else tarfile.REGTYPE)


def _seal_tar(path, name, members):
    plain = io.BytesIO()
    with tarfile.open(fileobj=plain, mode="w") as tar:
        for member, payload in members:
            tar.addfile(member, io.BytesIO(payload) if payload is not None else None)
    s = Sealer(PASS)
    (path / name).write_bytes(s.header() + s.update(plain.getvalue()) + s.finish())


def _file(name, size=1):
    info = tarfile.TarInfo(name)
    info.size = size
    return info


@pytest.mark.parametrize("name", ["state/openassist.db", "/etc/passwd", "memory/../../etc/passwd", "other/x"])
def test_an_archive_with_a_path_outside_the_volumes_is_not_one_this_build_wrote(world, name):
    _, folder, path, _ = world
    _seal_tar(path, "demo-20260103T000000Z.tar.enc", [(_file(name), b"x")])
    with pytest.raises(ValueError, match=restoring.BAD):
        restoring.stage(folder, "demo-20260103T000000Z.tar.enc", PASS, NOW)


def test_a_link_that_points_out_of_its_volume_is_refused_and_one_inside_is_not(world):
    _, folder, path, _ = world
    out = tarfile.TarInfo("memory/x")
    out.type, out.linkname = tarfile.SYMTYPE, "../../etc/passwd"
    _seal_tar(path, "demo-20260104T000000Z.tar.enc", [(out, None)])
    with pytest.raises(ValueError, match=restoring.BAD):
        restoring.stage(folder, "demo-20260104T000000Z.tar.enc", PASS, NOW)
    inside = tarfile.TarInfo("memory/y")
    inside.type, inside.linkname = tarfile.SYMTYPE, "z"
    _seal_tar(path, "demo-20260105T000000Z.tar.enc", [(inside, None), (_file("memory/z"), b"z")])
    assert restoring.stage(folder, "demo-20260105T000000Z.tar.enc", PASS, NOW).volumes["memory"]["files"] == 1


@pytest.mark.parametrize("kind", [tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE, b"V", b"D"], ids=["fifo", "char device", "block device", "volume label", "dump directory"])
def test_a_member_that_is_no_file_folder_or_link_is_refused_so_a_pipe_cannot_wedge_the_vault_at_restore(world, kind):
    """Only a file, a folder or a link is a member this build wrote."""
    assert member_ok("secrets/.vault-key", kind=kind) is False
    for plain in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.CONTTYPE, tarfile.GNUTYPE_SPARSE, tarfile.DIRTYPE):
        assert member_ok("secrets/.vault-key", kind=plain) is True
    _, folder, path, _ = world
    odd = tarfile.TarInfo("secrets/.vault-key")
    odd.type = kind
    _seal_tar(path, "demo-20260106T000000Z.tar.enc", [(odd, None)])
    with pytest.raises(ValueError, match=restoring.BAD):
        restoring.stage(folder, "demo-20260106T000000Z.tar.enc", PASS, NOW)


def test_a_hard_link_is_read_from_the_root_of_the_archive_as_tar_looks_it_up(world):
    """Wall: `tar -x -C /v` makes a hard link to the name in the archive, from the root."""
    _, folder, path, _ = world
    assert ok("memory/x.md", "secrets/.vault-key") is True, "read from its folder, the old reading"
    assert ok("memory/x.md", "secrets/.vault-key", hard=True) is False
    assert ok("memory/x.md", "../secrets/.vault-key", hard=True) is False
    assert ok("memory/x.md", "memory/../secrets/.vault-key", hard=True) is False
    assert ok("memory/x.md", "/secrets/.vault-key", hard=True) is False
    assert ok("memory/people/b.md", "memory/a.md", hard=True) is True
    assert ok("memory/people/b.md", "memory/a.md") is True and ok("memory/people/b.md", "a.md") is True
    out = tarfile.TarInfo("memory/x.md")
    out.type, out.linkname = tarfile.LNKTYPE, "secrets/.vault-key"
    _seal_tar(path, "demo-20260107T000000Z.tar.enc", [(_file("secrets/.vault-key"), b"k"), (out, None)])
    with pytest.raises(ValueError, match=restoring.BAD):
        restoring.stage(folder, "demo-20260107T000000Z.tar.enc", PASS, NOW)
    inside = tarfile.TarInfo("memory/people/b.md")
    inside.type, inside.linkname = tarfile.LNKTYPE, "memory/a.md"
    _seal_tar(path, "demo-20260108T000000Z.tar.enc", [(_file("memory/a.md"), b"a"), (inside, None)])
    assert restoring.stage(folder, "demo-20260108T000000Z.tar.enc", PASS, NOW).volumes["memory"]["files"] == 1


def test_an_archive_the_script_made_holds_the_vault_as_well_and_is_staged_as_it_is(world):
    _, folder, path, _ = world
    _seal_tar(path, "demo-20260106T000000Z.tar.enc", [(_file("secrets/vault.json"), b"x"), (_file("memory/a.md"), b"a"), (_file("policy/p.json"), b"p"), (_file("memwrite/w"), b"w")])
    got = restoring.stage(folder, "demo-20260106T000000Z.tar.enc", PASS, NOW)
    assert set(got.volumes) == {"secrets", "memory", "policy", "memwrite"}


def test_afterwards_the_files_on_disk_are_compared_with_the_backups_and_the_count_is_the_evidence(world):
    _, folder, _, memory = world
    made = make(world)
    got = restoring.stage(folder, made.name, PASS, NOW)
    assert restoring.verify(got, memory) == restoring.Verified(2, 2, 0, 0)
    held = (memory / "MEMORY.md").stat().st_mtime
    (memory / "MEMORY.md").write_text("changed since\n")
    (memory / "people" / "dana.md").unlink()
    assert restoring.verify(got, memory) == restoring.Verified(2, 0, 1, 1)
    # What `tar -x` does to a note it writes back: its text and the time the archive recorded for it.
    (memory / "MEMORY.md").write_text("I prefer short answers.\n")
    os.utime(memory / "MEMORY.md", (held + 3600, held + 3600))
    assert restoring.verify(got, memory).matched == 0, "the same words written since are not the backup's: they carry their own time"
    os.utime(memory / "MEMORY.md", (held, held))
    assert restoring.verify(got, memory).matched == 1
    assert restoring.verify(got, None) == restoring.Verified(2, 0, 2, 0)


def test_how_many_notes_already_matched_when_the_file_was_staged_is_kept_so_a_restore_shows_only_in_what_changed(world):
    _, folder, _, memory = world
    made = make(world)
    (memory / "MEMORY.md").write_text("the notes this install has now\n")
    (memory / "people" / "dana.md").unlink()
    got = restoring.stage(folder, made.name, PASS, NOW, memory)
    assert got.already == 0 and restoring.staged(folder).already == 0
    assert restoring.stage(folder, made.name, PASS, NOW).already == 0, "with no notes folder to compare, nothing is claimed to match"


def test_the_record_outside_the_seal_holds_no_checksum_of_any_note(world):
    """Wall: `.restore-staged.json` sits in the backup folder unsealed."""
    _, folder, path, memory = world
    made = make(world)
    restoring.stage(folder, made.name, PASS, NOW, memory)
    raw = (path / ".restore-staged.json").read_text()
    for note in (memory / "MEMORY.md", memory / "people" / "dana.md"):
        text = note.read_bytes()
        assert hashlib.sha256(text).hexdigest() not in raw and hashlib.md5(text).hexdigest() not in raw          # noqa: S324
        assert text.decode().strip() not in raw
    assert not re.search(r"[0-9a-f]{32,}", raw), "no digest of any kind"
    kept = json.loads(raw)["checks"]
    assert kept["memory/MEMORY.md"] == [len(b"I prefer short answers.\n"), int((memory / "MEMORY.md").stat().st_mtime)]
    (path / ".restore-staged.json").write_text(json.dumps({"name": made.name, "at": NOW, "volumes": {}, "checks": {"memory/MEMORY.md": "a" * 64}, "already": 0}))
    assert restoring.staged(folder) is None


def test_a_note_extracted_by_tar_has_the_time_the_archive_recorded_which_is_what_the_check_rests_on(world, tmp_path):
    """The evidence a restore ran is the size and time `tar -x` puts back. Proven with the system's own `tar` on the archive this build wrote."""
    _, folder, path, memory = world
    made = make(world)
    got = restoring.stage(folder, made.name, PASS, NOW, memory)
    (memory / "people" / "dana.md").write_text("Dana: someone else now.\n")
    assert restoring.verify(got, memory).differ == 1
    plain = tmp_path / "plain.tar"
    o = Opener(PASS)
    plain.write_bytes(o.update(sealed(path, made.name)) + o.finish())
    out = tmp_path / "extracted"
    out.mkdir()
    subprocess.run(["tar", "-xf", str(plain), "-C", str(out)], check=True)
    for arc in got.checks:
        shutil.copy2(out / arc, memory / arc.removeprefix("memory/"))        # the file as tar wrote it, in the place the restore writes it
    assert restoring.verify(got, memory) == restoring.Verified(2, 2, 0, 0)


def test_a_record_that_was_tampered_with_cannot_name_a_file_outside_the_notes(world):
    _, folder, path, memory = world
    secret = memory.parent / "outside.txt"
    secret.write_text("x")
    got = restoring.Staged("n", NOW, {}, {"memory/../outside.txt": (1, int(secret.stat().st_mtime))})
    assert restoring.verify(got, memory) == restoring.Verified(1, 0, 1, 0)


def test_a_record_that_is_not_whole_is_no_record_and_discarding_forgets_it(world):
    _, folder, path, _ = world
    (path / ".restore-staged.json").write_text("{not json")
    assert restoring.staged(folder) is None
    (path / ".restore-staged.json").write_text('{"name": 1}')
    assert restoring.staged(folder) is None
    (path / ".restore-staged.json").write_text('{"name": "n", "at": 1, "volumes": {}, "checks": {}, "already": "many"}')
    assert restoring.staged(folder) is None
    made = make(world)
    restoring.stage(folder, made.name, PASS, NOW)
    restoring.discard(folder)
    assert restoring.staged(folder) is None and not (path / ".restore-staged.json").exists()


def test_a_chain_of_links_that_each_look_inside_their_volume_cannot_climb_out_by_names():
    """Ran against the old lexical rule, `memory/deep/er/s -> ../..` passed."""
    assert ok("memory/deep/er/s", "../..") is False
    assert ok("memory/deep/er/s/l", "../secrets/.vault-key") is False
    assert ok("memory/a.md", "sub/../sub/b.md") is False and ok("memory/a/../b.md") is False
    assert ok("memory/a.md", "sub/b.md") is True and ok("memory/a.md", ".") is True
    assert ok("memory/people/b.md", "memory/a.md", hard=True) is True


def test_names_the_label_and_the_stamp_and_which_paths_stay_inside_a_volume():
    assert label_of("Demo!") == "demo" and label_of("") == "openassist" and len(label_of("x" * 90)) == 40
    assert filename("demo", __import__("datetime").datetime(2026, 11, 6, 12, 30, 5, tzinfo=__import__("datetime").UTC)) == "demo-20261106T123005Z.tar.enc"
    assert ok("memory/a/b.md") and ok("secrets") and not ok("memory/../x") and not ok("/memory/x") and not ok("audit/x")


def test_the_last_backup_is_the_newest_of_the_folders_files_and_the_machines_stamp(tmp_path):
    folder, stamp = tmp_path / "folder", tmp_path / "last-backup"
    assert backing.last_at(MountedFolder(None), stamp) is None
    assert backing.last_at(MountedFolder(str(tmp_path / "not-mounted")), stamp) is None, "a folder that is not there holds no backup"
    folder.mkdir()
    made = folder / filename("oa", datetime.fromtimestamp(NOW, UTC))
    made.write_bytes(b"x")
    os.utime(made, (NOW, NOW))
    assert backing.last_at(MountedFolder(str(folder)), stamp) == NOW
    stamp.write_text(f"{int(NOW) + 60}\n")
    assert backing.last_at(MountedFolder(str(folder)), stamp) == NOW + 60
    stamp.write_text("not a time")
    assert backing.last_at(MountedFolder(None), stamp) is None
