"""A docker-py client that runs nothing."""

from __future__ import annotations

import base64
import io
import json
import os
import queue
import socket
import tarfile
import threading
from collections.abc import Callable, Generator
from typing import Any

from docker.errors import APIError, BuildError, ImageNotFound, NotFound
from requests.exceptions import ReadTimeout

from core.rooms.domain.mounts import Grant
from core.rooms.ports import Accepted, BridgeFailed, Checked


SHELL_PATH = "/bin/sh"


def stat(mode: int = 0o755, link: str = "") -> dict[str, Any]:
    """The engine's stat header for a path: `mode` is Go's `os.FileMode` (a link has bit 27, a directory bit 31)."""
    return {"name": "sh", "size": 1075464, "mode": mode | (1 << 27 if link else 0), "mtime": "2026-01-01T00:00:00Z", "linkTarget": link}


#: A typical image's root filesystem as far as the broker looks: an executable /bin/sh.
TYPICAL = {SHELL_PATH: stat()}


def _has(labels: dict[str, str], wanted: list[str]) -> bool:
    """The engine's `label` filter: each entry is `key` or `key=value`, and all must hold."""
    return all((w in labels) if "=" not in w else (labels.get(w.split("=", 1)[0]) == w.split("=", 1)[1])
               for w in wanted)


class FakeContainer:
    def __init__(self, host: FakeDocker, name: str, kwargs: dict[str, Any]) -> None:
        self.host, self.name, self.kwargs = host, name, kwargs
        self.id = name
        self.attrs: dict[str, Any] = {"State": {"Status": "created", "ExitCode": 0}}
        #: The networks it is attached to: the one it was created on, then each `connect`.
        self.networks: list[str] = [kwargs["network"]] if kwargs.get("network") else []
        self.archive: bytes | None = None
        #: Every upload in the order the engine was asked: (path, tar).
        self.uploads: list[tuple[str, bytes]] = []
        #: Anonymous volumes the container's mounts made (a `volume` mount with no source).
        self.volumes = {f"{name}-{n}" for n, mount in enumerate(kwargs.get("mounts", ()))
                        if mount.get("Type") == "volume" and not mount.get("Source")}
        self.archive_path = self.archive_status = ""
        #: What the container wrote to its stderr, and the readers following it (`logs(stream=True, follow=True)`); `None` is the end of a stream.
        self.written = b""
        self.followers: list[queue.Queue[bytes | Exception | None]] = []
        #: A write and a reader's start are one step each, as the engine's are: a reader gets what was written before it began, and then what is written, with none between.
        self._log_lock = threading.Lock()

    def write(self, line: str | bytes) -> None:
        """The container writes a line to its stderr: whoever follows it reads it, and a later read of its log has it."""
        data = line if isinstance(line, bytes) else line.encode() + b"\n"
        with self._log_lock:
            self.written += data
            for follower in self.followers:
                follower.put(data)

    def rotate(self, keep: int = 0) -> None:
        """The engine deletes the oldest part of the container's log: all but its last `keep` lines. What a follower had not read of it is gone."""
        self.written = b"".join(self.written.splitlines(keepends=True)[len(self.written.splitlines()) - keep:]) if keep else b""

    def end_streams(self) -> None:
        """Every follow of the container's log ends, as the engine's does when it stops (or when the connection to it breaks)."""
        with self._log_lock:
            for follower in self.followers:
                follower.put(None)
            self.followers = []

    def break_streams(self) -> None:
        """Every follow of the container's log breaks, as the engine's does when the connection to it is lost."""
        with self._log_lock:
            for follower in self.followers:
                follower.put(ConnectionError("the engine's connection was reset"))
            self.followers = []

    def _stream(self) -> Generator[bytes, None, None]:
        """The engine's follow: what was written, then what is, until it ends. A stopped container's follow ends at once."""
        follow: queue.Queue[bytes | Exception | None] = queue.Queue()
        with self._log_lock:
            if self.written:
                follow.put(self.written)
            if self.status == "running":
                self.followers.append(follow)
            else:
                follow.put(None)
        while (chunk := follow.get()) is not None:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    @property
    def labels(self) -> dict[str, str] | None:
        return self.kwargs.get("labels", {})

    def put_archive(self, path: str, data: bytes) -> bool:
        if self.host.refuse_upload and not self.name.endswith("-proxy"):
            raise APIError(self.host.refuse_upload)
        self.archive, self.archive_path, self.archive_status = data, path, self.status
        self.uploads.append((path, data))
        return True

    @property
    def status(self) -> str:
        return str(self.attrs["State"]["Status"])

    def start(self) -> None:
        self.host.note(f"container.start {self.name}")
        if self.host.refuse_start:
            raise APIError(self.host.start_error)
        self.attrs["State"]["Status"] = "running"
        if self.name.endswith("-proxy"):
            self.write('{"level":"info","msg":"Loading egress ACL from /etc/smokescreen/acl.yaml","time":"2026-01-01T00:00:00.000000000Z"}')     # smokescreen's first line

    def stop(self, timeout: int | None = None) -> None:
        self.host.note(f"container.stop {self.name}")
        if (then := self.host.when_stopped.get(self.name)) is not None:
            then()
        self.host.stopped.append(self.name)
        self.attrs["State"].update(Status="exited", ExitCode=143)
        self.end_streams()

    def reload(self) -> None:
        pass

    def stats(self, stream: bool = True, one_shot: bool = False, **kwargs: Any) -> dict[str, Any]:
        """One sample, as docker-py's `Container.stats(stream=False, one_shot=True)` answers; what it says is `host.memory_stats`, and `host.stats_down` is an engine that will not."""
        assert stream is False and one_shot is True, "a room's memory is one sample, not a stream"
        if self.host.stats_down:
            raise APIError("stats are not available")
        return {"memory_stats": self.host.memory_stats}

    def wait(self, timeout: int | None = None) -> dict[str, int]:
        """A container with a `host.run` finishes with what it says; one without hangs past any timeout."""
        self.host.note(f"container.wait {self.name}")
        run = self.host.probe if self.kwargs["command"][3:4] == ["probe"] else self.host.run      # `sh -c <script> probe <paths>`
        if run is None:
            raise ReadTimeout("read timed out")
        code, self.out, self.err = run(self)
        self.attrs["State"].update(Status="exited", ExitCode=code)
        return {"StatusCode": code}

    def attach_socket(self, params: dict[str, int] | None = None) -> socket.socket:
        """The stream of a container started with its stdin open, as the engine hands it over: a socket the caller may keep."""
        self.host.note(f"container.attach {self.name}")
        if not self.kwargs.get("stdin_open"):
            raise APIError("the container's stdin is not open")
        return self.host.attach(self)

    def stat(self, path: str) -> dict[str, Any] | None:
        """The engine's stat header of a path of the image, or None where it has no such path."""
        files = self.host.files_of(self.kwargs["image"])
        if files is not None or path == SHELL_PATH:
            return (TYPICAL if files is None else files).get(path)
        return {}

    def get_archive(self, path: str) -> tuple[Any, dict[str, Any]]:
        """A path of the image as the engine streams it, with the stat header it sends."""
        self.host.note(f"container.get_archive {self.name} {path}")
        found = self.stat(path)
        if found is None:
            raise NotFound(f"no such path {path}")
        if found:
            return self.host.streaming([b"\0" * 512]), found
        data = self.host.closure
        return self.host.streaming([data[:100], data[100:]]), {}

    def logs(self, stdout: bool = True, stderr: bool = True, tail: int | str = "all", stream: bool = False, follow: bool | None = None) -> Any:
        self.host.note(f"container.logs {self.name}")
        if self.host.logs_error:
            raise APIError(self.host.logs_error)
        if follow is None:
            follow = stream                                     # docker-py's own default: a stream follows unless it is told not to
        if stream:
            assert not stdout, "a room's egress is read on the proxy's stderr alone"
            if not follow:
                return iter([self.written] if self.written else [])      # the log as the engine holds it, from its start
            if self.host.refuse_follow:
                raise APIError(self.host.refuse_follow)
            return self._stream()
        return (getattr(self, "out", b"") if stdout else b"") + (getattr(self, "err", b"") + self.written if stderr else b"")

    def remove(self, force: bool = False, v: bool = False) -> None:
        self.host.note(f"container.remove {self.name}")
        if (refused := self.host.refuse_remove.pop(self.name, None)) is not None:
            raise refused
        self.host.live.pop(self.name, None)
        self.host.removed.append(self.name)
        if (then := self.host.when_removed.get(self.name)) is not None:
            then()                                              # what the container's end sets going elsewhere: a proxy's tunnels closing
        self.end_streams()
        #: The engine removes a container's anonymous volumes only when asked to (an image's own VOLUME makes one at create).
        if v:
            self.host.volumes -= self.volumes
            self.host.removed_with_volumes.append(self.name)


class FakeNetwork:
    def __init__(self, host: FakeDocker, name: str, kwargs: dict[str, Any]) -> None:
        self.host, self.name, self.kwargs = host, name, kwargs
        self.attrs: dict[str, Any] = {"Labels": kwargs.get("labels", {})}
        if kwargs.get("ipam"):          # a network the caller addressed (`docker.types.IPAMConfig`): its config is what it was given
            self.attrs["IPAM"] = {"Config": [dict(pool) for pool in kwargs["ipam"]["Config"]]}
        if kwargs.get("subnet"):        # a network the engine addressed: its IPAM config says where, as `docker network ls` does
            self.attrs["IPAM"] = {"Config": [{"Subnet": kwargs["subnet"], "Gateway": kwargs["subnet"].split("/")[0].rsplit(".", 1)[0] + ".1"}]}

    def connect(self, container: FakeContainer) -> None:
        self.host.note(f"network.connect {self.name} {container.name}")
        container.networks.append(self.name)

    def remove(self) -> None:
        self.host.note(f"network.remove {self.name}")
        if (refused := self.host.refuse_remove.pop(f"network:{self.name}", None)) is not None:
            raise refused
        self.host.nets.pop(self.name, None)


class FakeNetworks:
    def __init__(self, host: FakeDocker) -> None:
        self.host = host

    def create(self, name: str, **kwargs: Any) -> FakeNetwork:
        self.host.note(f"network.create {name}")
        net = FakeNetwork(self.host, name, kwargs)
        self.host.nets[name] = net
        return net

    def get(self, name: str) -> FakeNetwork:
        if name not in self.host.nets:
            raise NotFound(f"no network {name}")
        return self.host.nets[name]

    def list(self, filters: dict[str, list[str]] | None = None) -> list[FakeNetwork]:
        return [n for n in self.host.nets.values() if filters is None or _has(n.attrs["Labels"], filters["label"])]


class FakeContainers:
    def __init__(self, host: FakeDocker) -> None:
        self.host = host

    def create(self, image: str, command: list[str] | None = None, **kwargs: Any) -> FakeContainer:
        if self.host.while_creating is not None:
            self.host.while_creating()
        kwargs.setdefault("name", f"anonymous-{len(self.host.created)}")
        self.host.note(f"container.create {kwargs['name']}")
        box = FakeContainer(self.host, kwargs["name"], {"image": image, "command": command, **kwargs})
        self.host.created.append(box)
        self.host.live[box.name] = box
        self.host.volumes |= box.volumes
        for m in kwargs.get("mounts", ()):
            if m.get("Type") == "volume" and m.get("Source"):
                self.host.volumes.named.setdefault(m["Source"], f"/var/lib/docker/volumes/{m['Source']}/_data")
                self.host.volumes.labels.setdefault(m["Source"], {})      # a volume a mount makes has no label
        return box

    def get(self, name: str) -> FakeContainer:
        if name not in self.host.live:
            raise NotFound(f"no container {name}")
        return self.host.live[name]

    def list(self, all: bool = False, filters: dict[str, list[str]] | None = None) -> list[FakeContainer]:  # noqa: A002
        wanted = (filters or {})["label"]
        return [b for b in self.host.live.values() if _has(b.labels, wanted)]


class FakeImage:
    """An image as the engine's containerd store holds it."""

    def __init__(self, store: FakeImages, image_id: str, names: list[str] | None = None,
                 labels: dict[str, str] | None = None) -> None:
        self.store, self.id = store, image_id
        self.attrs: dict[str, Any] = {"Architecture": "arm64", "Config": {}}
        self.tags: list[str] = list(names or [])
        self.labels: dict[str, str] = dict(labels or {})
        #: The paths `get_archive` can stat in this image, each as the engine's stat header says it. None is a typical image: it
        #: has an executable /bin/sh and, for the closure's path, the closure.
        self.files: dict[str, dict[str, Any]] | None = None

    def tag(self, repository: str, tag: str | None = None) -> bool:
        """A tag names one image: tagging another with it takes the name off the first."""
        name = f"{repository}:{tag}"
        self.store.host.note(f"image.tag {self.id} {name}")
        for other in self.store.held:
            if name in other.tags:
                other.tags.remove(name)
        self.tags.append(name)
        return True


class FakeImages:
    def __init__(self, host: FakeDocker) -> None:
        self.host = host
        self.held: list[FakeImage] = []
        self.serial = 0

    def _new(self, names: list[str] | None = None, labels: dict[str, str] | None = None) -> FakeImage:
        self.serial += 1
        image = self._modelled(FakeImage(self, f"sha256:{self.serial:064x}", names, labels))
        self.held.append(image)
        return image

    def _modelled(self, image: FakeImage) -> FakeImage:
        """The image with the file model and Config the test gave its name (`FakeDocker.files`, `configs`)."""
        name = next(iter(image.tags), "")
        image.attrs["Config"], image.files = self.host.configs.get(name, {}), self.host.files.get(name)
        return image

    def pull(self, reference: str) -> FakeImage:
        self.host.note(f"image.pull {reference}")
        if self.host.pull_error:
            raise APIError(self.host.pull_error)
        self.host.pulled.append(reference)
        found = next((i for i in self.held if reference in i.tags), None)
        if found is None:
            found = self._new([reference])
        return found

    def build(self, **kwargs: Any) -> tuple[FakeImage, list[Any]]:
        self.host.note("image.build")
        with tarfile.open(fileobj=kwargs["fileobj"], mode="r") as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}  # type: ignore[union-attr]
        self.host.builds.append({**kwargs, "files": files})
        if self.host.build_error:
            raise BuildError(self.host.build_error, iter(()))
        return self._new(labels=kwargs.get("labels")), []

    def get(self, name: str) -> FakeImage:
        for image in self.held:
            if name == image.id or name in image.tags:
                return image
        if name in self.host.holding:
            return self._modelled(FakeImage(self, "sha256:" + "9" * 64, [name]))
        raise ImageNotFound(f"no image {name}")

    def list(self, name: str | None = None) -> list[FakeImage]:
        """The engine's `reference` filter: a repository (every tag under it) or one `repository:tag`."""
        found = [i for i in self.held if any(t == name or t.startswith(f"{name}:") for t in i.tags)]
        return found or ([self._modelled(FakeImage(self, "sha256:" + "9" * 64, [name]))] if name in self.host.holding else [])

    def remove(self, image: str, force: bool = False) -> None:
        """By tag: that name goes, and the image with its last name. By id: the image, if no tag names it or `force`."""
        self.host.note(f"image.remove {image}")
        found = self.get(image)
        if image != found.id:
            found.tags.remove(image)
        elif not force and any("@" not in t for t in found.tags):
            raise APIError("image is referenced in multiple repositories")
        else:
            found.tags.clear()
        if not found.tags:
            self.held.remove(found)
            self.host.image_removals.append(found.id)


def closure_tar(files: dict[str, bytes], root: str = "mcp") -> bytes:
    """What `get_archive` streams for a directory: its own entry, then each file below it."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        top = tarfile.TarInfo(root)
        top.type, top.mode = tarfile.DIRTYPE, 0o755
        tar.addfile(top)
        for name, data in files.items():
            member = tarfile.TarInfo(f"{root}/{name}")
            member.size, member.mode = len(data), 0o644
            tar.addfile(member, io.BytesIO(data))
    return out.getvalue()


class FakeVolumes(set[str]):
    """The anonymous volumes a container's mounts made (a set, as the tests count them) and the named ones an engine lists."""

    def __init__(self, host: FakeDocker) -> None:
        super().__init__()
        self.host = host
        self.named: dict[str, str] = {}
        self.labels: dict[str, dict[str, str]] = {}

    def list(self) -> list[Any]:
        return [type("Volume", (), {"attrs": {"Name": name, "Mountpoint": path}})() for name, path in self.named.items()]

    def create(self, name: str, labels: dict[str, str] | None = None) -> Any:
        """The engine's: a name that is there is returned as it is, with the labels it has; a new one takes these."""
        self.host.note(f"volume.create {name}")
        self.named.setdefault(name, f"/var/lib/docker/volumes/{name}/_data")
        self.labels.setdefault(name, dict(labels or {}))
        return self.get(name)

    def get(self, name: str) -> Any:
        """The volume manager's: a named volume exists once a container is made with it, as on the engine."""
        if name not in self.named:
            raise NotFound(f"no volume {name}")
        return type("Volume", (), {"attrs": {"Name": name, "Mountpoint": self.named[name], "Labels": self.labels.get(name) or None}})()


class FakeReply:
    """A response of the engine's HTTP API: a status, and the stat header a HEAD of an archive carries."""

    def __init__(self, status_code: int, headers: dict[str, str]) -> None:
        self.status_code, self.headers = status_code, headers


class FakeApi:
    """The low-level client's `head`, with the URL it is given: a HEAD answers with the stat header and sends no body."""

    def __init__(self, host: FakeDocker) -> None:
        self.host = host

    def _url(self, pathfmt: str, *args: str) -> str:
        return pathfmt.format(*args)

    def head(self, url: str, params: dict[str, str], timeout: float | None = None) -> FakeReply:
        name = url.split("/")[2]
        self.host.note(f"container.stat {name} {params['path']}")
        found = self.host.live[name].stat(params["path"])
        if found is None:
            return FakeReply(404, {})
        return FakeReply(200, {"x-docker-container-path-stat": base64.b64encode(json.dumps(found).encode()).decode()})

    def _raise_for_status(self, reply: FakeReply) -> None:
        if reply.status_code >= 400:
            raise APIError(f"status {reply.status_code}")

    def pull(self, reference: str, stream: bool = False, decode: bool = False):
        """The streaming pull (`engine.pull`): the high-level fake's pull, as the events a real engine streams (`progress_events`)."""
        self.host.images.pull(reference)
        yield from self.host.pull_events

    def build(self, **kwargs: Any):
        """The streaming build (`engine.build`): the high-level fake's build, its output lines first, an engine-streamed error as the last event."""
        yield from self.host.build_events
        if self.host.build_error:
            self.host.note("image.build")
            self.host.builds.append({**kwargs, "files": {}})
            yield {"error": self.host.build_error}
            return
        image, _ = self.host.images.build(**kwargs)
        yield {"aux": {"ID": image.id}}
        yield {"stream": f"Successfully built {image.id[7:19]}\n"}


class FakeDocker:
    def __init__(self) -> None:
        self.created: list[FakeContainer] = []
        self.live: dict[str, FakeContainer] = {}
        self.removed: list[str] = []
        self.removed_with_volumes: list[str] = []
        self.stopped: list[str] = []
        self.refuse_start = False
        #: The engine's words when it will not follow a container's log; empty follows.
        self.refuse_follow = ""
        #: By container name: what happens when the engine removes it, and when it stops it (before it has).
        self.when_removed: dict[str, Callable[[], None]] = {}
        self.when_stopped: dict[str, Callable[[], None]] = {}
        #: By container name: what the engine answers, once, to a removal of it (`APIError` 409: it is already being removed).
        self.refuse_remove: dict[str, Exception] = {}
        #: The engine's words when it refuses an upload into a running room's volume; empty accepts it.
        self.refuse_upload = ""
        #: The volumes the engine holds: anonymous ones by name, and `named` ones by name with their mountpoint on the host.
        self.volumes = FakeVolumes(self)
        #: Where the engine keeps its own state, as `docker info` says, and what else it says of itself: its system and its labels
        #: (Docker Desktop's include `com.docker.desktop.address=unix://<socket on the host>`).
        self.root = "/var/lib/docker"
        self.system = "Ubuntu 24.04.1 LTS"
        self.labels: list[str] = []
        #: What the engine says when it refuses a start: its own words, which may quote what it was sent.
        self.start_error = "cannot start"
        #: Events (as written in `events`) that fail when asked for, after they are recorded.
        self.failing: set[str] = set()
        self.events: list[str] = []
        #: The engine's own default bridge is always there: it is where the proxies' route out is.
        self.nets: dict[str, FakeNetwork] = {"bridge": FakeNetwork(self, "bridge", {"subnet": "172.17.0.0/16"})}
        self.up = True
        #: What a sample of a container's memory says, in the engine's own shape (cgroup v2 names the cache `inactive_file`), and whether the engine will give one.
        self.memory_stats: dict[str, Any] = {"usage": 45_000_000, "stats": {"inactive_file": 4_000_000}}
        self.stats_down = False
        #: Runs inside `containers.create`, before the container exists: what else the broker does meanwhile.
        self.while_creating: Callable[[], None] | None = None
        #: What the engine hands a caller that attaches: by default one end of a socket pair, and the other end is kept in `ends`.
        self.attach: Callable[[FakeContainer], socket.socket] = self._pair
        self.ends: dict[str, socket.socket] = {}
        #: Image references (`openassist-image:<key>`) the engine holds although nothing pulled them.
        self.holding: set[str] = set()
        self.containers = FakeContainers(self)
        self.api = FakeApi(self)
        self.networks = FakeNetworks(self)
        self.images = FakeImages(self)
        #: The references the engine was asked to pull and the ids of the images it deleted.
        self.pulled: list[str] = []
        self.image_removals: list[str] = []
        self.pull_error = self.build_error = ""
        #: What the streaming pull and build yield before they end (`FakeApi.pull`, `FakeApi.build`): the engine's own events.
        self.pull_events: list[dict[str, Any]] = []
        self.build_events: list[dict[str, Any]] = []
        #: The bytes of archive the engine was asked to send and the caller read: a stat that needs a body is a read of the image.
        self.streamed = 0
        #: By the reference an image is pulled by (or held under): the paths `get_archive` finds in it (`{}`: shell-less, nothing to
        #: stat), and the Config (Entrypoint, Cmd) its inspect says.
        self.files: dict[str, dict[str, dict[str, Any]]] = {}
        self.configs: dict[str, dict[str, Any]] = {}
        #: What `docker info` lists under Runtimes: the engine's own default is runc alone, as a stock daemon's.
        self.runtimes: dict[str, dict[str, str]] = {"runc": {"path": "runc"}}
        #: Each build the engine was asked for, with the context's files read out, and what a closure export streams.
        self.builds: list[dict[str, Any]] = []
        self.closure = closure_tar({"pkg/__init__.py": b"x = 1\n"})
        #: What a finished container says: `(exit code, stdout, stderr)`. None hangs past any wait.
        self.run: Callable[[FakeContainer], tuple[int, bytes, bytes]] | None = None
        #: The host's own folders as the probe room (the broker's one-shot that looks at a folder's way) finds them: the paths that are
        #: links, those that are not there, and the directories uid 65520 cannot search, those another uid owns (`unsearchable`: an owner's
        #: 0700 home) and those it owns itself (`room_closed`: a room made one and ran `chmod 0`). `probe` is what that room says, which by default
        #: reads its mounts and its paths as the real one does; None hangs it, and a test may put its own.
        self.links: set[str] = set()
        self.missing: set[str] = set()
        self.unsearchable: set[str] = set()
        self.room_closed: set[str] = set()
        self.probe: Callable[[FakeContainer], tuple[int, bytes, bytes]] | None = self._look
        self.logs_error = ""

    def streaming(self, chunks: list[bytes]) -> Any:
        """An archive stream that counts what is read of it."""
        for chunk in chunks:
            self.streamed += len(chunk)
            yield chunk

    def files_of(self, image: str) -> dict[str, dict[str, Any]] | None:
        """The file model of an image the engine holds, by id or name; None for a typical one."""
        try:
            return self.images.get(image).files
        except ImageNotFound:
            return None

    def _look(self, box: FakeContainer) -> tuple[int, bytes, bytes]:
        """One word per path the probe room was asked about: `/probe/<i>/<name>` is `name` in the directory bound at `/probe/<i>`."""
        bound = {m["Target"]: m["Source"] for m in box.kwargs["mounts"] if m.get("Type") == "bind" and m.get("ReadOnly")}
        said = []
        for path in box.kwargs["command"][4:]:
            where, _, name = path.rpartition("/")
            home = bound[where]
            full = home.rstrip("/") + "/" + name
            said.append("own" if home in self.room_closed else "blind" if home in self.unsearchable else "link" if full in self.links
                        else "none" if full in self.missing else "ok")
        return 0, ("\n".join(said) + "\n").encode(), b""

    def _pair(self, box: FakeContainer) -> socket.socket:
        ours, theirs = socket.socketpair()
        self.ends[box.name] = theirs
        return ours

    def note(self, event: str) -> None:
        self.events.append(event)
        if event in self.failing:
            raise APIError(f"cannot {event}")

    def ping(self) -> bool:
        if not self.up:
            raise OSError("the socket does not answer")
        return True

    def info(self) -> dict[str, Any]:
        if not self.up:
            raise OSError("the socket does not answer")
        return {"Runtimes": self.runtimes, "DockerRootDir": self.root, "OperatingSystem": self.system, "Labels": self.labels}


PIN = "cd" * 32
KEY = "ab" * 32


class FakeBridgeRoom:
    """One room's session on a bridge that runs no server: its answers are the test's."""

    def __init__(self, bridge: FakeBridge, room: str) -> None:
        self.bridge, self.room, self.pin, self.tools, self.instructions = bridge, room, bridge.pin, bridge.tools, bridge.instructions

    def call(self, tool: str, arguments: dict[str, Any], *, deadline_s: float, max_bytes: int | None = None) -> dict[str, Any]:
        self.bridge.calls.append((self.room, tool, arguments, deadline_s, max_bytes))
        if self.bridge.fail:
            raise BridgeFailed(self.bridge.fail, self.bridge.fail_detail)
        return self.bridge.answer(tool, arguments)

    def close(self) -> None:
        self.bridge.open_rooms.discard(self.room)


class FakeBridge:
    """The bridge as the broker sees it: `capacity` rooms at a time, a `busy` past that, and `pin` the pin of the list its servers send."""

    def __init__(self, pin: str = PIN, capacity: int = 4) -> None:
        self.pin, self.capacity = pin, capacity
        #: What the room's server listed when the session opened, as it sent it.
        self.tools: list[dict[str, Any]] = [{"name": "get_current_time", "description": "Now", "inputSchema": {"type": "object"}}]
        #: What the server said it is for when it initialised (the bridge's cut of it), empty for a server that says nothing.
        self.instructions = ""
        self.open_rooms: set[str] = set()
        self.calls: list[tuple[str, str, dict[str, Any], float, int | None]] = []
        #: The code a call fails with (and what the server said), empty for none; and `refuse` for an open.
        self.fail = self.fail_detail = self.refuse = self.refuse_detail = ""
        self.answer: Callable[[str, dict[str, Any]], dict[str, Any]] = lambda tool, arguments: {
            "content": [{"type": "text", "text": f"{tool} ran"}]}

    def open(self, room: str, stream_fd: int, *, deadline_s: float, max_bytes: int | None = None) -> FakeBridgeRoom:
        os.fstat(stream_fd)                                      # the descriptor is a live one while the bridge has it
        if self.refuse:
            raise BridgeFailed(self.refuse, self.refuse_detail)
        if len(self.open_rooms) >= self.capacity:
            raise BridgeFailed("busy", f"{self.capacity} rooms are open")
        self.open_rooms.add(room)
        return FakeBridgeRoom(self, room)


class FakePlugins:
    """The plugin store and the checked list as the broker reads them."""

    def __init__(self, workload: str, pin: str = PIN, *, keys: dict[str, str] | None = None) -> None:
        self.workload, self.pin, self.keys = workload, pin, keys or {}
        self.absent: set[str] = set()
        self.listing: dict[str, Checked] = {}
        #: The files each plugin declares, beside the owner's setting for each path, and the folders the other plugins have.
        self.grants: dict[str, tuple[Grant, ...]] = {}
        self.others: dict[str, tuple[str, ...]] = {}

    def accepted(self, plugin: str) -> Accepted | None:
        if plugin in self.absent:
            return None
        return Accepted(self.workload, self.pin, self.keys.get(plugin, KEY), self.grants.get(plugin, ()))

    def folders(self) -> dict[str, tuple[str, ...]]:
        return {**{plugin: tuple(g.host_dir for g in grants) for plugin, grants in self.grants.items()}, **self.others}

    def checked(self, plugin: str) -> Checked | None:
        return self.listing.get(plugin)
