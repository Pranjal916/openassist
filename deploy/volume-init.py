"""Apply deploy/uids.table to named volumes: owner, group and mode, recursively.

    volume-init.py TABLE NAME=DIR [NAME=DIR ...]

NAME is a volume in the table, DIR is where this container has it mounted. Runs as root
before the services that use the volume start, and again on every `up`, so it can run while
the agent is live and writing the same tree.

IT NEVER ACTS ON A PATH STRING AFTER LOOKING AT IT. Every entry is opened relative to its
parent's file descriptor with O_NOFOLLOW, its type is checked on the descriptor, and
fchown/fchmod are done on that descriptor. A symlink swapped in between the listing and the
change is refused by the open (ELOOP) and skipped; a symlink is itself only lchown'd, never
chmod'd through. A path that vanished or became something else mid-walk is logged and
skipped, never fatal: a volume the agent can write must not be able to fail the stack's start.

Idempotent: absolute owner and modes, so a second run changes nothing. It is also the
migration for volumes written when every service was 65532, and for the `hops` volume's old
flat layout (every callee's socket directly in it).

A `closed` row names files at the top of a volume that no service in the container lane reads
(the console and the sentinel get their tokens from the environment). They are made root's and 0600
through a no-follow descriptor, so the agent's uid, which shares the volume, can neither read nor
rewrite them. Never moved, never deleted. A name that is not a plain single-link file (a link, a FIFO,
a second name for another file) is left alone and logged, and a failure on one is logged and the run
carries on: these files are unused here, and the stack must start.

A CLOSED FILE STAYS CLOSED UNDER ANY NAME. The volume is group-writable without a sticky bit, so the agent
can rename a closed file (a rename needs write on the directory, not on the file). In a volume with a
`closed` row the walk therefore never re-owns a file that is root:group and 0600, wherever it now sits: that
is the shape `closed` leaves, and handing it back to the owner at 0660 would let the group read it.
"""

from __future__ import annotations

import errno
import os
import secrets
import stat
import sys

#: Why an entry is left alone rather than failing the run: it moved or changed type while we
#: walked, which only a live writer can cause.
SKIPPABLE = {errno.ENOENT, errno.ELOOP, errno.ENOTDIR, errno.ENXIO}

#: A socket directory while it is being cleaned: root writes, the group only reads and searches
#: (a live caller can still connect), no one else gets in.
LOCKED_MODE = 0o2750

#: What a directory put aside is called: the name it had, behind this prefix.
ASIDE = ".aside-"

#: A `closed` row's file mode (owner root): the group can neither read nor write it.
CLOSED_MODE = 0o600


def read_table(path: str) -> dict:
    table: dict = {"group": None, "service": {}, "volume": {}, "hop": [], "closed": []}
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    for raw in lines:
        words = raw.split("#")[0].split()
        if not words:
            continue
        if words[0] == "group":
            table["group"] = int(words[1])
        elif words[0] in ("service", "host"):    # a host party owns its hop directory too
            table["service"][words[1]] = int(words[2])
        elif words[0] == "volume":
            table["volume"][words[1]] = (words[2], words[3], words[4])
        elif words[0] == "closed":
            if len(words) < 3:
                raise SystemExit(f"volume-init: unreadable row {raw!r}: `closed <volume> <file>...`")
            table["closed"].append({"volume": words[1], "files": words[2:]})
        elif words[0] == "hop" and len(words) >= 4:
            table["hop"].append((words[1], words[2], words[3]))
    return table


def hop_callees(table: dict) -> list[str]:
    """The callees that get a directory of their own inside the `hops` volume: every callee of
    a `unix` hop row except one that has a volume of its own (the runner's)."""
    out = []
    for _caller, callee, transport in table["hop"]:
        own_volume = table["volume"].get(callee, (None,))[0] == callee
        if transport == "unix" and not own_volume and callee not in out:
            if callee not in table["service"]:
                raise SystemExit(f"volume-init: hop callee {callee} is not a service in the table")
            out.append(callee)
    return out


class Walker:
    """Depth-first, iterative, and holding at most two directory descriptors at a time.

    NO RECURSION: a tree a few thousand levels deep (one `mkdir -p` in the runner's shell)
    would otherwise raise RecursionError and fail the start of every service. NO DESCRIPTOR
    PER LEVEL: the same tree would exhaust the process's descriptors. So only the directory
    being worked on is open (plus the mount point); the ancestors are a stack of
    (device, inode, subdirectory names still to visit). To go back up it opens `..` of the
    current directory by descriptor and checks the result is the very directory the stack
    recorded; if the tree was reshaped under the walk it reopens that path from the mount
    point, one O_NOFOLLOW name at a time, and if even that is not the recorded directory it
    stops, logs, and leaves the rest for the next run.
    """

    def __init__(self, uid: int, gid: int, dmode: int, fmode: int | None, log=print,
                 socket_volume: bool = False, current_uids: frozenset[int] = frozenset(),
                 skip_top: frozenset[str] = frozenset(), keep_closed: bool = False):
        self.uid, self.gid, self.dmode, self.fmode, self.log = uid, gid, dmode, fmode, log
        # Names at the mount point that another pass owns (a `closed` row's files).
        self.skip_top = skip_top
        # Set for a volume with a `closed` row: a file that is root:group and 0600 is a closed file,
        # possibly renamed by the group, and is left as it is. The group cannot change a root file's
        # gid or mode, so it cannot make one of its own look closed, nor a closed one look open.
        self.keep_closed = keep_closed
        # Set only for a socket volume: a socket there whose owner is not one of the table's
        # service uids is a retired uid's leftover and goes. A live service's socket is owned by
        # a current uid and is never touched (the initializers run again beside a running stack).
        self.socket_volume = socket_volume
        self.current_uids = current_uids

    def _skip(self, where: str, why: str) -> None:
        self.log(f"volume-init: skipped {where}: {why}")

    def top(self, path: str) -> None:
        """The mount point itself: named by the compose file, not by anything the agent writes."""
        topfd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self.walk(topfd, path)
        finally:
            os.close(topfd)

    @staticmethod
    def _ident(fd: int) -> tuple[int, int]:
        st = os.fstat(fd)
        return (st.st_dev, st.st_ino)

    def _enter(self, fd: int, where: str, top: bool = False) -> tuple[tuple[int, int], list[str]]:
        """Own this directory, handle its non-directory entries, and return its identity and
        the names of its subdirectories (names only: nothing is held open for them)."""
        if self.socket_volume:
            st = os.fstat(fd)
            if (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) != (self.uid, self.gid, self.dmode):
                # Not yet in its final shape (the old layout let the group create here): close
                # it to the group before looking, so nothing is planted behind the scan.
                self._lock_for_cleanup(fd)
            self._drop_retired_sockets(fd, where)
        os.fchown(fd, self.uid, self.gid)
        os.fchmod(fd, self.dmode)
        subdirs: list[str] = []
        with os.scandir(fd) as entries:
            for entry in entries:
                if top and entry.name in self.skip_top:
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                if is_dir:
                    if not (self.socket_volume and entry.name.startswith(ASIDE)):
                        subdirs.append(entry.name)
                else:
                    self._leaf(fd, entry.name, f"{where}/{entry.name}")
        return self._ident(fd), subdirs

    def _keeps(self, name: str, st: os.stat_result) -> bool:
        """A socket volume keeps a socket its owner made, and the root-owned directories it put
        aside itself; everything else in it is not the owner's."""
        if stat.S_ISSOCK(st.st_mode):
            return st.st_uid in self.current_uids
        return (stat.S_ISDIR(st.st_mode) and name.startswith(ASIDE)
                and st.st_uid in (0, os.geteuid()))

    def _drop_retired_sockets(self, fd: int, where: str) -> None:
        """Empty a socket volume's directory of everything that is not a live socket of a
        current uid: a socket of another owner (the agent's, or a retired uid's), a file, a
        FIFO, a symlink (never followed) or a directory. A socket owned by a current uid is
        live and is skipped.

        A socket volume holds sockets and nothing else, and the agent could write here under the
        old layout, so what it planted is not trusted: a planted file or directory at the
        socket's name would stop its owner binding there for good. This container has no
        DAC_OVERRIDE, so, only when there is something to take, the directory is made root's
        first (CHOWN needs no write bit; the group keeps read and search, so a live caller can
        still connect). A planted directory is not deleted: it is renamed to `.aside-<16 hex>`
        in the same directory (a same-directory rename needs no write on the directory itself),
        and made root's and 0700 so nothing in it can be reached; a tree is never walked here,
        so a deep one cannot exhaust descriptors or the stack. A volume with nothing to take is
        not touched here."""
        taken = []
        with os.scandir(fd) as entries:
            for entry in entries:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not self._keeps(entry.name, st):
                    taken.append(entry.name)
        if not taken:
            return
        self._lock_for_cleanup(fd)
        for name in taken:
            # The directory was writable by another uid until the lock above: look again, on
            # the entry itself, and take only what is still not the owner's.
            try:
                now = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if self._keeps(name, now):
                self._skip(f"{where}/{name}", "changed while it was being cleaned")
                continue
            if stat.S_ISDIR(now.st_mode):
                self._put_aside(fd, name, where)
                continue
            os.unlink(name, dir_fd=fd)
            self.log(f"volume-init: removed {where}/{name} (not a socket of uid "
                     f"{sorted(self.current_uids)}; owner {now.st_uid})")

    def _put_aside(self, fd: int, name: str, where: str) -> None:
        """Rename a directory out of the way and shut it: root's, 0700, never entered."""
        # A FIXED-LENGTH NAME: one built from the planted name would overflow NAME_MAX for a long
        # one, the rename would fail, and volume-init would exit non-zero with every service down.
        aside = f"{ASIDE}{secrets.token_hex(8)}"
        os.rename(name, aside, src_dir_fd=fd, dst_dir_fd=fd)
        moved = os.open(aside, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        try:
            os.fchown(moved, 0, self.gid)
            os.fchmod(moved, 0o700)
        finally:
            os.close(moved)
        shown = repr(name) if len(name) <= 64 else repr(name[:64]) + f"... ({len(name)} bytes)"
        self.log(f"volume-init: set aside the directory {where}/{shown} as {aside}")

    def _lock_for_cleanup(self, fd: int) -> None:
        """Root owns the directory, the group may read and search it, and no one but root may
        write: nothing new can be planted while it is cleaned."""
        os.fchown(fd, 0, self.gid)
        os.fchmod(fd, LOCKED_MODE)

    def _leaf(self, dirfd: int, name: str, where: str) -> None:
        try:
            before = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
            if stat.S_ISLNK(before.st_mode):
                os.chown(name, self.uid, self.gid, dir_fd=dirfd, follow_symlinks=False)
                return
            if not stat.S_ISREG(before.st_mode):
                self._skip(where, "not a file or directory")
                return
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirfd)
        except OSError as exc:
            if exc.errno in SKIPPABLE:
                self._skip(where, os.strerror(exc.errno))
                return
            raise
        try:
            now = os.fstat(fd)
            if (now.st_dev, now.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(now.st_mode):
                self._skip(where, "replaced while it was being walked")
                return
            if (self.keep_closed and (now.st_uid, now.st_gid) == (0, self.gid)
                    and stat.S_IMODE(now.st_mode) == CLOSED_MODE):
                self._skip(where, "a closed file (root's, 0600); left closed")
                return
            os.fchown(fd, self.uid, self.gid)
            if self.fmode is not None:
                os.fchmod(fd, self.fmode)
        finally:
            os.close(fd)

    def _open_child(self, dirfd: int, name: str, where: str) -> int | None:
        """A subdirectory, opened by name relative to its parent without following a link;
        None (logged) when it vanished, was swapped for something else, or is not the
        directory it was a moment ago."""
        try:
            before = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
            if not stat.S_ISDIR(before.st_mode):
                self._skip(where, "no longer a directory")
                return None
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dirfd)
        except OSError as exc:
            if exc.errno in SKIPPABLE:
                self._skip(where, os.strerror(exc.errno))
                return None
            raise
        if self._ident(fd) != (before.st_dev, before.st_ino):
            os.close(fd)
            self._skip(where, "replaced while it was being walked")
            return None
        return fd

    def _reopen(self, topfd: int, names: list[str]) -> int | None:
        """Walk `names` down from the mount point, one no-follow open per name."""
        cur = os.dup(topfd)
        for name in names:
            try:
                nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur)
            except OSError as exc:
                os.close(cur)
                if exc.errno in SKIPPABLE:
                    return None
                raise
            os.close(cur)
            cur = nxt
        return cur

    def walk(self, topfd: int, where: str) -> None:
        names: list[str] = []                    # path of `cur` below the mount point
        ident, subdirs = self._enter(topfd, where, top=True)
        stack = [(ident, subdirs)]
        cur = topfd
        while stack:
            ident, subdirs = stack[-1]
            if subdirs:
                name = subdirs.pop()
                child = self._open_child(cur, name, "/".join([where, *names, name]))
                if child is None:
                    continue
                if cur != topfd:
                    os.close(cur)
                cur = child
                names.append(name)
                stack.append(self._enter(cur, "/".join([where, *names])))
                continue
            stack.pop()
            if not stack:
                break
            names.pop()
            parent = topfd
            if len(stack) > 1:
                try:
                    parent = os.open("..", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur)
                except OSError:
                    parent = -1
                if parent < 0 or self._ident(parent) != stack[-1][0]:
                    if parent >= 0:
                        os.close(parent)
                    parent = self._reopen(topfd, names)
                    if parent is None or self._ident(parent) != stack[-1][0]:
                        if parent is not None:
                            os.close(parent)
                        if cur != topfd:
                            os.close(cur)
                        self._skip("/".join([where, *names]),
                                   "the tree moved under the walk; the rest is left for the next run")
                        return
            if cur != topfd:
                os.close(cur)
            cur = parent
        if cur != topfd:
            os.close(cur)


# Volumes that hold sockets and nothing else. `Walker._drop_retired_sockets` removes a socket in
# one whose owner is not a current uid before owner and mode are applied; a socket owned by a
# current uid is skipped (it is a live service's). `hops` is handled by `_hop_dirs`, one
# directory per callee; `runner` is its owner's own directory.
SOCKET_VOLUMES = frozenset({"hops", "runner"})


def _hop_dirs(table: dict, topfd: int, where: str, log) -> None:
    """Give each callee of the `hops` volume a directory of its own, owned by that callee, and
    make the volume's top level the sentinel's and closed to the group.

    The top is made root's (group read and search kept) first, which closes it to the group
    at once and lets this process, which has no DAC_OVERRIDE, create and remove entries in it.
    Anything in it that is not a directory goes (the old flat layout's sockets, or a file the agent
    planted at a callee's name). Each callee directory is then walked as a socket volume of its
    own: whatever in it is not a socket its owner made is taken out (`_drop_retired_sockets`).
    The top is handed to its owner last."""
    owner, dmode, _fmode = table["volume"]["hops"]
    gid = table["group"]
    os.fchown(topfd, 0, gid)
    os.fchmod(topfd, LOCKED_MODE)
    callees = hop_callees(table)
    # The top is a directory of directories. Under the old layout the agent could write it, so
    # whatever it planted at a callee's name is not trusted: anything that is not a directory
    # goes (the old flat sockets among it), and a directory owned by neither root nor the
    # callee is put aside and made again empty. Other directories are left (logged).
    cleaner = Walker(0, gid, LOCKED_MODE, None, log, socket_volume=True, current_uids=frozenset())
    with os.scandir(topfd) as entries:
        found = [(e.name, e.stat(follow_symlinks=False)) for e in entries]
    for name, st in found:
        if not stat.S_ISDIR(st.st_mode):
            os.unlink(name, dir_fd=topfd)
            log(f"volume-init: removed {where}/{name} (a callee's socket lives in "
                f"{where}/<callee>/; nothing else belongs here)")
        elif name in callees:
            if st.st_uid not in (0, os.geteuid(), table["service"][name]):
                cleaner._put_aside(topfd, name, where)
        elif not name.startswith(ASIDE):
            log(f"volume-init: skipped {where}/{name}: not a callee directory")
    for callee in callees:
        uid = table["service"][callee]
        try:
            os.mkdir(callee, 0o700, dir_fd=topfd)
        except FileExistsError:
            pass
        walker = Walker(uid, gid, int(dmode, 8), None, log, socket_volume=True,
                        current_uids=frozenset({uid}))
        try:
            child = os.open(callee, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=topfd)
        except OSError as exc:
            if exc.errno in SKIPPABLE:
                log(f"volume-init: skipped {where}/{callee}: {os.strerror(exc.errno)}")
                continue
            raise
        try:
            walker.walk(child, f"{where}/{callee}")
        finally:
            os.close(child)
        log(f"volume-init: {where}/{callee} -> {uid}:{gid} dirs {dmode}")
    os.fchown(topfd, table["service"][owner], gid)
    os.fchmod(topfd, int(dmode, 8))


def _close(table: dict, row: dict, topfd: int, where: str, log) -> None:
    """Root-own and 0600 each named file at the top of the volume, by descriptor. Never raises."""
    for name in row["files"]:
        try:
            before = os.stat(name, dir_fd=topfd, follow_symlinks=False)
            if not stat.S_ISREG(before.st_mode):
                log(f"volume-init: skipped {where}/{name}: not a regular file")
                continue
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=topfd)
        except FileNotFoundError:
            continue
        except OSError as exc:
            log(f"volume-init: skipped {where}/{name}: {os.strerror(exc.errno)}")
            continue
        try:
            now = os.fstat(fd)
            if (now.st_dev, now.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(now.st_mode):
                log(f"volume-init: skipped {where}/{name}: replaced while it was being looked at")
            elif now.st_nlink > 1:
                # Another name for a file the agent may need (its database): changing the inode
                # would change that file too.
                log(f"volume-init: skipped {where}/{name}: {now.st_nlink} names for one file")
            else:
                os.fchown(fd, 0, table["group"])
                os.fchmod(fd, CLOSED_MODE)
                log(f"volume-init: closed {where}/{name} -> 0:{table['group']} 0600")
        except OSError as exc:
            log(f"volume-init: could not close {where}/{name}: {os.strerror(exc.errno)}")
        finally:
            os.close(fd)


def apply(table: dict, pairs: list[str], log=print) -> None:
    for pair in pairs:
        name, _, directory = pair.partition("=")
        if name not in table["volume"]:
            raise SystemExit(f"volume-init: {name} is not a volume in the table")
        owner, dmode, fmode = table["volume"][name]
        if owner not in table["service"]:
            raise SystemExit(f"volume-init: {name}: owner {owner} is not a service in the table")
        if not os.path.isdir(directory):
            raise SystemExit(f"volume-init: {name}: {directory} is not mounted")
        uid = table["service"][owner]
        if name == "hops":
            topfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                _hop_dirs(table, topfd, directory, log)
            finally:
                os.close(topfd)
        else:
            # A socket volume is its owner's alone: a socket there made by any other uid, the
            # agent included, is not the owner's and goes.
            current = frozenset({uid}) if name in SOCKET_VOLUMES else frozenset(table["service"].values())
            rows = [r for r in table["closed"] if r["volume"] == name]
            if rows:
                topfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    for row in rows:
                        _close(table, row, topfd, directory, log)
                finally:
                    os.close(topfd)
            skip = frozenset(n for r in rows for n in r["files"])
            Walker(uid, table["group"], int(dmode, 8),
                   None if fmode == "-" else int(fmode, 8), log,
                   socket_volume=name in SOCKET_VOLUMES, current_uids=current, skip_top=skip,
                   keep_closed=bool(rows)).top(directory)
        log(f"volume-init: {name} -> {uid}:{table['group']} dirs {dmode} files {fmode}")


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    apply(read_table(argv[1]), argv[2:])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
