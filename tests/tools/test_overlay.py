"""`overlay.atomic_write`'s durability — the syscall ORDER is the contract."""

from __future__ import annotations

import inspect
import json
import os
import stat

from core.tools import overlay as overlay_mod


def test_atomic_write_fsyncs_the_directory_after_the_rename(tmp_path, monkeypatch):
    calls: list[tuple] = []
    real_replace, real_fsync = os.replace, os.fsync

    def spy_replace(src, dst):
        calls.append(("replace",))
        return real_replace(src, dst)

    def spy_fsync(fd):
        calls.append(("fsync", stat.S_ISDIR(os.fstat(fd).st_mode)))
        return real_fsync(fd)

    monkeypatch.setattr(os, "replace", spy_replace)
    monkeypatch.setattr(os, "fsync", spy_fsync)
    target = tmp_path / "rail.json"
    overlay_mod.atomic_write(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}

    kinds = [kind for kind, *_ in calls]
    assert "replace" in kinds, f"no rename observed in {kinds}"
    rename_at = kinds.index("replace")
    # The file's own fsync comes before the rename; the directory fsync after it.
    assert kinds.index("fsync") < rename_at, f"no file fsync before the rename in {kinds}"
    post = [c for c in calls[rename_at + 1:] if c[0] == "fsync"]
    assert post, f"no fsync after the rename in {kinds}"
    assert all(is_dir for _, is_dir in post), 'the post-rename fsync must hit the directory, not the file'


def test_path_for_and_read_take_no_overlay_keyword():
    """The dead `overlay=False` base-layer branch is gone: neither resolver takes the keyword anymore."""
    assert "overlay" not in inspect.signature(overlay_mod.path_for).parameters
    assert "overlay" not in inspect.signature(overlay_mod.read).parameters


def test_each_overlay_is_a_name_and_the_bare_filename_it_is_written_under():
    assert overlay_mod.OVERLAYS == {"routing": "routing.json", "schedule": "schedule-overrides.json", "policy": "policy-overlay.json"}


def test_two_writers_of_the_routing_overlay_never_lose_each_others_key(tmp_path, monkeypatch):
    """Each write reads the file, sets one key and writes it back. Two at once without one lock: the later write puts back
    what it read before the other landed, and the other's key is gone."""
    import threading
    import time

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing.json"))
    real = overlay_mod.atomic_write

    def slow(target, payload):
        time.sleep(0.05)
        real(target, payload)
    monkeypatch.setattr(overlay_mod, "atomic_write", slow)
    writers = [threading.Thread(target=overlay_mod.write_key, args=("routing", f"k{i}", i), kwargs={"nest": "models"}) for i in range(6)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    assert overlay_mod.read("routing")["models"] == {f"k{i}": i for i in range(6)}
