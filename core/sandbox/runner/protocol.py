"""The wire shape `client.py` and `server.py` both read and write, and a command's child environment.

One JSON line each way, no persistent connection: request `{"command", "cwd", "timeout_s", "trace_id"}`,
reply `{"exit", "output" (base64, capped), "status"}`. With `"stream": true`, zero or more
`{"progress", "bytes", "lines"}` lines (`Snapshots`) come first. Plain dicts: a socket's shape.
"""

from __future__ import annotations

import contextlib
import ctypes
import math
import os
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from core.runtime import RUN_SHELL_ENV
from core.util.fingerprint import sha256_hex

__all__ = ["SOCKET_ENV", "WORKSPACE_ENV", "DEFAULT_WORKSPACE", "MAX_OUTPUT_BYTES", "REAP_ENV",
           "DEFAULT_REAP_S", "EXIT_GRACE_S", "WATCHED_ENV", "LOCK", "SHELL", "HOMES_DIR", "EMPTY_CONFIG", "GIT_FORCED", "USER_CONFIG", "GIT_WRAPPER_DIR",
           "capped", "named_env", "run_home", "reap_wait_s", "run_shell", "escaping", "cancel", "become_reaper", "sweep", "Snapshots", "SNAPSHOT_BYTES", "SNAPSHOT_EVERY_S"]

#: Where the client finds the socket. Unset: `runner_unavailable` unless the driver is `host`. Set and
#: unreachable: `runner_unavailable`, never run anywhere else.
SOCKET_ENV = "OPENASSIST_RUNNER_SOCKET"

#: Where a command runs: the runner's tmpfs in the container lane, elsewhere for tests and the host lane.
WORKSPACE_ENV = "OPENASSIST_WORKSPACE"
DEFAULT_WORKSPACE = "/workspace"

#: stdout+stderr kept for the loop (`core.compaction.domain.inline`): a mebibyte less 8 KiB, else first and
#: last half, since failures print last. Kept under the sentinel's read post
#: (`core.security.turn.READ_MAX_BYTES`, 1 MiB) so no byte the model sees goes unfingerprinted. One cap for
#: both sides.
MAX_OUTPUT_BYTES = 1024 * 1024 - 8 * 1024

#: Seconds `run_shell` waits for the pipes after the group kill (`OPENASSIST_RUNNER_REAP_SECONDS`, default 5):
#: a `setsid()` grandchild escapes the kill and holds them, so past this the pipes are dropped. Unusable
#: raises.
REAP_ENV = "OPENASSIST_RUNNER_REAP_SECONDS"
DEFAULT_REAP_S = 5.0

#: The least `_wait` gives an exited shell to be reaped once its pipes closed (`wait(timeout=0)` would raise).
#: Not a second deadline: a shell still there after this is one.
EXIT_GRACE_S = 0.5

#: Git settings a repository's own config cannot change: each key naming a program that a no-card `git
#: status`, `log` or `diff` runs, passed as command-line settings (`GIT_CONFIG_COUNT`, outranking
#: `.git/config`) and read-only in the shell (`WATCHED_ENV`). No hook, no fsmonitor, `cat` as pager, no
#: signature check, no bare repository by discovery. Per-driver keys (`filter.<d>.clean`, ...) cannot be
#: listed: `gitbin/git` empties them and passes `--no-ext-diff --no-textconv`.
GIT_FORCED = (("core.fsmonitor", "false"), ("core.pager", "cat"), ("core.hooksPath", os.devnull), ("safe.bareRepository", "explicit"),
              ("log.showSignature", "false"), ("gpg.program", os.devnull), ("gpg.openpgp.program", os.devnull),
              ("gpg.x509.program", os.devnull), ("gpg.ssh.program", os.devnull))

#: Names whose value picks the code an ordinary program runs, read-only in the shell (`SHELL`) that `run_shell`
#: locks before the command's first word, so a spelling the gateway (`envchange.go`, `dangerousEnvVars`)
#: missed still cannot set one on that line. A program the line starts gets its own environment, which the
#: gateway reads. `tests/runner/test_protocol.py` keeps the list with the gateway's. An approved command is
#: not locked (`run_shell(locked=False)`, from the signed ticket): it is the line the owner was shown.
WATCHED_ENV = (
    "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "BASH_ENV", "ENV", "PYTHONPATH",
    "PYTHONSTARTUP", "NODE_OPTIONS", "NODE_PATH", "PERL5LIB", "PERL5OPT", "RUBYOPT", "RUBYLIB", "GIT_EXEC_PATH", "GIT_SSH_COMMAND",
    "PROMPT_COMMAND", "GIT_CONFIG_COUNT",
    *(f"GIT_CONFIG_{part}_{i}" for i in range(len(GIT_FORCED)) for part in ("KEY", "VALUE")),
)
LOCK = "readonly " + " ".join(WATCHED_ENV)

#: The `bash` tool's shell: bash, as the gateway reads the line (`gateway/internal/shell/parse.go`, braces expanded), and `sh` only where there is none.
#: `--norc --noprofile`: no file the run's own home holds is read first; `BASH_ENV` never reaches it (`named_env` names every variable).
SHELL = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
_SHELL_ARGS = ("--norc", "--noprofile") if SHELL == "/bin/bash" else ()

#: `PATH` and `LANG` ride through (as in `gateway/internal/childenv.Names`); `HOME` and `TERM` are decided
#: below, never inherited. Naming what is permitted beats filtering: an unknown variable is absent by
#: construction.
_INHERITED = ("PATH", "LANG")

#: Each run's own home: `<workspace>/.homes/<digest of the trace>`, mode 0700, outside every run's folder, so
#: a `.gitconfig` or `.npmrc` one run writes never runs in another's tools. A stopgap: runs share a uid and
#: can still reach a sibling's home; what they cannot do is plant user settings (`USER_CONFIG`).
HOMES_DIR = ".homes"

#: A home nobody has used for this long (and with no command running) is deleted when a new run's home is made: the workspace is a 256 MB tmpfs.
HOME_IDLE_S = 3600.0

#: Each tool's user-wide settings file, pointed at an empty file nothing can write: git's global and system
#: files, npm's user `.npmrc`, pip's config. `PYTHONNOUSERSITE` keeps user site-packages (and a planted
#: `sitecustomize` or `.pth`) off `sys.path`. A project's own file is still read.
EMPTY_CONFIG = os.devnull

def _git_config_env(pairs: tuple[tuple[str, str], ...]) -> dict[str, str]:
    env = {"GIT_CONFIG_COUNT": str(len(pairs))}
    for i, (key, value) in enumerate(pairs):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    return env


USER_CONFIG = {"GIT_CONFIG_GLOBAL": EMPTY_CONFIG, "GIT_CONFIG_NOSYSTEM": "1", "NPM_CONFIG_USERCONFIG": EMPTY_CONFIG,
               "PIP_CONFIG_FILE": EMPTY_CONFIG, "PYTHONNOUSERSITE": "1", **_git_config_env(GIT_FORCED)}

#: The runner's `git`, first on `PATH`: the real one with per-driver program keys empty and
#: `--no-ext-diff --no-textconv`. Through `_safe_path`, so it sits only where this process cannot write.
GIT_WRAPPER_DIR = str(Path(__file__).resolve().parent / "gitbin")
#: A box's only way out is the proxy and CA; a command gets them only when the runner is told it is in a box.
#: `EGRESS_SWITCH_ENV` is read here and never passed on, so other lanes leak no proxy to commands.
EGRESS_SWITCH_ENV = "BOXINIT_EGRESS"
EGRESS_ENV = (
    "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "NO_PROXY", "no_proxy",
    "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO",
    "PIP_CERT", "npm_config_cafile", "PIP_INDEX_URL", "UV_DEFAULT_INDEX", "npm_config_registry", "GOPROXY",
)


def named_env(trace_id: str) -> dict[str, str]:
    """The whole environment a command runs in: only `PATH` and `LANG` inherited, and one `OPENASSIST_*`
    name (`tests/runner/test_server.py` holds there is no second one).

    `HOME` is this run's own (`run_home`) with XDG folders inside and user settings pointed at an empty file
    (`USER_CONFIG`). `PATH` has no relative or workspace entry and puts writable directories after unwritable
    ones (`_safe_path`), so a planted name never shadows the system's."""
    names = _INHERITED + (EGRESS_ENV if os.environ.get(EGRESS_SWITCH_ENV) == "1" else ())
    env = {name: os.environ[name] for name in names if os.environ.get(name)}
    root = _workspace_root()
    env["PATH"] = _safe_path(GIT_WRAPPER_DIR + os.pathsep + (env.get("PATH") or os.defpath), root)
    home = run_home(trace_id)
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["XDG_CACHE_HOME"] = str(home / ".cache")
    env.update(USER_CONFIG)
    env["TERM"] = "dumb"
    env[RUN_SHELL_ENV] = trace_id or "unnamed"
    return env


def _workspace_root() -> Path:
    return Path(os.environ.get(WORKSPACE_ENV) or DEFAULT_WORKSPACE)


def escaping(contained, cwd) -> tuple[str, str] | None:
    """The first of a ticket's `contained` places (`exectoken.Claims.Contained`) that does not land inside the
    workspace, with where it lands, or None. The sentinel placed them by following links on ITS disk, so each
    is resolved again on this one (relative against `cwd`) and must land strictly under the workspace root.
    Checked before the command starts; links the command itself makes are the sentinel's rules
    (`shell.LinkPlaces`, `shell.DestroysOnlyUnder`)."""
    root = os.path.realpath(_workspace_root())
    for place in contained:
        real = os.path.realpath(os.path.join(cwd, place))
        if real == root or not real.startswith(root.rstrip(os.sep) + os.sep):
            return place, real
    return None


def _safe_path(value: str, root: Path) -> str:
    """`PATH` with no empty or relative entry (either one is the command's own cwd), nothing under the workspace, and every directory this process can
    write moved after every one it cannot: a run that drops a `git` into a writable folder on `PATH` does not get it run in place of the system's."""
    inside = os.path.realpath(root)
    fixed: list[str] = []
    writable: list[str] = []
    for entry in value.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        real = os.path.realpath(entry)
        if real == inside or real.startswith(inside.rstrip(os.sep) + os.sep):
            continue
        (writable if os.access(entry, os.W_OK) else fixed).append(entry)
    return os.pathsep.join(dict.fromkeys(fixed + writable))


#: The runs whose home this process has made, by trace, with when each was last asked for (`time.monotonic()`).
_HOMES: dict[str, float] = {}


def _home_key(trace_id: str) -> str:
    """A trace's folder name: a digest, so no spelling of a trace id is a path, and the name says nothing a sibling could not already list."""
    return sha256_hex(trace_id or "unnamed")[:24]


def _fresh_dir(path: Path) -> None:
    """`path` as an empty 0700 directory, whatever was there: a link or a file is removed, not followed, and a directory with everything in it."""
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)
    path.mkdir(mode=0o700)


def run_home(trace_id: str) -> Path:
    """This run's own HOME (`HOMES_DIR`), made empty on first ask whatever a guessing run left there, and
    remade if deleted. Homes idle `HOME_IDLE_S` are deleted. An `OSError` is the caller's: a command with no
    home of its own never runs in a shared one."""
    homes = _workspace_root() / HOMES_DIR
    key = _home_key(trace_id)
    now = time.monotonic()
    with _LIVE_LOCK:
        first = trace_id not in _HOMES
        _HOMES[trace_id] = now
        idle = [t for t, at in _HOMES.items() if now - at > HOME_IDLE_S and t not in _LIVE]
        for t in idle:
            del _HOMES[t]
    if homes.is_symlink() or (homes.exists() and not homes.is_dir()):
        _fresh_dir(homes)
    homes.mkdir(mode=0o700, parents=True, exist_ok=True)
    for t in idle:
        shutil.rmtree(homes / _home_key(t), ignore_errors=True)
    home = homes / key
    if first or home.is_symlink() or not home.is_dir():
        _fresh_dir(home)
    return home


def reap_wait_s() -> float:
    """The post-kill wait: `REAP_ENV` or `DEFAULT_REAP_S`; a value that is not a positive finite
    number of seconds is a `ValueError` naming the variable."""
    raw = os.environ.get(REAP_ENV)
    if raw is None:
        return DEFAULT_REAP_S
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"{REAP_ENV}={raw!r} must be a positive number of seconds")
    return value


#: Running commands by run: each `run_shell`'s process group (the shell leads its session). `cancel` takes a
#: run's groups; `_STOPPED` lets the output say "stopped" rather than `exit -9`.
_LIVE: dict[str, set[int]] = {}
_STOPPED: set[int] = set()
_LIVE_LOCK = threading.Lock()


def cancel(trace_id: str) -> int:
    """Kill every command this run has going, process group and all; answer how many groups. A run with
    none is 0. A process that left the group (`setsid`, a daemon) is `sweep`'s."""
    with _LIVE_LOCK:
        groups = sorted(_LIVE.get(trace_id, ()))
        _STOPPED.update(groups)
    for group in groups:
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass                                    # it exited in the gap; nothing to do
    if groups:
        sweep()
    return len(groups)


# ------------------------------------------------------------------ strays --
#
# A command's process group is not all it started: `setsid`, a double fork or a daemon survives the group
# kill and keeps writing the workspace. The runner is PID 1, so orphans become its children: `sweep` kills
# each one no running command owns (not in such a command's session or below it) and reaps the rest.
# A stopgap until one runner per run lineage.

#: Linux's `prctl` option that makes a process the parent every orphan below it is handed to: what PID 1 already is.
_PR_SET_CHILD_SUBREAPER = 36

#: Whether this process sweeps: only the runner's own `serve` turns it on (`become_reaper`), never the host lane, whose process is the agent itself.
_REAPER = False

#: How long `sweep` waits for what it killed to be reaped, in seconds. What is not reaped by then is reaped by the next sweep.
REAP_AFTER_KILL_S = 0.5


def become_reaper(adopt_orphans: bool = False) -> bool:
    """Turn sweeping on and answer whether it did: on Linux as PID 1, or with `adopt_orphans` as a
    `PR_SET_CHILD_SUBREAPER`. Anywhere else False: a non-PID-1 process has children that are not commands."""
    global _REAPER
    if not sys.platform.startswith("linux") or not os.path.isdir("/proc/self"):
        return False
    if os.getpid() != 1:
        if not adopt_orphans:
            return False
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
            return False
    _REAPER = True
    return True


def _processes() -> dict[int, tuple[int, int, str]]:
    """Every process this one can see, as `pid -> (parent pid, session id, state)`, read from `/proc/<pid>/stat` (after the command name's
    closing bracket, which may itself hold spaces and brackets). A process that exits while it is read is left out."""
    table: dict[int, tuple[int, int, str]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as fh:
                fields = fh.read().rsplit(b")", 1)[1].split()
        except (OSError, IndexError):
            continue
        table[int(name)] = (int(fields[1]), int(fields[3]), fields[0].decode())
    return table


def _below(table: dict[int, tuple[int, int, str]], roots: set[int]) -> set[int]:
    """`roots` and every process under one of them, by parent pid."""
    children: dict[int, list[int]] = {}
    for pid, (parent, _sid, _state) in table.items():
        children.setdefault(parent, []).append(pid)
    seen: set[int] = set()
    todo = list(roots)
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        todo.extend(children.get(pid, ()))
    return seen


def sweep() -> int:
    """Kill and reap every process under this one that no running command owns; answer how many. Run at a
    command's end and on `serve`'s timer; a no-op unless `become_reaper` ran. Held under `_LIVE_LOCK`, as
    `run_shell` holds it between start and register, so no command is swept in between."""
    if not _REAPER:
        return 0
    me = os.getpid()
    with _LIVE_LOCK:
        shells = {group for groups in _LIVE.values() for group in groups}
        running = shells - _STOPPED
        table = _processes()
        owned = _below(table, {pid for pid, (_p, sid, _s) in table.items() if sid in running})
        doomed = sorted(_below(table, {me}) - owned - {me})
        for pid in doomed:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
    _reap(shells, set(doomed))
    return len(doomed)


def _reap(shells: set[int], doomed: set[int]) -> None:
    """Collect dead children so none stays a zombie under PID 1 (never a command's shell: `Popen` collects
    those), looking again until none is left or `REAP_AFTER_KILL_S` passes."""
    me = os.getpid()
    deadline = time.monotonic() + REAP_AFTER_KILL_S
    while True:
        with _LIVE_LOCK:                            # read again each pass: a shell started after `sweep` took its list is a command's, and its `Popen` collects it
            shells = shells | {group for groups in _LIVE.values() for group in groups}
        waiting = [pid for pid, (parent, _sid, state) in _processes().items()
                   if parent == me and pid not in shells and (state == "Z" or pid in doomed)]
        for pid in waiting:
            with contextlib.suppress(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)
        if not waiting or time.monotonic() > deadline:
            return
        time.sleep(0.01)


def run_shell(command: str, *, cwd, env: dict[str, str], timeout_s: float, locked: bool = True, trace_id: str = "",
              on_output=None) -> tuple[str, int | None, bytes]:
    """`SHELL -c command` as its own session leader, with `WATCHED_ENV` read-only unless `locked` is False,
    so a timeout kills the whole process group: a backgrounded grandchild would otherwise keep a pid and a
    pipe.

    Returns `(status, exit, raw)`: `"ok"` or `"timeout"`; the exit code or `None` on timeout; everything the
    process wrote. An `OSError` (could not start) is the caller's. `on_output(chunk)` gets each chunk, and
    `b""` at least every `SNAPSHOT_EVERY_S` while quiet; it changes nothing `raw` holds.
    """
    with _LIVE_LOCK:                                # started and registered in one step: a `sweep` between the two would take it for a stray
        proc = subprocess.Popen([SHELL, *_SHELL_ARGS, "-c", f"{LOCK}; {command}" if locked else command], cwd=str(cwd), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        group = proc.pid                            # a session leader: its pid is its group's and its session's
        _LIVE.setdefault(trace_id, set()).add(group)
    try:
        status, exit_code, raw = _wait(proc, timeout_s, on_output)
    finally:
        with _LIVE_LOCK:
            _LIVE.get(trace_id, set()).discard(group)
            if not _LIVE.get(trace_id):
                _LIVE.pop(trace_id, None)
            stopped = group in _STOPPED
            _STOPPED.discard(group)
        sweep()                                     # what it left running in a session of its own dies with it
    return status, exit_code, raw + b"\n[stopped by you]" if stopped else raw


#: How much one `os.read` takes off a pipe. Every byte a command prints passes through here and is kept or dropped on the spot.
_CHUNK = 64 * 1024

#: Room for the line that says how much is missing, which the cap's own text counts on top of `MAX_OUTPUT_BYTES`.
_MARKER_ROOM = 128


class _Pipe:
    """What a pipe keeps while read: its first `MAX_OUTPUT_BYTES // 2` bytes, a ring of its last as many, and
    the count. A gigabyte of output costs about a mebibyte, so one command cannot exhaust the runner's memory.
    The ring is trimmed at twice its share, so output up to the cap stays whole and trims stay cheap."""

    __slots__ = ("head", "tail", "total")

    def __init__(self) -> None:
        self.head, self.tail, self.total = bytearray(), bytearray(), 0

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        room = _HALF - len(self.head)
        if room > 0:
            self.head += chunk[:room]
        self.tail += chunk
        if len(self.tail) > 2 * _HALF:
            del self.tail[:-_HALF]

    def first(self) -> bytes:
        return bytes(self.head)

    def last(self) -> bytes:
        return bytes(self.tail[-_HALF:])

    def whole(self) -> bytes:
        """Every byte, valid while `total <= MAX_OUTPUT_BYTES`: the ring has not been trimmed yet."""
        return bytes(self.tail)


_HALF = MAX_OUTPUT_BYTES // 2


def _joined(out: _Pipe, err: _Pipe) -> bytes:
    """What the model is shown of a command: stdout then stderr kept whole to `MAX_OUTPUT_BYTES`, and beyond it the first and last half of the two together."""
    if out.total + err.total <= MAX_OUTPUT_BYTES:
        return out.whole() + err.whole()
    first = (out.first() + err.first())[:_HALF]
    last = (out.last() + err.last())[-_HALF:]
    return _both_ends(first, last, out.total + err.total)


def _both_ends(first: bytes, last: bytes, total: int) -> bytes:
    """`first`, a line saying how many of `total` bytes are not kept, and `last`: each end cut on a line, so no half line sits at the join (a command prints its
    failure at the end, and the half of a line there reads as something it did not print). An end with no line break in it is kept as it is."""
    kept_first = first[:first.rfind(b"\n") + 1] or first
    kept_last = last[last.find(b"\n") + 1:] or last
    missing = total - len(kept_first) - len(kept_last)
    lead = b"" if kept_first.endswith(b"\n") else b"\n"
    return kept_first + lead + f"… {missing:,} bytes from the middle are not kept …\n".encode() + kept_last


def _drain(proc: subprocess.Popen, pipes: dict, deadline: float, on_output=None) -> bool:
    """Read both pipes into their `_Pipe`s until each has closed (True) or `deadline` (a `time.monotonic()`) passes first (False). One thread, as `communicate`
    read them, so closing the pipes afterwards cannot meet a reader. `on_output` is `run_shell`'s; a failure in it never fails the command."""
    with selectors.DefaultSelector() as ready:
        for pipe, kept in pipes.items():
            ready.register(pipe, selectors.EVENT_READ, kept)
        while ready.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            events = ready.select(min(left, SNAPSHOT_EVERY_S) if on_output else left)
            for key, _ in events:
                chunk = os.read(key.fd, _CHUNK)
                if chunk:
                    key.data.feed(chunk)
                    _tell(on_output, chunk)
                else:
                    ready.unregister(key.fileobj)
            if not events:
                _tell(on_output, b"")
    return True


def _tell(on_output, chunk: bytes) -> None:
    if on_output is not None:
        with contextlib.suppress(Exception):    # a watcher that fails is no one's concern; the command's own output is
            on_output(chunk)


#: A live snapshot: at most this many last bytes of both pipes, sent at most once per `SNAPSHOT_EVERY_S` when
#: bytes arrived. Not a delta, so a lost one costs nothing.
SNAPSHOT_BYTES = 4096
SNAPSHOT_EVERY_S = 0.5


class Snapshots:
    """`run_shell`'s `on_output`, turned into `send(tail, total_bytes, total_lines)` calls under the limits above, so both lanes (the socket and the host)
    hand the agent the same shape. The clock starts when the command does, so one that ends inside the first interval sends nothing; a quiet pipe flushes what is pending."""

    __slots__ = ("send", "tail", "total", "lines", "sent_at", "pending", "clock")

    def __init__(self, send, clock=time.monotonic) -> None:
        self.send, self.clock = send, clock
        self.tail, self.total, self.lines, self.sent_at, self.pending = bytearray(), 0, 0, clock(), False

    def __call__(self, chunk: bytes) -> None:
        if chunk:
            self.total += len(chunk)
            self.lines += chunk.count(b"\n")
            self.tail += chunk[-SNAPSHOT_BYTES:]
            del self.tail[:-SNAPSHOT_BYTES]
            self.pending = True
        now = self.clock()
        if self.pending and now - self.sent_at >= SNAPSHOT_EVERY_S:
            self.sent_at, self.pending = now, False
            self.send(bytes(self.tail), self.total, self.lines)


def _wait(proc: subprocess.Popen, timeout_s: float, on_output=None) -> tuple[str, int | None, bytes]:
    out, err = _Pipe(), _Pipe()
    pipes = {proc.stdout: out, proc.stderr: err}
    try:
        deadline = time.monotonic() + timeout_s
        if _drain(proc, pipes, deadline, on_output):
            try:
                proc.wait(timeout=max(deadline - time.monotonic(), EXIT_GRACE_S))
            except subprocess.TimeoutExpired:
                pass                                # the pipes closed and the shell did not leave: the same as a command that never ended
            else:
                return "ok", proc.returncode, _joined(out, err)
        _kill_group(proc)
        _sweep_after(proc)
        if not _drain(proc, pipes, time.monotonic() + reap_wait_s()):
            # A setsid'd orphan holds the pipes: keep what was read, drop our ends, reap the dead shell.
            for pipe in pipes:
                pipe.close()
            proc.wait(timeout=reap_wait_s())
        else:
            proc.wait(timeout=reap_wait_s())
        return "timeout", None, _joined(out, err)
    except OSError:
        # A failed read ends the call and drops the run from `_LIVE`, where Stop could no longer name it, so
        # the group is killed and the shell reaped first.
        _kill_group(proc)
        with contextlib.suppress(Exception):
            proc.wait(timeout=reap_wait_s())
        raise
    finally:
        for pipe in pipes:
            if not pipe.closed:
                pipe.close()


def _sweep_after(proc: subprocess.Popen) -> None:
    """A timed-out command no longer owns anything: mark it stopped for the sweep (as `cancel` does), so a `setsid`'d orphan holding its pipes dies
    now rather than after `reap_wait_s`. `run_shell` takes the mark off; the command's own output does not say "stopped by you" for a timeout."""
    if not _REAPER:
        return
    with _LIVE_LOCK:
        timed_out = proc.pid not in _STOPPED
        _STOPPED.add(proc.pid)
    sweep()
    if timed_out:
        with _LIVE_LOCK:
            _STOPPED.discard(proc.pid)


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGKILL to the WHOLE GROUP, not just the pid `Popen` tracks: `start_new_session=True` made this shell a new process group leader, so everything it forked
    shares its pgid and dies with one signal to it rather than one signal per grandchild."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except ProcessLookupError:
        pass  # it exited in the gap between the timeout and the kill; nothing to do


def capped(raw: bytes) -> str:
    """stdout+stderr, whole up to `MAX_OUTPUT_BYTES`, else first and last half with a line saying how much is
    missing: the one place this happens. `run_shell`'s output is already within `_MARKER_ROOM` of the cap."""
    if len(raw) <= MAX_OUTPUT_BYTES + _MARKER_ROOM:
        return raw.decode(errors="replace")
    return _both_ends(raw[:_HALF], raw[-_HALF:], len(raw)).decode(errors="replace")
