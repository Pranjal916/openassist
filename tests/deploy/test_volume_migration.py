"""The first redeploy after the uid split is a migration: `migration_leg.py` seeds volumes as an older stack left them and runs the real `deploy/volume-init.py` under `--cap-drop ALL` plus exactly the initializers' capabilities (needs Docker; one `docker run` takes all five seeds)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from tests.deploy.test_uid_table import INITIALIZER_CAPS

REPO = Path(__file__).resolve().parents[2]
TABLE = REPO / "deploy" / "uids.table"
INIT = REPO / "deploy" / "volume-init.py"
IMAGE = "python:3.13-slim"
#: What the probes add to the initializer's set: acting as another uid.
PROBE_CAPS = {"SETUID", "SETGID"}
TOKENS = ("gateway_token", "api_token")
SEEDS = ("old", "current", "links", "hardlinks", "renamed")
#: The one container is slow and shares the host's docker daemon: the module's tests all go to one xdist worker.
pytestmark = pytest.mark.xdist_group("docker-migration")


def _load_init():
    spec = importlib.util.spec_from_file_location("volume_init_migration", INIT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _have_image() -> bool:
    """The image is here, or pulled now (a skip on a host that lacks it is no evidence)."""
    if not shutil.which("docker"):
        return False
    for argv, wait in ((["image", "inspect"], 30), (["pull", "--quiet"], 300)):
        try:
            if subprocess.run(["docker", *argv, IMAGE], capture_output=True, timeout=wait).returncode == 0:
                return True
        except subprocess.TimeoutExpired:      # a Docker that does not answer is no Docker, not a hung suite
            return False
    return False


@pytest.fixture(scope="session")
def legs(tmp_path_factory) -> dict:
    """Every seed's report from ONE `docker run`, kept beside the session's temp dirs so every xdist worker reads it."""
    base = tmp_path_factory.getbasetemp()
    kept = (base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base) / "migration-legs.json"
    if not kept.exists():
        if not _have_image():
            pytest.skip(f"needs docker and {IMAGE} (present or pullable): the legs chown volumes under dropped capabilities")
        caps = [a for c in sorted(INITIALIZER_CAPS | PROBE_CAPS) for a in ("--cap-add", c)]
        done = subprocess.run(
            ["docker", "run", "--rm", "-u", "0", "--cap-drop", "ALL", *caps, "-v", f"{REPO}:/src:ro", IMAGE,
             "python", "/src/tests/deploy/migration_leg.py", "/src", "/w", *SEEDS],
            capture_output=True, text=True)
        assert done.returncode == 0, done.stderr[-2000:]
        json.loads(done.stdout)
        kept.write_text(done.stdout)
    return json.loads(kept.read_text())


@pytest.fixture(scope="module", params=["old", "current"])
def leg(request, legs) -> dict:
    return legs[request.param]


@pytest.fixture(scope="module")
def links(legs) -> dict:
    return legs["links"]


@pytest.fixture(scope="module")
def hardlinks(legs) -> dict:
    return legs["hardlinks"]


@pytest.fixture(scope="module")
def renamed(legs) -> dict:
    return legs["renamed"]


def _expected(table: dict, volume: str, path: str, mode: int, present_before: int) -> tuple[int, int]:
    """(uid, mode) the table gives a path of a volume (not the socket volumes)."""
    owner, dmode, fmode = table["volume"][volume]
    if stat.S_ISDIR(mode):
        return table["service"][owner], int(dmode, 8)
    if fmode == "-":
        return table["service"][owner], stat.S_IMODE(present_before)
    return table["service"][owner], int(fmode, 8)


def test_every_path_comes_out_as_the_table_says_under_the_initializers_own_capabilities(leg):
    table = _load_init().read_table(str(TABLE))
    gid = table["group"]
    closed = {n for r in table["closed"] if r["volume"] == "state" for n in r["files"]}
    assert set(leg["codes"]) == {0}, f"an initializer exited {leg['codes']}; the stack would not start"
    for name in table["volume"]:
        if name in ("hops", "runner"):
            continue
        for path, (puid, pgid, pmode, _n) in leg["after"][name].items():
            if name == "state" and path in closed:
                assert (puid, pgid, stat.S_IMODE(pmode)) == (0, gid, 0o600), f"state/{path}"
                continue
            uid, want = _expected(table, name, path, pmode, leg["before"][name][path][2])
            assert (puid, pgid) == (uid, gid), f"{name}/{path}: {puid}:{pgid}"
            assert stat.S_IMODE(pmode) == want, f"{name}/{path}: {stat.S_IMODE(pmode):04o}, table says {want:04o}"


def test_the_socket_volumes_come_out_as_the_table_says(leg):
    table = _load_init().read_table(str(TABLE))
    gid = table["group"]
    for name, owner in (("hops", "sentinel"), ("runner", "runner")):
        top = leg["after"][name]["."]
        assert top[:2] == [table["service"][owner], gid]
        assert stat.S_IMODE(top[2]) == int(table["volume"][name][1], 8), (name, top)
    for callee in _load_init().hop_callees(table):
        entry = leg["after"]["hops"][callee]
        assert entry[:2] == [table["service"][callee], gid], (callee, entry)
        assert stat.S_IMODE(entry[2]) == int(table["volume"]["hops"][1], 8), (callee, entry)
    for name in ("hops", "runner"):
        assert "old.sock" not in leg["after"][name], f"{name}: a retired uid's socket survived"


def test_the_agent_cannot_read_or_rewrite_a_token_file_after_the_migration(leg):
    assert leg["reads_before"], "the seed must have a token file the agent could read"
    probes = leg["probes"]
    for name in leg["reads_before"]:
        assert probes[f"read {name}"] is False and probes[f"write {name}"] is False, name
    # It still shares the database it was meant to share.
    assert probes["read data.db"] and probes["write data.db"]


def test_negative_control_before_the_migration_the_agent_could_read_and_write_the_tokens(leg):
    assert all(leg["reads_before"].values()) and all(leg["writes_before"].values()), leg["reads_before"]


def test_a_second_run_changes_nothing_and_exits_zero(leg):
    assert leg["codes2"] == [0] * len(leg["codes2"])
    assert leg["again"] == leg["after"]
    assert "closed" not in leg["second_log"] or all(
        "0:" in line for line in leg["second_log"].splitlines() if "closed" in line)


def test_the_current_layout_has_no_gateway_token_and_the_run_makes_none(leg):
    if "gateway_token" in leg["before"]["state"]:
        pytest.skip("the old seed has one")
    assert "gateway_token" not in leg["after"]["state"]


def test_a_symlink_and_a_fifo_at_the_token_names_are_skipped_and_the_run_exits_zero(links):
    assert set(links["codes"]) == {0}
    for name in TOKENS:
        assert f"skipped /w/v/state/{name}: not a regular file" in links["log"], name
        assert stat.S_ISLNK(links["after"]["state"][name][2]) or stat.S_ISFIFO(links["after"]["state"][name][2])
    assert links["outside_mode"] == 0o644 and links["outside_owner"] == 0, "the link was followed"


def test_a_second_name_for_a_database_is_left_alone_and_the_run_exits_zero(hardlinks):
    """If a hard link at a token name were chowned to root 0600 the agent's database would go with it."""
    assert set(hardlinks["codes"]) == {0}
    for name in TOKENS:
        assert f"skipped /w/v/state/{name}: 2 names for one file" in hardlinks["log"], name
    assert hardlinks["probes"]["read data.db"] and hardlinks["probes"]["write data.db"]
    assert hardlinks["probes"]["read notes.db"] and hardlinks["probes"]["write notes.db"]
    assert stat.S_IMODE(hardlinks["after"]["state"]["data.db"][2]) == 0o660


def test_a_closed_token_the_agent_renamed_stays_closed_after_the_next_run(renamed):
    """`state` has no sticky bit, so the agent can rename a closed token (into a subdirectory too); the next run must not hand it back at 0660."""
    assert renamed["renamed"] == {"gateway_token": True, "api_token": True}, "the rename is the attack"
    assert set(renamed["codes"]) == {0} and set(renamed["codes2"]) == {0}
    for moved in ("moved_token", "nested/moved_api"):
        uid, _gid, mode, _n = renamed["again"]["state"][moved]
        assert (uid, stat.S_IMODE(mode)) == (0, 0o600), (moved, renamed["again"]["state"][moved])
        assert renamed["probes"][f"read {moved}"] is False, moved
        assert renamed["probes"][f"write {moved}"] is False, moved
        assert f"skipped /w/v/state/{moved}: a closed file" in renamed["second_log"], moved


def test_negative_control_a_root_0600_file_in_a_volume_without_a_closed_row_is_handed_over(renamed):
    """The same shape in `memory` (no `closed` row) goes to its owner: the rule is what keeps the token closed."""
    assert renamed["probes"]["read memory/root_only"] is True
    uid, _gid, mode, _n = renamed["again"]["memory"]["root_only"]
    assert stat.S_IMODE(mode) == int(_load_init().read_table(str(TABLE))["volume"]["memory"][2], 8) and uid != 0


@pytest.mark.parametrize("name", ["agent_0600", "root_0640", "rootroot_0600"])
def test_negative_control_a_state_file_one_detail_off_the_closed_shape_is_handed_over(renamed, name):
    """Owner, group and mode each count: a file one detail off root:group 0600 goes to the owner at 0660."""
    table = _load_init().read_table(str(TABLE))
    uid, gid, mode, _n = renamed["again"]["state"][name]
    assert (uid, gid, stat.S_IMODE(mode)) == (table["service"]["console"], table["group"], 0o660), name


# ------------------------------------------------------------------------- the row itself


def test_a_malformed_closed_row_is_refused_not_dropped(tmp_path):
    vi = _load_init()
    short = tmp_path / "t"
    short.write_text("group 65532\nclosed state\n")
    with pytest.raises(SystemExit, match="unreadable row"):
        vi.read_table(str(short))


def test_a_failure_on_a_token_file_is_logged_and_does_not_stop_the_run(tmp_path, monkeypatch):
    import os

    vi = _load_init()
    (tmp_path / "gateway_token").write_text("t")

    def deny(fd, uid, gid):
        raise PermissionError(1, "denied")

    monkeypatch.setattr(os, "fchown", deny)
    lines: list[str] = []
    vi._close(vi.read_table(str(TABLE)), {"volume": "state", "files": ["gateway_token"]},
              os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY), str(tmp_path), lines.append)
    assert any("could not close" in line for line in lines)


def test_a_missing_image_is_pulled_not_skipped(monkeypatch):
    """With the image absent locally the leg pulls it and runs; it skips only when the pull fails too."""
    calls = []

    def fake(argv, **_):
        calls.append(argv[1])
        return subprocess.CompletedProcess(argv, 1 if argv[1] == "image" else 0)

    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/docker")
    monkeypatch.setattr(subprocess, "run", fake)
    assert _have_image() and calls == ["image", "pull"]
    monkeypatch.setattr(subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 1))
    assert not _have_image()
