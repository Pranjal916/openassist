"""The migration leg: run the REAL initializers over volumes laid out as an older stack left them.

Runs in a container as root holding ONLY the capabilities compose grants the initializers (plus
SETUID/SETGID so the probes can act as another uid), on a temp tree, with `deploy/volume-init.py` and
`deploy/uids.table` unmodified. Prints one JSON object keyed by seed, each: the tree before and after, a second run's tree,
the initializers' exit codes, and what the agent's uid can open.
`tests/deploy/test_volume_migration.py` holds the table against it.

    python migration_leg.py REPO WORKDIR SEED [SEED ...]

Each SEED is laid out, run and reported in turn on WORKDIR/v, which is then renamed to WORKDIR/done-SEED (the initializers' capabilities cannot remove it). A SEED is one of:
    old       every volume owned 65532 (before the uid split), tokens present
    current   what prod has now: every volume as the first uid-split initializer left it (console-owned
              2770 tops, every file 0660), no gateway_token
    links     `current`, with a symlink at gateway_token and a FIFO at api_token
    hardlinks `current`, with gateway_token and api_token second names for the agent's database files
    renamed   `old`; after the first run the agent's uid renames both closed tokens (one into a subdirectory)
              and the second run must leave them closed. Its controls: a root 0600 file in `memory`, a
              volume with no `closed` row, which the initializer hands to its owner as usual; and in
              `state`, files one detail off the closed shape (agent's 0600, root:group 0640, root:root
              0600), which it hands to the owner too.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

OLD = 65532          # every service's uid before the split
TOKEN = "gateway-token-value\n"


def table_rows(path: Path) -> list[list[str]]:
    return [w for w in (raw.split("#")[0].split() for raw in path.read_text().splitlines()) if w]


def seed(root: Path, rows: list[list[str]], kind: str) -> None:
    uids = {r[1]: int(r[2]) for r in rows if r[0] == "service"}
    gid = next(int(r[1]) for r in rows if r[0] == "group")
    volumes = {r[1]: r for r in rows if r[0] == "volume"}
    for name in volumes:
        top = root / name
        (top / "nested" / "deeper").mkdir(parents=True)
        (top / "nested" / "deeper" / "f.txt").write_text("x")
        (top / "top.txt").write_text("y")
    state = root / "state"
    (state / "data.db").write_text("db")
    (state / "notes.db").write_text("db2")
    (root / "secrets" / ".vault-key").write_text("key")
    (root / "anchor" / "anchor.json").write_text("{}")
    if kind == "renamed":
        (root / CONTROL).write_text("root's\n")
        for name in SHAPES:
            (state / name).write_text("not closed\n")
    if kind in ("old", "renamed"):
        (state / "gateway_token").write_text(TOKEN)
        (state / "api_token").write_text("legacy-api-token\n")
    elif kind == "current":
        (state / "api_token").write_text("legacy-api-token\n")
    elif kind == "links":
        (root / "outside").write_text("outside")
        os.symlink(str(root / "outside"), state / "gateway_token")
        os.mkfifo(state / "api_token")
    elif kind == "hardlinks":
        os.link(state / "data.db", state / "gateway_token")
        os.link(state / "notes.db", state / "api_token")
    for name in ("hops", "runner"):
        old = socket.socket(socket.AF_UNIX)
        old.bind(str(root / name / "old.sock"))
        old.close()
    current = kind not in ("old", "renamed")
    for name, row in volumes.items():
        owner = uids[row[2]] if current else OLD
        for path in [root / name, *sorted((root / name).rglob("*"))]:
            retired = path.is_socket()          # a socket left by a retired uid stays that uid's
            os.chown(path, OLD if retired else owner, gid if current else OLD, follow_symlinks=False)
            if not path.is_symlink() and not path.is_socket() and not path.is_fifo():
                path.chmod(0o2770 if path.is_dir() else 0o660)
    if kind == "renamed":   # the controls: the closed shape elsewhere, and near shapes in `state`
        os.chown(root / CONTROL, 0, gid)
        (root / CONTROL).chmod(0o600)
        for name, (uid_key, file_gid, mode) in SHAPES.items():
            os.chown(state / name, uids[uid_key] if uid_key else 0, gid if file_gid else 0)
            (state / name).chmod(mode)
    if current:
        for path in (state / "data.db", state / "notes.db"):
            os.chown(path, uids["agent"], gid)


def snapshot(root: Path) -> dict[str, list[int]]:
    out = {}
    for path in [root, *sorted(root.rglob("*"))]:
        st = os.lstat(path)
        out[str(path.relative_to(root))] = [st.st_uid, st.st_gid, st.st_mode, st.st_nlink]
    return out


def can(uid: int, gid: int, action: str, path: str) -> bool:
    """Whether a process with this uid and the shared gid can do `action` to `path`."""
    read, write = os.pipe()
    if os.fork() == 0:
        ok = False
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            if action == "read":
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                os.close(fd)
            elif action == "write":
                os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
            ok = True
        except OSError:
            pass
        os.write(write, b"1" if ok else b"0")
        os._exit(0)
    os.wait()
    os.close(write)
    return os.read(read, 1) == b"1"


#: Where the `renamed` seed's agent moves each closed token, and the control's file in `memory`.
RENAMES = {"gateway_token": "moved_token", "api_token": "nested/moved_api"}
CONTROL = "memory/root_only"
#: `state` files one detail off a closed file's root:group 0600: (owner service or None for root,
#: shared group?, mode). The initializer must hand each to the volume's owner.
SHAPES = {"agent_0600": ("agent", True, 0o600), "root_0640": (None, True, 0o640),
          "rootroot_0600": (None, False, 0o600)}


def rename_as(uid: int, gid: int, directory: Path, moves: dict[str, str]) -> dict[str, bool]:
    """Rename each file as this uid with the shared gid; whether each rename went through."""
    read, write = os.pipe()
    if os.fork() == 0:
        out = {}
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
        for src, dst in moves.items():
            try:
                os.rename(directory / src, directory / dst)
                out[src] = True
            except OSError:
                out[src] = False
        os.write(write, json.dumps(out).encode())
        os._exit(0)
    os.wait()
    os.close(write)
    return json.loads(os.read(read, 65536))


def leg(repo: Path, work: Path, kind: str) -> dict:
    rows = table_rows(repo / "deploy" / "uids.table")
    uids = {r[1]: int(r[2]) for r in rows if r[0] == "service"}
    gid = next(int(r[1]) for r in rows if r[0] == "group")
    volumes = [r[1] for r in rows if r[0] == "volume"]
    root = work / "v"
    root.mkdir(parents=True)
    for v in volumes:
        (root / v).mkdir()
    seed(root, rows, kind)
    state = root / "state"
    agent = uids["agent"]
    names = ("gateway_token", "api_token")
    before = {v: snapshot(root / v) for v in volumes}
    reads_before = {n: can(agent, gid, "read", str(state / n)) for n in names if (state / n).exists()}
    writes_before = {n: can(agent, gid, "write", str(state / n)) for n in names if (state / n).exists()}

    def run_initializers() -> tuple[list[int], str]:
        codes, logs = [], []
        for r in rows:
            if r[0] == "initializer":
                pairs = [f"{v}={root / v}" for v in r[2:]]
                done = subprocess.run([sys.executable, str(repo / "deploy" / "volume-init.py"),
                                       str(repo / "deploy" / "uids.table"), *pairs],
                                      capture_output=True, text=True)
                codes.append(done.returncode)
                logs.append(done.stdout + done.stderr)
        return codes, "".join(logs)

    codes, log = run_initializers()
    after = {v: snapshot(root / v) for v in volumes}
    renamed: dict[str, bool] = {}
    if kind == "renamed":
        renamed = rename_as(agent, gid, state, RENAMES)
    codes2, second_log = run_initializers()
    again = {v: snapshot(root / v) for v in volumes}
    probes = {f"{act} {n}": can(agent, gid, act, str(state / n))
              for n in (*names, *RENAMES.values(), "data.db", "notes.db") for act in ("read", "write")
              if os.path.lexists(state / n)}
    if kind == "renamed":
        probes[f"read {CONTROL}"] = can(agent, gid, "read", str(root / CONTROL))
    outside = root / "outside"
    return {"before": before, "after": after, "again": again, "probes": probes,
            "reads_before": reads_before, "writes_before": writes_before,
            "codes": codes, "codes2": codes2, "log": log, "second_log": second_log,
            "renamed": renamed,
            "outside_mode": os.stat(outside).st_mode & 0o7777 if outside.exists() else None,
            "outside_owner": os.stat(outside).st_uid if outside.exists() else None}


def main(repo: Path, work: Path, kinds: list[str]) -> None:
    out = {}
    for kind in kinds:
        out[kind] = leg(repo, work, kind)
        (work / "v").rename(work / f"done-{kind}")
    print(json.dumps(out))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:])
