"""tools/prune_pycache.py bounds the bytecode cache: old `.pyc` files and empty directories go, fresh files stay."""

from __future__ import annotations

import importlib.util
import os
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("prune_pycache", REPO / "tools" / "prune_pycache.py")
pp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pp)

OLD = time.time() - 30 * 86400


def _pyc(path: Path, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def prefix(tmp_path: Path) -> Path:
    p = tmp_path / ".cache" / "pycache"
    p.mkdir(parents=True)
    return p


def test_old_files_and_their_empty_dirs_go_and_fresh_files_stay(prefix: Path):
    old = _pyc(prefix / "tmp" / "pytest-1" / "x" / "mod.cpython-312.pyc", OLD)
    fresh = _pyc(prefix / "repo" / "core" / "mod.cpython-312.pyc")
    c = pp.prune(prefix, days=7)
    assert not old.exists() and not (prefix / "tmp").exists()
    assert fresh.exists() and prefix.exists()
    assert c["files"] == 1 and c["dirs"] == 3 and c["kept"] == 1 and not c["timed_out"]


def test_a_file_that_is_not_bytecode_stays_however_old(prefix: Path):
    other = _pyc(prefix / "a" / "notes.txt", OLD)
    pp.prune(prefix, days=7)
    assert other.exists()


@pytest.mark.parametrize("rel", ["src", ".cache/other", "notcache/pycache", "pycache"])
def test_a_prefix_that_is_not_a_cache_is_refused_and_untouched(tmp_path: Path, rel: str):
    target = tmp_path / rel
    victim = _pyc(target / "keep.pyc", OLD)
    with pytest.raises(ValueError, match="refusing"):
        pp.prune(target)
    assert victim.exists()
    assert pp.main([str(target)]) == 2 and victim.exists()


def test_a_missing_prefix_is_a_no_op(tmp_path: Path, capsys):
    missing = tmp_path / ".cache" / "pycache"
    assert pp.prune(missing)["missing"] is True
    assert pp.main([str(missing)]) == 0
    assert "nothing to do" in capsys.readouterr().out


def test_symlinks_are_not_followed_out_of_the_prefix(tmp_path: Path, prefix: Path):
    outside = tmp_path / "outside"
    victim = _pyc(outside / "deep" / "victim.pyc", OLD)
    linked_file = _pyc(tmp_path / "lone.pyc", OLD)
    (prefix / "dirlink").symlink_to(outside, target_is_directory=True)
    (prefix / "filelink.pyc").symlink_to(linked_file)
    pp.prune(prefix, days=7)
    assert victim.exists() and linked_file.exists()
    assert (prefix / "dirlink").is_symlink() and (prefix / "filelink.pyc").is_symlink()


def test_a_symlinked_prefix_is_not_walked(tmp_path: Path):
    real = tmp_path / "real"
    victim = _pyc(real / "old.pyc", OLD)
    link = tmp_path / ".cache" / "pycache"
    link.parent.mkdir()
    link.symlink_to(real, target_is_directory=True)
    assert pp.prune(link)["missing"] is True and victim.exists()


def test_the_time_box_stops_and_says_so(prefix: Path, capsys):
    _pyc(prefix / "a" / "old.pyc", OLD)
    assert pp.prune(prefix, budget_s=-1)["timed_out"] is True
    assert pp.main([str(prefix), "--budget", "-1"]) == 0
    assert "time box" in capsys.readouterr().out


def test_one_summary_line(prefix: Path, capsys):
    _pyc(prefix / "a" / "old.pyc", OLD)
    assert pp.main([str(prefix)]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and "removed 1 .pyc" in out[0]


def test_the_time_box_holds_inside_one_large_directory(prefix: Path, monkeypatch):
    for n in range(50):
        _pyc(prefix / "big" / f"m{n}.pyc", OLD)
    ticks = iter([0.0, 0.0])                    # the deadline and the directory-level look; every later look is past the box
    monkeypatch.setattr(pp.time, "monotonic", lambda: next(ticks, 100.0))
    monkeypatch.setattr(pp, "CHECK_EVERY", 10)
    c = pp.prune(prefix, budget_s=20)
    left = len(list((prefix / "big").iterdir()))
    assert c["timed_out"] is True and c["files"] == 9 and left == 41
