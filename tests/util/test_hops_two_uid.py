"""Each callee has a directory of its own under the hop directory, and so does the runner."""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
VAULT, AGENT, GATE, RUNNER, GROUP = 65543, 65544, 65542, 65533, 65532

pytestmark = pytest.mark.skipif(
    not (sys.platform == "linux" and os.geteuid() == 0 and shutil.which("setpriv")),
    reason="needs root on Linux with setpriv to run as distinct unprivileged uids")

SNIPPET = textwrap.dedent('''
    import errno, os, socket, sys
    sys.path.insert(0, {repo!r})
    from core.util import hops
    t = hops.parse("group {group}\\nservice vault {vault}\\nservice agent {agent}\\n"
                   "service runner {runner}\\nhop agent vault unix\\nhop agent runner unix\\n")
    op, d = sys.argv[1], sys.argv[2]
    if op == "squat":                      # try to create each name; say what the kernel answered
        for name in sys.argv[3:]:
            s = socket.socket(socket.AF_UNIX)
            try:
                s.bind(os.path.join(d, name))
                print("CREATED", name)
            except OSError as exc:
                print("REFUSED", name, errno.errorcode[exc.errno])
            s.close()
    elif op == "mkdir":
        try:
            os.mkdir(os.path.join(d, sys.argv[3]))
            print("CREATED", sys.argv[3])
        except OSError as exc:
            print("REFUSED", sys.argv[3], errno.errorcode[exc.errno])
    elif op == "start":                    # any callee of the real table starting in its directory
        real = hops.parse(open(os.path.join({repo!r}, "uids.table")).read())
        sock = hops.listen(sys.argv[3], d, table=real)
        print("LISTENING", sys.argv[3], flush=True)
        sock.close()
    elif op == "listen":                   # a callee starting, as the vault does
        sock = hops.listen("vault", d, table=t)
        print("LISTENING", sorted(os.listdir(os.path.join(d, "vault"))), flush=True)
        if sys.argv[3:] == ["hold"]:
            import time
            time.sleep(30)
        sock.close()
    elif op == "bind-flat":                # what the shared directory did: bind beside the others
        sock = socket.socket(socket.AF_UNIX)
        try:
            hops.bind_over(sock, os.path.join(d, "vault.sock"))
            print("BOUND")
        except OSError as exc:
            print("REFUSED", errno.errorcode[exc.errno])
    elif op == "runner":                   # the runner starting in its own directory
        hops.own_the_directory(d, "runner")
        sock = socket.socket(socket.AF_UNIX)
        hops.bind_over(sock, os.path.join(d, "runner.sock"))
        sock.listen(4)
        print("BOUND", sorted(os.listdir(d)), flush=True)
        if sys.argv[3:] == ["hold"]:
            import time
            time.sleep(30)
    elif op == "connect":                  # a caller: connect, then check who holds it
        path = sys.argv[3]
        c = socket.socket(socket.AF_UNIX)
        c.connect(path)
        hops.verify_callee(c, sys.argv[4], t)
        print("CONNECTED", sys.argv[4])
''')


def _as(uid, *args, repo):
    code = SNIPPET.format(repo=str(repo), group=GROUP, vault=VAULT, agent=AGENT, runner=RUNNER)
    return subprocess.run(
        ["setpriv", f"--reuid={uid}", f"--regid={GROUP}", "--clear-groups", "--inh-caps=-all",
         "--bounding-set=-all", sys.executable, "-c", code, *args],
        capture_output=True, text=True, check=False, env={"PATH": os.environ["PATH"]})


@contextlib.contextmanager
def _holding(uid, *args, repo, until: Path):
    """The snippet run as `uid` and kept alive until `until` exists, so a caller can dial it."""
    code = SNIPPET.format(repo=str(repo), group=GROUP, vault=VAULT, agent=AGENT, runner=RUNNER)
    proc = subprocess.Popen(
        ["setpriv", f"--reuid={uid}", f"--regid={GROUP}", "--clear-groups", "--inh-caps=-all",
         "--bounding-set=-all", sys.executable, "-c", code, *args, "hold"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={"PATH": os.environ["PATH"]})
    try:
        for _ in range(100):
            if until.exists():
                break
            time.sleep(0.1)
        else:                                                               # pragma: no cover
            pytest.fail(f"the server never bound {until}")
        yield
    finally:
        proc.kill()
        proc.wait()


def _dir(path: Path, uid: int, mode: int) -> Path:
    path.mkdir(exist_ok=True)
    os.chown(path, uid, GROUP)
    path.chmod(mode)
    return path


@pytest.fixture
def hop_dir():
    """The layout `deploy/volume-init.py` makes: the sentinel's top (2750) and a directory per callee, owned by it."""
    base = Path(tempfile.mkdtemp(prefix="hu"))
    base.chmod(0o755)
    top = _dir(base / "h", GATE, 0o2750)
    _dir(top / "vault", VAULT, 0o2750)
    yield top
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def runner_dir():
    base = Path(tempfile.mkdtemp(prefix="ru"))
    base.chmod(0o755)
    yield _dir(base / "r", RUNNER, 0o2750)
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def repo_copy():
    """A copy every uid can read (the checkout may sit under a private directory)."""
    base = Path(tempfile.mkdtemp(prefix="rp"))
    base.chmod(0o755)
    shutil.copytree(REPO / "core", base / "core",
                    ignore=shutil.ignore_patterns("node_modules", "static", "__pycache__"))
    shutil.copy(REPO / "deploy" / "uids.table", base / "uids.table")
    subprocess.run(["chmod", "-R", "a+rX", str(base)], check=True)
    yield base
    shutil.rmtree(base, ignore_errors=True)


def test_the_room_cannot_create_the_callees_socket_name_and_the_vault_still_starts(
        hop_dir, repo_copy):
    guessed = ["vault.sock", *[f"vault.sock.{pid}.tmp" for pid in
                               [1, *range(os.getpid(), os.getpid() + 50)]]]
    squat = _as(AGENT, "squat", str(hop_dir / "vault"), *guessed, repo=repo_copy)
    assert squat.returncode == 0, squat.stderr
    assert {line.split()[0] for line in squat.stdout.splitlines()} == {"REFUSED"}, squat.stdout
    assert all(line.endswith("EACCES") for line in squat.stdout.splitlines()), squat.stdout
    assert os.listdir(hop_dir / "vault") == []
    first = _as(VAULT, "listen", str(hop_dir), repo=repo_copy)
    assert first.returncode == 0 and "LISTENING" in first.stdout, first.stderr
    again = _as(VAULT, "listen", str(hop_dir), repo=repo_copy)       # a restart over its own dead socket
    assert again.returncode == 0 and "LISTENING" in again.stdout, again.stderr
    assert os.listdir(hop_dir / "vault") == ["vault.sock"]


def test_the_room_cannot_create_a_callee_directory_in_the_parent_either(hop_dir, repo_copy):
    """Otherwise it could plant `newcallee/` ahead of volume-init, or replace a name."""
    out = _as(AGENT, "mkdir", str(hop_dir), "squat", repo=repo_copy)
    assert out.stdout.strip() == "REFUSED squat EACCES", (out.stdout, out.stderr)
    out = _as(AGENT, "squat", str(hop_dir), "vault.sock", repo=repo_copy)
    assert out.stdout.strip() == "REFUSED vault.sock EACCES", (out.stdout, out.stderr)


def test_the_room_can_still_traverse_and_connect_to_the_vault(hop_dir, repo_copy):
    sock = hop_dir / "vault" / "vault.sock"
    with _holding(VAULT, "listen", str(hop_dir), repo=repo_copy, until=sock):
        out = _as(AGENT, "connect", str(hop_dir), str(sock), "vault", repo=repo_copy)
        assert out.stdout.strip() == "CONNECTED vault", (out.stdout, out.stderr)


def test_the_room_cannot_create_the_runners_socket_name_and_the_runner_still_starts(
        runner_dir, repo_copy):
    squat = _as(AGENT, "squat", str(runner_dir), "runner.sock", "runner.sock.1.tmp", repo=repo_copy)
    assert squat.stdout.split() == ["REFUSED", "runner.sock", "EACCES",
                                    "REFUSED", "runner.sock.1.tmp", "EACCES"], squat.stdout
    sock = runner_dir / "runner.sock"
    with _holding(RUNNER, "runner", str(runner_dir), repo=repo_copy, until=sock):
        out = _as(AGENT, "connect", str(runner_dir), str(sock), "runner", repo=repo_copy)
        assert out.stdout.strip() == "CONNECTED runner", (out.stdout, out.stderr)


def test_a_callee_refuses_a_directory_the_room_could_write(hop_dir, repo_copy):
    """Fail closed: if volume-init has not run (or left the group write bit), the vault does not serve from there."""
    (hop_dir / "vault").chmod(0o2770)
    out = _as(VAULT, "listen", str(hop_dir), repo=repo_copy)
    assert out.returncode != 0 and "squat" in out.stderr, (out.stdout, out.stderr)
    (hop_dir / "vault").chmod(0o2750)
    os.chown(hop_dir / "vault", AGENT, GROUP)
    out = _as(VAULT, "listen", str(hop_dir), repo=repo_copy)
    assert out.returncode != 0 and "squat" in out.stderr, "a directory owned by another uid"


def test_control_the_old_shared_sticky_directory_let_the_room_stop_the_vault_starting(repo_copy):
    """Why the layout changed."""
    base = Path(tempfile.mkdtemp(prefix="fl"))
    base.chmod(0o755)
    flat = _dir(base / "h", GATE, 0o3770)
    try:
        assert _as(AGENT, "squat", str(flat), "vault.sock", repo=repo_copy).stdout.split() == [
            "CREATED", "vault.sock"]
        out = _as(VAULT, "bind-flat", str(flat), repo=repo_copy)
        assert out.stdout.strip() == "REFUSED EPERM", (out.stdout, out.stderr)
    finally:
        shutil.rmtree(base, ignore_errors=True)


#: What `volume-init-room` holds in compose (`cap_drop: ALL`, then these four): no DAC_OVERRIDE,
#: so it cannot write into a directory it does not own, whatever it is root.
INIT_CAPS = "-all,+chown,+fowner,+fsetid,+dac_read_search"
CAPEFF = "000000000000001d"          # CHOWN(0) DAC_READ_SEARCH(2) FOWNER(3) FSETID(4)


def _init_caps(*cmd):
    return subprocess.run(
        ["setpriv", f"--bounding-set={INIT_CAPS}", "--no-new-privs", *cmd],
        capture_output=True, text=True, check=False)


def _volume_init():
    import importlib.util
    spec = importlib.util.spec_from_file_location("volume_init_real", REPO / "deploy" / "volume-init.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_control_the_initializers_capabilities_cannot_write_into_a_directory_it_does_not_own():
    """If this does not hold the migration tests below run with more power than the initializer
    has and prove less than they claim."""
    caps = _init_caps("grep", "^CapEff", "/proc/self/status")
    assert caps.stdout.split()[-1] == CAPEFF, caps.stdout
    base = Path(tempfile.mkdtemp(prefix="cp"))
    base.chmod(0o755)
    try:
        theirs = _dir(base / "theirs", AGENT, 0o755)
        write = _init_caps("touch", str(theirs / "x"))
        assert write.returncode != 0 and "denied" in write.stderr, write
        shut = _dir(base / "shut", AGENT, 0o700)
        (shut / "f").write_text("x")
        assert _init_caps("ls", str(shut)).returncode == 0                   # DAC_READ_SEARCH
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _sock(path: Path, uid: int) -> None:
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    s.close()
    path.chmod(0o660)
    os.lchown(path, uid, GROUP)


def _own(path: Path, uid: int, mode: int) -> None:
    os.lchown(path, uid, GROUP)
    if not path.is_symlink():
        path.chmod(mode)


def _seed_flat(case: str, top: Path, runner: Path, svc: dict) -> None:
    """The deployed flat layout (every callee's socket in one 3770 directory the agent can write)."""
    _own(top, svc["sentinel"], 0o3770)
    _own(runner, svc["runner"], 0o3770)
    for name in ("sentinel", "vault", "console", "agent"):
        _sock(top / f"{name}.sock", svc[name])
    _sock(top / "vault.sock.deadbeef.tmp", svc["vault"])
    _sock(runner / "runner.sock", svc["runner"])
    _sock(runner / "evil.sock", svc["agent"])
    if case == "file_or_fifo_at_a_callee_name":
        for name in ("vault", "console"):
            (top / name).write_text("")
            _own(top / name, svc["agent"], 0o666)
        os.mkfifo(top / "sentinel")
        _own(top / "sentinel", svc["agent"], 0o666)
    elif case == "directory_with_a_directory_at_the_socket_name":
        for name in ("vault", "sentinel", "console"):
            (top / name).mkdir()
            _own(top / name, svc["agent"], 0o777)
        (top / "vault" / "vault.sock").mkdir()
        _own(top / "vault" / "vault.sock", svc["agent"], 0o777)
        (top / "sentinel" / "sentinel.sock").write_text("")
        _own(top / "sentinel" / "sentinel.sock", svc["agent"], 0o666)
        _sock(top / "console" / "console.sock", svc["agent"])
    elif case == "directory_at_the_runner_socket_name":
        (runner / "runner.sock").unlink()
        (runner / "runner.sock").mkdir()
        _own(runner / "runner.sock", svc["agent"], 0o777)
        os.mkfifo(runner / "evil.fifo")
        os.symlink("/etc", runner / "link")
    elif case == "symlink_at_a_callee_name":
        os.symlink("/etc", top / "vault")
        os.lchown(top / "vault", svc["agent"], GROUP)
        os.symlink(str(top), top / "sentinel")
    elif case == "long_name_in_the_old_runner_directory":
        (runner / ("d" * 250)).mkdir()
        _own(runner / ("d" * 250), svc["agent"], 0o777)
    elif case == "long_name_in_the_agents_hop_directory":
        (top / "agent").mkdir()
        _own(top / "agent", svc["agent"], 0o2750)
        (top / "agent" / ("d" * 250)).mkdir()
        _own(top / "agent" / ("d" * 250), svc["agent"], 0o777)
    elif case == "callee_owned_directory_with_junk":
        (top / "vault").mkdir()
        _own(top / "vault", svc["vault"], 0o2750)
        (top / "vault" / "vault.sock").mkdir()
        _own(top / "vault" / "vault.sock", svc["vault"], 0o755)
        _sock(top / "vault" / "x.sock", svc["agent"])
    else:
        assert case == "clean"


CASES = ["clean", "file_or_fifo_at_a_callee_name", "directory_with_a_directory_at_the_socket_name",
         "directory_at_the_runner_socket_name", "symlink_at_a_callee_name",
         "callee_owned_directory_with_junk", "long_name_in_the_old_runner_directory",
         "long_name_in_the_agents_hop_directory"]


def _only_sockets_of(directory: Path, uid: int) -> list[str]:
    bad = []
    for entry in directory.iterdir():
        st = entry.lstat()
        if entry.name.startswith(".aside-") and stat.S_ISDIR(st.st_mode) and st.st_uid == 0 \
                and stat.S_IMODE(st.st_mode) == 0o700:
            continue
        if not (stat.S_ISSOCK(st.st_mode) and st.st_uid == uid):
            bad.append(entry.name)
    return bad


@pytest.mark.parametrize("case", CASES)
def test_the_real_initializer_with_its_real_capabilities_migrates_the_flat_layout(case, repo_copy):
    """Seed the deployed state as full root."""
    vi = _volume_init()
    table = vi.read_table(str(REPO / "deploy" / "uids.table"))
    svc, gid = table["service"], table["group"]
    base = Path(tempfile.mkdtemp(prefix="fm"))
    base.chmod(0o755)
    try:
        top, runner = base / "hops", base / "runner"
        top.mkdir()
        runner.mkdir()
        _seed_flat(case, top, runner, svc)
        assert any(p.suffix == ".sock" for p in top.iterdir())                      # the control
        done = _init_caps(sys.executable, str(REPO / "deploy" / "volume-init.py"),
                          str(REPO / "deploy" / "uids.table"), f"runner={runner}", f"hops={top}")
        assert done.returncode == 0, done.stdout + done.stderr
        callees = vi.hop_callees(table)
        assert sorted(p.name for p in top.iterdir() if not p.name.startswith(".aside-")) == sorted(callees)
        st = top.stat()
        assert (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (svc["sentinel"], gid, 0o2750)
        assert all(p.is_dir() and not p.is_symlink() for p in top.iterdir()), list(top.iterdir())
        for callee in callees:
            st = (top / callee).stat()
            assert (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (svc[callee], gid, 0o2750), callee
            assert _only_sockets_of(top / callee, svc[callee]) == [], callee
        st = runner.stat()
        assert (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (svc["runner"], gid, 0o2750)
        assert _only_sockets_of(runner, svc["runner"]) == []
        for callee in callees:
            out = _as(svc[callee], "start", str(top), callee, repo=repo_copy)
            assert out.returncode == 0 and "LISTENING" in out.stdout, (callee, out.stderr[-300:])
            again = _as(svc[callee], "start", str(top), callee, repo=repo_copy)     # a restart
            assert again.returncode == 0, (callee, again.stderr[-300:])
        out = _as(svc["runner"], "runner", str(runner), repo=repo_copy)
        assert out.returncode == 0 and "BOUND" in out.stdout, out.stderr[-300:]
        # a second run beside live sockets changes nothing and takes nothing
        before = sorted((str(p), p.lstat().st_ino) for p in top.rglob("*"))
        again = _init_caps(sys.executable, str(REPO / "deploy" / "volume-init.py"),
                           str(REPO / "deploy" / "uids.table"), f"runner={runner}", f"hops={top}")
        assert again.returncode == 0, again.stderr
        assert sorted((str(p), p.lstat().st_ino) for p in top.rglob("*")) == before
    finally:
        shutil.rmtree(base, ignore_errors=True)
