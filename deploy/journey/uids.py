"""Every trusted container runs as its own uid, every volume belongs to the table, and a shared volume stays shared."""

from __future__ import annotations

from . import kit as J


def uid_problems(expected: dict[str, int], live: dict[str, set[int]]) -> list[str]:
    """Every process of a container is its table uid, and no two containers share one."""
    problems = []
    for name, want in expected.items():
        got = live.get(name)
        if not got:
            problems.append(f"{name}: no process uid could be read")
        elif got != {want}:
            problems.append(f"{name}: processes run as {sorted(got)}, the table says {want}")
    seen: dict[int, str] = {}
    for name, uids in live.items():
        for uid in uids:
            if uid in seen and seen[uid] != name:
                problems.append(f"{name} and {seen[uid]} share uid {uid}")
            seen[uid] = name
    return problems


def _live_uids(service: str) -> set[int]:
    """Every process uid in the service's container, from `docker top` (the sentinel's image has no shell)."""
    cid = (J.compose("ps", "-q", service, check=False).stdout or "").strip()
    if not cid:
        return set()
    # `pid` because the daemon refuses a ps format without it.
    done = J._docker("top", cid, "-eo", "uid,pid")
    rows = [line.split()[0] for line in (done.stdout or "").splitlines()[1:] if line.split()]
    return {int(r) for r in rows if r.isdigit()}


def assert_every_trusted_container_runs_as_its_own_uid() -> None:
    """SO_PEERCRED names a caller only when every trusted service is its own uid; the writers' umask is read off PID 1."""
    table = J.read_uid_table()
    expected = dict(table["services"])
    live = {name: _live_uids(name) for name in expected}
    problems = uid_problems(expected, live)
    J.say("every trusted container runs as the uid deploy/uids.table gives it, none shared",
        not problems, "; ".join(problems) + f" (live: { {n: sorted(u) for n, u in live.items()} })")

    # The negative control: the sentinel put in the console's uid must be named.
    twin = {**live, "sentinel": set(live.get("console", set()))}
    caught = uid_problems(expected, twin)
    J.say("the uid check names two services sharing a uid", any("share uid" in c for c in caught), "; ".join(caught))

    for service, want in (("console", "0007"), ("agent", "0007"), ("vault", "0077"), ("rooms", "0077")):
        done = J.compose("exec", "-T", service, "grep", "^Umask:", "/proc/1/status", check=False)
        said = (done.stdout or "").strip()
        J.say(f"{service} runs with umask {want}, so what it writes is as shared as its volumes",
            said.endswith(want), said or (done.stderr or "").strip()[:120])


def _volume_snapshot() -> dict[str, tuple[int, int, int]]:
    """`{path: (uid, gid, mode)}` of every volume entry, from a read-only one-shot run as root (to walk 0700 dirs)."""
    mounts: list[str] = []
    for name in J.read_uid_table()["volumes"]:
        mounts += ["-v", f"{J.PROJECT}_{name}:/v/{name}:ro"]
    script = ("import os, json\n"
              "out = {}\n"
              "for top, dirs, files in os.walk('/v'):\n"
              "    for n in [''] + dirs + files:\n"
              "        p = os.path.join(top, n) if n else top\n"
              "        st = os.lstat(p)\n"
              "        out[p] = [st.st_uid, st.st_gid, st.st_mode & 0o7777]\n"
              "print(json.dumps(out))\n")
    done = J._docker("run", "--rm", "--network", "none", "--user", "0:0",
                   "--cap-drop", "ALL", "--cap-add", "DAC_READ_SEARCH", *mounts,
                   "--entrypoint", "python", "openassist:local", "-c", script, timeout=120)
    return {k: tuple(v) for k, v in (J.last_json(done.stdout or "") or {}).items()}


def _shape(entry: tuple[int, int, int]) -> str:
    """`65541:65532 2750`."""
    return f"{entry[0]}:{entry[1]} {entry[2]:04o}"


def assert_every_volume_belongs_to_the_table_and_a_second_init_changes_nothing() -> None:
    """Every volume, top and contents, is as the table says, and a second initializer run changes nothing."""
    table = J.read_uid_table()
    before = _volume_snapshot()
    J.say("the volumes could be inspected", bool(before))
    if not before:
        return
    gid = table["group"]
    wrong = []
    for name, (owner, dmode, _fmode) in table["volumes"].items():
        uid = table["services"][owner]
        top = before.get(f"/v/{name}")
        if top is None:
            wrong.append(f"/v/{name} is missing")
        elif (top[0], top[1], top[2]) != (uid, gid, int(dmode, 8)):
            wrong.append(f"/v/{name} is {top[0]}:{top[1]} {top[2]:04o}, want {uid}:{gid} {dmode}")
    J.say("every volume is owned and moded as deploy/uids.table says", not wrong, "; ".join(wrong[:5]))

    # Every entry, not the top: keys and anchor are one uid's with no group/other bit; the ledger is the sentinel's alone.
    loose = []
    for name, (owner, _d, _f) in table["volumes"].items():
        if name not in ("secrets", "anchor", "audit", "fileindex", "skills", "documents", "memwrite"):
            continue
        uid = table["services"][owner]
        for path, (u, g, mode) in before.items():
            if not (path == f"/v/{name}" or path.startswith(f"/v/{name}/")):
                continue
            if u != uid:
                loose.append(f"{path} is owned by {u}, not {uid}")
            if name in ("secrets", "anchor", "documents", "memwrite") and mode & 0o077:
                loose.append(f"{path} carries group/other bits {mode:04o}")
            if name == "audit" and mode & 0o022:
                loose.append(f"{path} is writable beyond its owner {mode:04o}")
    J.say("every entry under secrets, anchor, documents and the notes' write trail is one uid's alone, and audit is only the "
        "sentinel's to write", not loose, "; ".join(loose[:5]))

    for init in ("volume-init-room", "volume-init-rails"):
        again = J.compose("run", "--rm", "--no-deps", "-T", init, check=False, timeout=180)
        J.say(f"{init} runs again", again.returncode == 0, ((again.stdout or "") + (again.stderr or "")).strip()[-200:])
    after = _volume_snapshot()
    changed = [p for p, v in before.items() if p in after and after[p] != v]
    J.say("a second run of the volume initializer changes no owner or mode", not changed,
        "; ".join(f"{p}: {_shape(before[p])} -> {_shape(after[p])}" for p in changed[:60]))


def assert_a_file_one_service_creates_on_a_shared_volume_is_writable_by_the_other() -> None:
    """Umask 0007 and the setgid directory let the agent write what the console made on `state`, and the console read it back."""
    make = (
        "import sqlite3, os\n"
        "from core.cli.entry import _share_files_with_the_group as share\n"
        "from core.util.shared_file import create_group_writable\n"
        "share()\n"
        "os.makedirs('/data/journey-share', exist_ok=True)\n"
        "open('/data/journey-share/trail.jsonl', 'w').write('console\\n')\n"
        "create_group_writable('/data/journey-share/x.db')\n"
        "db = sqlite3.connect('/data/journey-share/x.db')\n"
        "db.execute('pragma journal_mode=wal'); db.execute('create table t(v)')\n"
        "db.execute(\"insert into t values ('console')\"); db.commit()\n"
        "print('made')\n")
    J.say("the console creates a file and a WAL database on a shared volume", "made" in J.in_console(make))
    use = (
        "import sqlite3\n"
        "open('/data/journey-share/trail.jsonl', 'a').write('agent\\n')\n"
        "db = sqlite3.connect('/data/journey-share/x.db')\n"
        "db.execute(\"insert into t values ('agent')\"); db.commit()\n"
        "print('wrote')\n")
    said = J.in_agent(use)
    J.say("the agent, another uid, appends to that file and writes to that database", "wrote" in said, said.strip()[-160:])
    back = J.in_console(
        "import sqlite3\n"
        "print(open('/data/journey-share/trail.jsonl').read().split())\n"
        "print(sorted(r[0] for r in sqlite3.connect('/data/journey-share/x.db')"
        ".execute('select v from t')))\n")
    J.say("the console reads both writers' lines back", back.count("'agent'") == 2, back[-160:])
    J.in_console("import os, glob\n"
           "[os.remove(p) for p in glob.glob('/data/journey-share/*')]\n"
           "os.rmdir('/data/journey-share')")
