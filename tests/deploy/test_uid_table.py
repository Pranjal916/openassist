"""The uid table (`deploy/uids.table`) against the compose file, read without a daemon.

Every service has its own uid so a peer-credential check (SO_PEERCRED) names one caller. The
table is the one source; compose, the volume initializer and the journey's wall agree with it.
`deploy/journey.py` measures the live half (`assert_every_trusted_container_runs_as_its_own_uid`);
this file is the half that must hold with no Docker at all.
"""

from __future__ import annotations

import os
import socket
import tempfile
import stat
from pathlib import Path

import pytest
import yaml

from tests.security.attacks import attack
from tests.deploy import journey_view

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
TABLE = REPO / "deploy" / "uids.table"
INIT = REPO / "deploy" / "volume-init.py"

FORBIDDEN = {0, 65534}

#: What an initializer may hold, and must: each is needed on a volume an older stack wrote.
INITIALIZER_CAPS = {"CHOWN", "FOWNER", "FSETID", "DAC_READ_SEARCH"}


def load_table(text: str) -> dict:
    out: dict = {"group": None, "service": {}, "host": {}, "initializer": {}, "volume": {}, "closed": [], "hop": []}
    for raw in text.splitlines():
        words = raw.split("#")[0].split()
        if not words:
            continue
        kind, rest = words[0], words[1:]
        if kind == "group":
            out["group"] = int(rest[0])
        elif kind == "service":
            out["service"][rest[0]] = int(rest[1])
        elif kind == "host":                  # a party on the machine outside compose (a room)
            out["host"][rest[0]] = int(rest[1])
        elif kind == "initializer":
            out["initializer"][rest[0]] = rest[1:]
        elif kind == "volume":
            out["volume"][rest[0]] = {"owner": rest[1], "dir": rest[2], "file": rest[3]}
        elif kind == "closed":
            out["closed"].append({"volume": rest[0], "files": rest[1:]})
        elif kind == "hop":                       # read, and held against compose, by test_hops.py
            out["hop"].append(rest)
        else:                                                              # pragma: no cover
            raise AssertionError(f"unknown table line: {raw!r}")
    return out


def table_problems(table: dict, services: dict) -> list[str]:
    """Everything wrong between a table and a compose `services:` mapping."""
    problems: list[str] = []
    uids = table["service"]
    gid = table["group"]
    everyone = {**uids, **table["host"]}
    if len(everyone) != len(uids) + len(table["host"]):
        problems.append(f"{sorted(set(uids) & set(table['host']))}: a host party is also a service")
    if len(set(everyone.values())) != len(everyone):
        problems.append(f"the table gives two parties one uid: {everyone}")
    for name, uid in everyone.items():
        if uid in FORBIDDEN:
            problems.append(f"{name}: uid {uid} is root or nobody")
    for name in table["host"]:
        if name in services:
            problems.append(f"{name}: a host party has a compose service")
    for name, svc in services.items():
        user = svc.get("user")
        if user is None:
            problems.append(f"{name}: no explicit `user:` (the image's USER is a default, compose decides)")
        elif name in table["initializer"]:
            if str(user) != "0:0":
                problems.append(f"{name}: an initializer runs as 0:0, not {user!r}")
        elif name not in uids:
            problems.append(f"{name}: has a `user:` and no line in the table")
        elif str(user) != f"{uids[name]}:{gid}":
            problems.append(f"{name}: compose says {user!r}, the table says {uids[name]}:{gid}")
    for name in [*uids, *table["initializer"]]:
        if name not in services:
            problems.append(f"{name}: in the table, not in docker-compose.yml")
    return problems


def _services() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


@attack("idn-01")
def test_every_service_has_its_table_uid_and_the_uids_are_distinct():
    assert table_problems(load_table(TABLE.read_text(encoding="utf-8")), _services()) == []


def test_negative_control_the_check_names_a_shared_uid_a_missing_user_and_a_root_service():
    table = load_table(TABLE.read_text(encoding="utf-8"))
    gid = table["group"]
    services = {name: {"user": f"{uid}:{gid}"} for name, uid in table["service"].items()}
    services.update({name: {"user": "0:0"} for name in table["initializer"]})
    assert table_problems(table, services) == [], "the fixture must start clean"

    shared = {**services, "vault": {"user": f"{table['service']['sentinel']}:{gid}"}}
    assert any("vault" in p for p in table_problems(table, shared))

    missing = {**services, "agent": {}}
    assert any("agent" in p and "no explicit" in p for p in table_problems(table, missing))

    nobody = {**table, "service": {**table["service"], "agent": 65534}}
    assert any("65534" in p for p in table_problems(nobody, services))
    twins = {**table, "service": {**table["service"], "agent": table["service"]["console"]}}
    assert any("one uid" in p for p in table_problems(twins, services))


def test_a_host_party_has_its_own_uid_and_no_compose_service():
    """A room is a party outside compose: its `host` row is held to the same uid rules as a
    service, and it must not also be a compose service. The controls are the shipped table (clean)
    and each way a host row can be wrong, named."""
    table = load_table(TABLE.read_text(encoding="utf-8"))
    gid = table["group"]
    services = {name: {"user": f"{uid}:{gid}"} for name, uid in table["service"].items()}
    services.update({name: {"user": "0:0"} for name in table["initializer"]})
    assert table["host"] == {"room": 65520, "roomproxy": 65521}
    assert table_problems(table, services) == [], "the fixture must start clean"
    shared = {**table, "host": {"room": table["service"]["agent"]}}
    assert any("one uid" in p for p in table_problems(shared, services))
    root = {**table, "host": {"room": 0}}
    assert any("room" in p and "root or nobody" in p for p in table_problems(root, services))
    twin = {**table, "host": {"agent": 65599}}
    assert any("agent" in p for p in table_problems(twin, services))
    in_compose = {**services, "room": {"user": f"65520:{gid}"}}
    assert any("room" in p and "host party has a compose service" in p
               for p in table_problems(table, in_compose))


def initializer_problems(table: dict, services: dict, volumes: set[str]) -> list[str]:
    """Each initializer applies exactly the volumes the table lists for it, mounts exactly
    those and no others, is confined, and together they cover every volume once."""
    problems: list[str] = []
    for name, row in table["volume"].items():
        if row["owner"] not in table["service"]:
            problems.append(f"volume {name}: owner {row['owner']} is not a service")
    if set(table["volume"]) != volumes:
        problems.append("a volume with no row in the table, or a row with no volume")
    covered: list[str] = []
    for init, listed in table["initializer"].items():
        svc = services.get(init)
        if svc is None:
            problems.append(f"{init}: in the table, not in compose")
            continue
        pairs = {c.split("=", 1)[0]: c.split("=", 1)[1] for c in map(str, svc["command"]) if "=" in c}
        mounts = {str(v).split(":")[0]: str(v).split(":")[1] for v in svc["volumes"]}
        if sorted(pairs) != sorted(listed):
            problems.append(f"{init}: applies {sorted(pairs)}, the table lists {sorted(listed)}")
        if mounts != pairs:
            problems.append(f"{init}: mounts {mounts}, applies {pairs}")
        covered += listed
        for key, want in (("network_mode", "none"), ("read_only", True), ("cap_drop", ["ALL"]),
                          ("restart", "no")):
            if svc.get(key) != want:
                problems.append(f"{init}: {key} is {svc.get(key)!r}")
        if set(svc.get("cap_add") or []) != INITIALIZER_CAPS:
            problems.append(f"{init}: capabilities {sorted(svc.get('cap_add') or [])} are not "
                            f"exactly the documented {sorted(INITIALIZER_CAPS)}")
        if "no-new-privileges:true" not in (svc.get("security_opt") or []):
            problems.append(f"{init}: no no-new-privileges")
    if sorted(covered) != sorted(table["volume"]):
        problems.append(f"volumes covered {sorted(covered)}, table has {sorted(table['volume'])}")
    return problems


def test_every_volume_is_applied_by_exactly_one_initializer_that_mounts_only_what_it_applies():
    table = load_table(TABLE.read_text(encoding="utf-8"))
    volumes = set(yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["volumes"])
    assert initializer_problems(table, _services(), volumes) == []


def test_the_room_writable_volumes_and_the_rails_are_never_in_one_initializer():
    """A symlink the agent plants in a volume it writes must not be able to resolve into the
    ledger, the keys or the rails: they are applied by a container that does not mount them.
    `roomslog` is on this side:  the broker that writes it is driven by requests the agent makes."""
    table = load_table(TABLE.read_text(encoding="utf-8"))
    room_writes = {"state", "memory", "memwrite", "runner", "hops", "roomslog"}
    for init, listed in table["initializer"].items():
        assert not (set(listed) & room_writes and set(listed) - room_writes), init


def test_negative_control_an_initializer_that_mounts_more_than_it_applies_is_named():
    table = load_table(TABLE.read_text(encoding="utf-8"))
    volumes = set(table["volume"])
    services = yaml.safe_load(yaml.safe_dump(_services()))
    assert initializer_problems(table, services, volumes) == []
    services["volume-init-room"]["volumes"].append("secrets:/v/secrets")
    assert any("mounts" in p for p in initializer_problems(table, services, volumes))
    services = yaml.safe_load(yaml.safe_dump(_services()))
    services["volume-init-rails"]["cap_add"].append("SYS_ADMIN")
    assert any("capabilities" in p for p in initializer_problems(table, services, volumes))
    services = yaml.safe_load(yaml.safe_dump(_services()))
    services["volume-init-rails"]["cap_add"].remove("FOWNER")
    assert any("capabilities" in p for p in initializer_problems(table, services, volumes))


def test_only_the_tables_initializers_are_exempt_from_the_one_mounter_walls():
    """`test_compose.py` exempts by membership in this list, never by a name prefix."""
    table = load_table(TABLE.read_text(encoding="utf-8"))
    from tests.deploy import test_compose

    assert test_compose.INITIALIZERS == set(table["initializer"])


def test_every_service_that_mounts_a_volume_waits_for_its_initializer():
    table = load_table(TABLE.read_text(encoding="utf-8"))
    services = _services()
    owner_init = {v: init for init, listed in table["initializer"].items() for v in listed}
    for name, svc in services.items():
        if name in table["initializer"]:
            continue
        for v in svc.get("volumes") or []:
            volume = str(v).split(":")[0]
            if volume in owner_init:
                need = (svc.get("depends_on") or {}).get(owner_init[volume]) or {}
                assert need.get("condition") == "service_completed_successfully", (
                    f"{name} mounts {volume} and does not wait for {owner_init[volume]}")


def test_no_image_that_a_trusted_service_runs_has_a_directory_at_a_volume_mount_point():
    """Docker copies an image's directory (owner, mode, content) onto an EMPTY named volume
    each time a container is created. A baked `/policy` would reset a still-empty `policy`
    volume to the image's owner whenever a container mounting it is created, undoing the
    initializer."""
    import re

    services = _services()
    mount_points = {str(v).split(":")[1] for name in ("console", "sentinel", "vault", "agent", "runner")
                    for v in services[name]["volumes"]}
    assert {"/data", "/audit", "/policy", "/secrets"} <= mount_points
    for dockerfile in ("openassist.Dockerfile", "gateway.Dockerfile"):
        text = (REPO / "deploy" / dockerfile).read_text(encoding="utf-8")
        logical = re.sub(r"\\\n", " ", text).splitlines()
        # Only instructions that put something on the image's filesystem; an `ENV` naming
        # the path (`OPENASSIST_AUDIT_DIR=/audit`) creates nothing.
        code = "\n".join(line.split("#")[0] for line in logical
                         if line.split()[:1] in (["RUN"], ["COPY"], ["ADD"], ["WORKDIR"]))
        for mount in sorted(mount_points):
            assert not re.search(rf"(?<![\w/.-]){re.escape(mount)}(?![\w-])", code), (
                f"{dockerfile} names {mount}, a volume mount point")


# ------------------------------------------------------------------ the initializer ----


@pytest.fixture
def vi(monkeypatch):
    """`deploy/volume-init.py` with chown replaced by a recorder (a test runs unprivileged),
    so what is checked is the owner it asks for and the modes it really sets."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("volume_init_under_test", INIT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls: list[tuple] = []
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: calls.append(("fchown", u, g)))
    monkeypatch.setattr(os, "chown", lambda path, u, g, **kw: calls.append(("lchown", str(path), u, g)))
    module.calls = calls
    return module


def _tree(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): stat.S_IMODE(p.stat().st_mode)
            for p in [root, *sorted(root.rglob("*"))]}


def test_the_initializer_applies_the_table_and_a_second_run_changes_nothing(tmp_path, vi):
    table = vi.read_table(str(TABLE))
    for name in ("audit", "state"):
        (tmp_path / name / "sub").mkdir(parents=True)
        (tmp_path / name / "sub" / "f.jsonl").write_text("x")
        (tmp_path / name / "top").write_text("y")
        (tmp_path / name / "top").chmod(0o600)
    pairs = [f"audit={tmp_path / 'audit'}", f"state={tmp_path / 'state'}"]
    quiet = lambda *_: None                                              # noqa: E731
    vi.apply(table, pairs, quiet)
    owners = {c[1:] for c in vi.calls if c[0] == "fchown"}
    assert (table["service"]["sentinel"], table["group"]) in owners
    assert (table["service"]["console"], table["group"]) in owners
    audit, state = tmp_path / "audit", tmp_path / "state"
    assert stat.S_IMODE((audit / "sub").stat().st_mode) == 0o2750
    assert stat.S_IMODE((audit / "top").stat().st_mode) == 0o640
    assert stat.S_IMODE((state / "sub" / "f.jsonl").stat().st_mode) == 0o660
    assert stat.S_IMODE((state / "sub").stat().st_mode) == 0o2770, "setgid so a new file takes the shared group"

    before = {v: _tree(tmp_path / v) for v in ("audit", "state")}
    vi.apply(table, pairs, quiet)
    assert {v: _tree(tmp_path / v) for v in ("audit", "state")} == before


def test_the_initializer_refuses_a_volume_or_owner_the_table_does_not_know(tmp_path, vi):
    table = vi.read_table(str(TABLE))
    (tmp_path / "nope").mkdir()
    with pytest.raises(SystemExit, match="not a volume"):
        vi.apply(table, [f"nope={tmp_path / 'nope'}"], lambda *_: None)
    table["volume"]["audit"] = ("ghost", "2750", "0640")
    (tmp_path / "audit").mkdir()
    with pytest.raises(SystemExit, match="ghost"):
        vi.apply(table, [f"audit={tmp_path / 'audit'}"], lambda *_: None)


def _swap_hook(monkeypatch, name: str, swap):
    """Run `swap(dir_fd)` once, right after the walker has looked at `name` and before it acts:
    the window a live writer in the agent has."""
    real = os.stat
    done: list[int] = []

    def hooked(path, *args, dir_fd=None, follow_symlinks=True):
        result = real(path, *args, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        if path == name and dir_fd is not None and not done:
            done.append(1)
            swap(dir_fd)
        return result

    monkeypatch.setattr(os, "stat", hooked)
    return done


def _secrets_target(tmp_path: Path) -> Path:
    outside = tmp_path / "secrets" / "key"
    outside.parent.mkdir()
    outside.write_text("k")
    outside.chmod(0o600)
    outside.parent.chmod(0o700)
    return outside


def test_a_file_swapped_for_a_symlink_mid_walk_is_not_followed(tmp_path, vi, monkeypatch):
    """The wall for the race: the agent replaces `notes/key` with a link to a secret between the
    walker's look and its change. The target's mode must not move."""
    outside = _secrets_target(tmp_path)
    room = tmp_path / "memory"
    (room / "notes").mkdir(parents=True)
    (room / "notes" / "key").write_text("x")

    def swap(dir_fd):
        os.unlink("key", dir_fd=dir_fd)
        os.symlink(str(outside), "key", dir_fd=dir_fd)

    done = _swap_hook(monkeypatch, "key", swap)
    vi.apply(vi.read_table(str(TABLE)), [f"memory={room}"], lambda *_: None)
    assert done, "the swap never happened, so this proved nothing"
    assert stat.S_IMODE(outside.stat().st_mode) == 0o600
    assert stat.S_IMODE(outside.parent.stat().st_mode) == 0o700


def test_a_directory_swapped_for_a_symlink_mid_walk_is_not_followed(tmp_path, vi, monkeypatch):
    outside = _secrets_target(tmp_path)
    room = tmp_path / "memory"
    (room / "notes").mkdir(parents=True)
    (room / "notes" / "key").write_text("x")

    def swap(dir_fd):
        os.rename("notes", "aside", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.symlink(str(outside.parent), "notes", dir_fd=dir_fd)

    done = _swap_hook(monkeypatch, "notes", swap)
    vi.apply(vi.read_table(str(TABLE)), [f"memory={room}"], lambda *_: None)
    assert done
    assert stat.S_IMODE(outside.stat().st_mode) == 0o600
    assert stat.S_IMODE(outside.parent.stat().st_mode) == 0o700


def test_negative_control_the_old_list_then_chmod_walk_loosens_the_target(tmp_path, monkeypatch):
    """What `find ... -exec chmod` did: list paths, then chmod each by name. The same swap,
    done by the same hook, moves the outside file's mode: the wall above is not vacuous."""
    outside = _secrets_target(tmp_path)
    room = tmp_path / "memory"
    (room / "notes").mkdir(parents=True)
    (room / "notes" / "key").write_text("x")
    listed = [os.path.join(top, n) for top, _, files in os.walk(room) for n in files]
    os.unlink(listed[0])
    os.symlink(str(outside), listed[0])
    for path in listed:
        os.chmod(path, 0o660)
    assert stat.S_IMODE(outside.stat().st_mode) == 0o660


def test_a_symlink_to_a_read_only_path_is_only_lchowned_and_does_not_fail_the_run(
        tmp_path, vi):
    ro = tmp_path / "ro" / "uids.table"
    ro.parent.mkdir()
    ro.write_text("t")
    ro.chmod(0o444)
    ro.parent.chmod(0o555)
    room = tmp_path / "memory"
    room.mkdir()
    os.symlink(str(ro), room / "trap")
    logged: list[str] = []
    vi.apply(vi.read_table(str(TABLE)), [f"memory={room}"], logged.append)
    assert any(c[0] == "lchown" and c[1] == "trap" for c in vi.calls)
    assert stat.S_IMODE(ro.stat().st_mode) == 0o444
    ro.parent.chmod(0o755)


def _deep_tree(root: Path, depth: int) -> None:
    """`depth` nested directories (a file at the bottom), built by descriptor because the path
    would be far past PATH_MAX; what the runner's `mkdir -p a/a/a/...` can do."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    for _ in range(depth):
        os.mkdir("a", dir_fd=fd)
        nxt = os.open("a", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    os.close(os.open("leaf", os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=fd))
    os.close(fd)


def _remove_deep(root: Path, depth: int) -> None:
    """Remove `_deep_tree` bottom-up by descriptor: pytest's own cleanup is recursive and
    dies on this tree, failing the suite from a later run on."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    for _ in range(depth):
        nxt = os.open("a", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    os.unlink("leaf", dir_fd=fd)
    for _ in range(depth):
        up = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        os.rmdir("a", dir_fd=up)
        fd = up
    os.close(fd)


def _deepest(root: Path, depth: int) -> tuple[int, int]:
    """(mode of the deepest directory, mode of the file in it)."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    for _ in range(depth):
        nxt = os.open("a", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    leaf = os.stat("leaf", dir_fd=fd)
    out = (stat.S_IMODE(os.fstat(fd).st_mode), stat.S_IMODE(leaf.st_mode))
    os.close(fd)
    return out


DEEP = 400    # the interpreter's limit is LOWERED below this, not the tree raised past 1000: a
              # 3000-deep tree costs minutes of directory lookups on APFS (cubic in depth)


@pytest.fixture()
def shallow_stack():
    """The recursion limit set 100 frames above where this test stands, so a walk that
    recurses once per directory dies on DEEP levels while an iterative one never notices."""
    import inspect
    import sys

    before, limit = sys.getrecursionlimit(), len(inspect.stack(0)) + 100
    sys.setrecursionlimit(limit)
    try:
        yield limit
    finally:
        sys.setrecursionlimit(before)


def test_a_tree_deeper_than_the_recursion_limit_is_walked_and_exits_clean(tmp_path, vi, shallow_stack):
    assert DEEP > shallow_stack
    room = tmp_path / "memory"
    room.mkdir()
    _deep_tree(room, DEEP)
    try:
        logged: list[str] = []
        table = vi.read_table(str(TABLE))
        vi.apply(table, [f"memory={room}"], logged.append)
        owner, dmode, fmode = table["volume"]["memory"]
        assert _deepest(room, DEEP) == (int(dmode, 8), int(fmode, 8))
        assert not [line for line in logged if "skipped" in line], logged[:3]
    finally:
        _remove_deep(room, DEEP)


def test_negative_control_a_recursive_walk_fails_on_the_same_tree(tmp_path, shallow_stack):
    room = tmp_path / "memory"
    room.mkdir()
    _deep_tree(room, DEEP)

    def recursive(fd: int) -> None:
        for name in os.listdir(fd):
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                recursive(child)
            finally:
                os.close(child)

    top = os.open(room, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(RecursionError):
            recursive(top)
    finally:
        os.close(top)
        _remove_deep(room, DEEP)


def test_a_wide_and_deep_tree_never_holds_more_than_two_descriptors(tmp_path, vi, monkeypatch):
    room = tmp_path / "memory"
    room.mkdir()
    for i in range(40):
        (room / f"d{i}" / "x" / "y").mkdir(parents=True)
    open_now, peak = [0], [0]
    real_open, real_close, real_dup = os.open, os.close, os.dup

    def counting_open(*a, **k):
        fd = real_open(*a, **k)
        open_now[0] += 1
        peak[0] = max(peak[0], open_now[0])
        return fd

    def counting_close(fd):
        open_now[0] -= 1
        return real_close(fd)

    def counting_dup(fd):
        open_now[0] += 1
        peak[0] = max(peak[0], open_now[0])
        return real_dup(fd)

    monkeypatch.setattr(os, "open", counting_open)
    monkeypatch.setattr(os, "close", counting_close)
    monkeypatch.setattr(os, "dup", counting_dup)
    vi.apply(vi.read_table(str(TABLE)), [f"memory={room}"], lambda *_: None)
    assert peak[0] <= 4, peak[0]          # the mount point, the current directory, a transient


def test_an_entry_that_is_not_a_file_or_a_directory_is_skipped_outside_a_socket_volume(tmp_path, vi):
    room = tmp_path / "r"
    room.mkdir()
    os.mkfifo(room / "x.fifo")
    logged: list[str] = []
    vi.apply(vi.read_table(str(TABLE)), [f"state={room}"], logged.append)
    assert any("x.fifo" in line and "skipped" in line for line in logged), logged
    assert (room / "x.fifo").exists()


def test_a_socket_volume_holds_sockets_only_and_the_runner_dir_is_emptied_of_the_rest(tmp_path, vi):
    """The runner's directory is the runner's alone. A FIFO, a file, a symlink or a directory in
    it (the agent could write it before this layout) would stop the runner binding runner.sock, so
    each goes: a directory is set aside, never walked. The symlink's target is not touched."""
    room = tmp_path / "r"
    room.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    os.mkfifo(room / "runner.sock.fifo")
    (room / "f").write_text("x")
    os.symlink(outside, room / "link")
    (room / "runner.sock").mkdir()                       # a directory at the socket's name
    (room / "runner.sock" / "deep").mkdir()
    logged: list[str] = []
    vi.apply(vi.read_table(str(TABLE)), [f"runner={room}"], logged.append)
    names = sorted(p.name for p in room.iterdir())
    assert len(names) == 1 and names[0].startswith(".aside-"), names
    assert (room / names[0] / "deep").exists() and list(outside.iterdir()) == []
    vi.apply(vi.read_table(str(TABLE)), [f"runner={room}"], lambda *_: None)   # a rerun leaves it
    assert sorted(p.name for p in room.iterdir()) == names


def test_a_file_fifo_or_directory_planted_at_a_callee_name_cannot_survive(vi):
    """The agent could plant any type at a callee's name in the old shared directory. Whatever it
    is, the callee gets a directory of its own, empty of anything but its sockets."""
    table = vi.read_table(str(TABLE))
    root = Path(tempfile.mkdtemp(prefix="pl"))
    (root / "vault").write_text("x")
    os.mkfifo(root / "sentinel")
    (root / "console").mkdir()
    (root / "console" / "console.sock").mkdir()           # a directory at the socket's name
    (root / "console" / "other").write_text("y")
    vi.apply(table, [f"hops={root}"], lambda *_: None)
    for callee in ("vault", "sentinel", "console"):
        assert (root / callee).is_dir() and not (root / callee).is_symlink(), callee
    assert list((root / "vault").iterdir()) == [] and list((root / "sentinel").iterdir()) == []
    left = sorted(p.name for p in (root / "console").iterdir())
    assert len(left) == 1 and left[0].startswith(".aside-"), left


# ------------------------------------------------------------- the journey's judgement ----


def _journey():

    return journey_view.load()


def test_the_journeys_table_reader_agrees_with_this_files_reader():
    j = _journey()
    mine = load_table(TABLE.read_text(encoding="utf-8"))
    theirs = j.read_uid_table()
    assert theirs["group"] == mine["group"]
    assert theirs["services"] == mine["service"]
    assert {k: v[0] for k, v in theirs["volumes"].items()} == {k: v["owner"] for k, v in mine["volume"].items()}


def test_the_journeys_reader_refuses_a_name_that_is_both_a_service_and_a_host():
    j = _journey()
    text = TABLE.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="already a service"):
        j.read_uid_table(text + "host sentinel 65599\n")
    with pytest.raises(ValueError, match="already a host"):
        j.read_uid_table(text + "service room 65599\n")
    assert j.read_uid_table(text)["hosts"] == {"room": 65520, "roomproxy": 65521}        # the control


def test_the_journeys_uid_check_flags_a_shared_wrong_or_unreadable_uid():
    j = _journey()
    want = {"console": 1, "sentinel": 2}
    assert j.uid_problems(want, {"console": {1}, "sentinel": {2}}) == []
    assert any("share uid" in p for p in j.uid_problems(want, {"console": {1}, "sentinel": {1}}))
    assert any("the table says 2" in p for p in j.uid_problems(want, {"console": {1}, "sentinel": {2, 0}}))
    assert any("no process uid" in p for p in j.uid_problems(want, {"console": {1}}))


def test_no_socket_directory_lets_the_group_create_a_name_in_it():
    """The agent shares the group of every service. A socket directory it can write is one it can
    pre-create a callee's socket name in, and the callee then cannot start. So: setgid (the
    group stays shared), no write for group or other. Control: the shared state volume is
    group-writable, which is how this check would see a regression."""
    table = load_table(TABLE.read_text(encoding="utf-8"))
    for name in ("runner", "hops"):
        mode = int(table["volume"][name]["dir"], 8)
        assert mode & stat.S_ISGID, f"{name} is {oct(mode)}: not setgid"
        assert not mode & stat.S_ISVTX, f"{name} is {oct(mode)}: sticky is not the wall any more"
        assert not mode & 0o022, f"{name} is {oct(mode)}: the group or others can create names in it"
        assert mode & 0o050 == 0o050, f"{name} is {oct(mode)}: callers cannot traverse it"
    assert int(table["volume"]["state"]["dir"], 8) & 0o020


def test_every_hop_callee_gets_a_directory_of_its_own_from_the_table(tmp_path, vi):
    """The hop callees come from the table's `unix` rows, not from a list in the initializer:
    each is made in the hops volume, owned by that callee, 2750. The runner has
    its own volume and gets no directory beside the others'."""
    table = vi.read_table(str(TABLE))
    full = load_table(TABLE.read_text(encoding="utf-8"))
    expected = sorted({h[1] for h in full["hop"] if h[2] == "unix"} - {"runner"})
    assert expected and expected == sorted(vi.hop_callees(table))
    assert full["volume"]["runner"]["owner"] == "runner"
    hops_dir = tmp_path / "hops"
    hops_dir.mkdir()
    vi.apply(table, [f"hops={hops_dir}"], lambda *_: None)
    assert sorted(p.name for p in hops_dir.iterdir()) == expected
    for callee in expected:
        child = hops_dir / callee
        assert child.is_dir() and stat.S_IMODE(child.stat().st_mode) == 0o2750, callee
        assert ("fchown", table["service"][callee], table["group"]) in vi.calls, callee
    # a new callee in the table is picked up with no change to the initializer (control)
    grown = dict(table, hop=[*table["hop"], ("agent", "newcallee", "unix")],
                 service={**table["service"], "newcallee": 65599})
    assert "newcallee" in vi.hop_callees(grown)


def test_the_flat_hops_layout_becomes_one_directory_per_callee_without_root(tmp_path, vi):
    """The old layout had every callee's socket directly in the volume. Run on it: the sockets
    at the top level go (any owner), each callee has its directory, and the top is the sentinel's
    2750. Control: before the run the sockets are there and no directory is."""
    table = vi.read_table(str(TABLE))
    root = Path(tempfile.mkdtemp(prefix="fl"))
    root.chmod(0o3770)
    for name in ("vault.sock", "sentinel.sock", "agent.sock", "console.sock", "vault.sock.1.tmp"):
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(str(root / name))
        dead.close()
    assert len([p for p in root.iterdir() if p.is_socket()]) == 5
    assert not any(p.is_dir() for p in root.iterdir())
    logged: list[str] = []
    vi.apply(table, [f"hops={root}"], logged.append)
    assert [p.name for p in root.iterdir() if not p.is_dir()] == [], "a flat socket survived"
    assert sorted(p.name for p in root.iterdir()) == sorted(vi.hop_callees(table))
    assert stat.S_IMODE(root.stat().st_mode) == 0o2750
    assert any("removed" in line and "vault.sock" in line for line in logged)
    vi.apply(table, [f"hops={root}"], lambda *_: None)                      # idempotent
    assert stat.S_IMODE(root.stat().st_mode) == 0o2750


def test_a_symlink_planted_at_a_callee_name_is_replaced_by_the_directory(vi):
    table = vi.read_table(str(TABLE))
    root = Path(tempfile.mkdtemp(prefix="sy"))
    target = Path(tempfile.mkdtemp(prefix="tg"))
    os.symlink(target, root / "vault")
    vi.apply(table, [f"hops={root}"], lambda *_: None)
    assert (root / "vault").is_dir() and not (root / "vault").is_symlink()
    assert list(target.iterdir()) == []


def test_a_stale_name_that_changed_after_the_lock_is_not_taken(vi, monkeypatch):
    """The directory is locked, then each stale name is looked at again: one that became a
    current uid's socket in between is left, and one that vanished is skipped."""
    root = Path(tempfile.mkdtemp(prefix="rc"))
    for name in ("a.sock", "b.sock"):
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(str(root / name))
        dead.close()
    me = os.getuid()
    walker = vi.Walker(me, os.getgid(), 0o2750, None, lambda *_: None, socket_volume=True,
                       current_uids=frozenset({me + 1}))
    real_lock = walker._lock_for_cleanup

    def lock_then_change(fd):
        real_lock(fd)
        (root / "a.sock").unlink()                        # vanished after the first look
        walker.current_uids = frozenset({me})             # b.sock is now a current uid's

    monkeypatch.setattr(walker, "_lock_for_cleanup", lock_then_change)
    logged: list[str] = []
    walker.log = logged.append
    walker.top(str(root))
    assert (root / "b.sock").exists() and not (root / "a.sock").exists()
    assert any("b.sock" in line and "skipped" in line for line in logged), logged


def test_a_dead_socket_in_a_socket_volume_is_removed_but_elsewhere_still_skipped(tmp_path, vi):
    """The socket volumes hold runtime artifacts only, so a leftover socket goes before owner and
    mode are applied; in any other volume a socket is still logged and left alone."""
    table = vi.read_table(str(TABLE))
    tmp_path = Path(tempfile.mkdtemp(prefix="sk"))                # short: a socket path is ~104 bytes
    for name in ("runner", "state"):
        root = tmp_path / name
        root.mkdir()
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(str(root / "x.sock"))
        dead.close()
    logged: list[str] = []
    vi.apply(table, [f"runner={tmp_path / 'runner'}", f"state={tmp_path / 'state'}"], logged.append)
    assert not (tmp_path / "runner" / "x.sock").exists()
    assert (tmp_path / "state" / "x.sock").exists()                      # negative control
    assert any("removed" in line and "x.sock" in line for line in logged)
    # control: a socket owned by a CURRENT service uid is a live service's, and stays
    live = tmp_path / "runner" / "live.sock"
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(live))
    sock.close()
    walker = vi.Walker(os.getuid(), os.getgid(), 0o3770, None, lambda *_: None,
                       socket_volume=True, current_uids=frozenset({os.getuid()}))
    walker.top(str(tmp_path / "runner"))
    assert live.exists(), "a socket owned by a current service uid was removed"
    assert any("x.sock" in line and "skipped" in line for line in logged)


def test_the_journeys_hop_directory_wall_reads_owner_mode_and_refusals_and_names_a_writable_one():
    j = _journey()

    def observed(table):
        seen = {}
        for path in ("/run/hops", "/run/openassist", *[f"/run/hops/{c}" for c in j.hop_callee_names(table)]):
            callee = path.rsplit("/", 1)[-1]
            owner = {"hops": "sentinel", "openassist": "runner"}.get(callee, callee)
            seen[path] = {"uid": {**table["services"], **table["hosts"]}[owner], "gid": table["group"], "mode": "0o2750",
                          "bind": "EACCES", "mkdir": "EACCES", "rename": "EACCES"}
        seen["/run/hops/agent"].update(bind="OK", mkdir="OK", rename="SKIPPED")
        return seen

    table = j.read_uid_table()
    seen = observed(table)
    assert j.hop_dir_problems(table, seen) == []
    assert "runner" not in j.hop_callee_names(table) and "agent" in j.hop_callee_names(table)
    for change in ({"bind": "OK"}, {"mkdir": "OK"}, {"rename": "OK"}, {"mode": "0o3770"}, {"uid": 1}):
        mutated = {p: dict(r) for p, r in seen.items()}
        mutated["/run/hops/vault"].update(change)
        assert j.hop_dir_problems(table, mutated), change
    # a host party's directory is empty until its service runs: not a failure there, and still one
    # for a container's (control)
    hosted = j.read_uid_table(TABLE.read_text(encoding="utf-8") + "hop sentinel room unix\n")
    empty = observed(hosted)
    empty["/run/hops/room"]["rename"] = "EMPTY"
    assert j.hop_dir_problems(hosted, empty) == []
    empty["/run/hops/vault"]["rename"] = "EMPTY"
    assert j.hop_dir_problems(hosted, empty)
    control = {p: dict(r) for p, r in seen.items()}
    control["/run/hops/agent"]["bind"] = "EACCES"                    # the control must accept
    assert any("the refusals elsewhere prove nothing" in p for p in j.hop_dir_problems(table, control))
