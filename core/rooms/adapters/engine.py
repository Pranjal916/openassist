"""docker-py behind the `Engine` port: the one module that calls the engine (`test_docker_only_in_the_broker.py`).

Containers are made as `recipe.py` says. A room with no hosts has no network; one with hosts stands on its own
`internal` network with one peer, a pinned smokescreen whose ACL is the spec's hosts and which alone routes out.
Labels carry room and broker ids, so the sweep finds leftovers. With `SqliteEgress` the proxy log is followed
before the room exists (or the start refuses), and a stop drains it (`Followers.drain`).

Secret files are uploaded to the running container, whose command waits behind the gate and exports each from
its file just before exec, so no `docker inspect` shows them; while a room has secrets, no engine error text
leaves this module, as it may quote them. Images are pulled by digest or built from the template and tagged
`openassist-image:<key>`.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Callable, Generator, Iterator, Mapping
from typing import Any, TYPE_CHECKING

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.models.containers import Container
from docker.utils import decode_json_header

from core.rooms.adapters import desktop, imagestream, proxyfiles
from core.rooms.adapters.follower import Followers, halt
from core.rooms.adapters.recipe import ROOM_GID, ROOM_UID, proxy_arguments, proxy_name, room_arguments, room_name, start_failure
from core.rooms.adapters.secretfiles import uploads
from core.rooms.domain import gate
from core.workload import egress, lan
from core.rooms.domain.image import BASE_LABEL, IMAGE_REPO, KEY, LOCK_LABEL
from core.workload.layout import EXPORTS, NOTHING, READY, Delivery
from core.rooms.domain.mounts import Places
from core.rooms.domain.policy import ENGINE_SOCKET
from core.workload.spec import Refused, RoomSpec
from core.rooms.domain.record import EngineState
from core.rooms.domain.roomgate import GATE_LABEL, volume
from core.rooms.ports import Built, EngineError

if TYPE_CHECKING:
    from core.rooms.adapters.egressdb import SqliteEgress

__all__ = ["DEFAULT_SOCKET", "DockerEngine", "EXPORTS", "LABEL", "OWNER_LABEL", "READY", "SMOKESCREEN_IMAGE"]

DEFAULT_SOCKET = ENGINE_SOCKET
#: What the engine's client raises that is not a `DockerException`: requests' errors are `OSError`s.
ENGINE_FAILURES = (DockerException, OSError)
LABEL = "openassist.room"
#: Which broker made it. `held()` lists only its own: another broker on the same engine has rooms this one has no row for.
OWNER_LABEL = "openassist.room.owner"
#: The image `docker-compose.yml` builds from `deploy/smokescreen.Dockerfile`, whose tagged module is the pin (`config/vendors.json`).
SMOKESCREEN_IMAGE = "openassist-smokescreen:local"
#: A network with a route out, for the proxies alone. Docker's default bridge exists on every engine.
DEFAULT_EXIT_NETWORK = "bridge"
#: `internal` removes the route out, not the bridge's address: with no address there, the room cannot dial the host.
NO_HOST_ADDRESS = "com.docker.network.bridge.inhibit_ipv4"
ENGINE_TIMEOUT_S = 30
#: A build's pip step prints nothing for longer than the client's own timeout.
BUILD_TIMEOUT_S = 900
#: SIGTERM first; the engine kills what is still running after this long.
STOP_GRACE_S = 5


@contextlib.contextmanager
def _removing(*, network: str = "") -> Iterator[None]:
    """A 404, or a 409 on a container (already being removed), is wanted; a 409 on a network means endpoints remain, said
    and swept later."""
    try:
        yield
    except NotFound:
        pass
    except APIError as exc:
        if exc.status_code != 409:
            raise
        if network:
            print(f"  rooms  network {network} still has endpoints and was left for the sweep", file=sys.stderr, flush=True)


def _stat(api: Any, box: Container, path: str) -> dict[str, Any] | None:
    """The stat header of `path` in a never-started container, or None; a HEAD, so no archive is streamed."""
    reply = api.head(api._url("/containers/{0}/archive", box.id), params={"path": path}, timeout=ENGINE_TIMEOUT_S)
    if reply.status_code == 404:
        return None
    api._raise_for_status(reply)
    if not (encoded := reply.headers.get("x-docker-container-path-stat")):
        raise DockerException("the engine sent no stat for the path")
    return decode_json_header(encoded)


class DockerEngine:
    """The one client, built on first use from the socket path alone, so a broker up before the engine reports rather than crashes."""

    def __init__(self, socket_path: str = DEFAULT_SOCKET, *, owner: str, client: docker.DockerClient | None = None,
                 proxy_image: str = SMOKESCREEN_IMAGE, exit_network: str = DEFAULT_EXIT_NETWORK, gate_image: str = "",
                 egress: SqliteEgress | None = None, clock: Callable[[], float] = time.time) -> None:
        self._socket, self._built, self._lock = socket_path, client, threading.Lock()
        self._proxy_image, self._exit, self._owner, self._gate_image = proxy_image, exit_network, owner, gate_image
        self._followers = Followers(egress, clock, self.remove, ENGINE_FAILURES, NotFound)

    def on_unwitnessed(self, handler: Callable[[str], None]) -> None:
        self._followers.lost_to(handler)

    def log_begins(self, room: str) -> bool:
        return self._followers.begins(lambda: self._find(proxy_name(room)))

    def _labels(self, room: str) -> dict[str, str]:
        return {LABEL: room, OWNER_LABEL: self._owner}

    def start(self, room: str, spec: RoomSpec, delivery: Delivery = NOTHING) -> None:
        """Arguments are built first, so bad input creates nothing; whatever stops a start half way, what it made is
        taken back (engine errors become value-free `EngineError`, others re-raise after cleanup)."""
        arguments = room_arguments(room, spec, self._labels(room), delivery, self._gate_image)
        try:
            client = self._client()
            if delivery.busybox:
                self._gate_filled(client)
            if self._gate_image and any(m.src == volume(self._gate_image) for m in spec.mounts):     # the fill: the volume is made, labelled
                client.volumes.create(volume(self._gate_image), labels={GATE_LABEL: self._gate_image})
            networks = self._networks(client) if spec.lan else ()
            if spec.lan:
                self._lan_is_not_the_engines(spec, networks)
            if spec.hosts or spec.lan:
                self._start_proxy(client, room, spec.hosts, spec.lan, networks)
            command = list(spec.command) or None
            if delivery.files:             # the gate replaces the image's Entrypoint, so the server's whole argv follows it
                command = gate.command(client.images.get(spec.image).attrs.get("Config") or {}, spec.command)
            box = client.containers.create(spec.image, command, **arguments)
            box.start()
            for path, data in uploads(delivery, ROOM_UID, ROOM_GID) if delivery.files else ():
                box.put_archive(path, data)
            self._followers.arm(room)
        except ENGINE_FAILURES as exc:
            self._discard(room)
            raise EngineError(start_failure(exc, delivery, self._gate_image)) from None
        except BaseException:
            self._discard(room)
            raise

    def _gate_filled(self, client: docker.DockerClient) -> None:
        """The gate volume exists and carries this pin's label; otherwise no room starts on it."""
        found = client.volumes.get(volume(self._gate_image))
        if (found.attrs.get("Labels") or {}).get(GATE_LABEL) != self._gate_image:
            raise NotFound(f"{found.attrs.get('Name')} was not filled from {self._gate_image}")

    def attach(self, room: str) -> int:
        """The room's stdin and framed output as our own descriptor; engine words never leave (they may quote secrets).

        The HTTP response is closed with it (`tests/rooms/test_engine_cleanup.py`)."""
        try:
            sock = self._client().containers.get(room_name(room)).attach_socket(params={"stdin": 1, "stdout": 1, "stderr": 1, "stream": 1})
            with contextlib.closing(sock), contextlib.closing(getattr(sock, "_response", None) or sock):
                return os.dup(sock.fileno())
        except ENGINE_FAILURES:
            raise EngineError("the engine would not attach to the room") from None

    @staticmethod
    def _networks(client: docker.DockerClient) -> tuple[tuple[str, str], ...]:
        """The engine's networks as `(name, subnet)`, one per address pool."""
        return tuple((str(net.name), str(found["Subnet"])) for net in client.networks.list() for found in (net.attrs.get("IPAM") or {}).get("Config") or []
                     if found.get("Subnet"))

    @staticmethod
    def _lan_is_not_the_engines(spec: RoomSpec, networks: tuple[tuple[str, str], ...]) -> None:
        """No `lan` address may be inside a network this engine manages; asked before anything is made."""
        for entry in spec.lan:
            if (why := lan.docker_problem(entry, networks)) is not None:
                raise Refused("lan_docker_address", f"{entry.host}: {why}")

    def _start_proxy(self, client: docker.DockerClient, room: str, hosts: tuple[str, ...], pinned: tuple[lan.Lan, ...] = (),
                     networks: tuple[tuple[str, str], ...] = ()) -> None:
        """The network, then the proxy, running before the room is created; an owner-network room gets `lan.room_subnet`,
        not the engine's next one."""
        addressed: dict[str, Any] = {}
        if pinned:
            if (subnet := lan.room_subnet(room, [found for _, found in networks], pinned)) is None:
                raise Refused("lan_docker_address", "the engine has no free address block left for this room's network")
            addressed["ipam"] = docker.types.IPAMConfig(pool_configs=[docker.types.IPAMPool(subnet=subnet)])
        client.networks.create(room_name(room), driver="bridge", internal=True, options={NO_HOST_ADDRESS: "true"}, labels=self._labels(room), **addressed)
        proxy = client.containers.create(self._proxy_image, ["--config-file", egress.CONFIG_PATH,
                                                             "--egress-acl-file", egress.ACL_PATH],
                                         **proxy_arguments(room, self._labels(room), pinned))
        client.networks.get(self._exit).connect(proxy)
        proxy.put_archive("/", proxyfiles.files(hosts, pinned))
        proxy.start()
        self._followers.follow(room, lambda: proxy.logs(stream=True, follow=True, stdout=False, stderr=True))     # docker-py waits on the socket with no timeout

    def state(self, room: str) -> EngineState | None:
        box = self._find(room_name(room))
        if box is None:
            return None
        state = box.attrs["State"]
        return EngineState(str(state["Status"]), state.get("ExitCode"))

    def memory(self, room: str) -> int | None:
        """Usage less page cache (`docker stats`' MEM USAGE), one sample; None when not running or unknown."""
        try:
            box = self._find(room_name(room))
            if box is None or box.status != "running":
                return None
            held = box.stats(stream=False, one_shot=True).get("memory_stats") or {}
        except ENGINE_FAILURES:
            return None
        usage, cache = held.get("usage"), held.get("stats") or {}
        if isinstance(usage, bool) or not isinstance(usage, int) or usage < 0:
            return None
        spare = cache.get("inactive_file", cache.get("total_inactive_file", 0))
        return max(0, usage - spare) if isinstance(spare, int) and not isinstance(spare, bool) else usage

    def remove(self, room: str) -> int | None:
        """The room, then its proxy, then its network, each skipped when it is not there. One removal of a room at a time."""
        code = None
        try:
            with self._followers.exclusive(room):
                box = self._find(room_name(room))
                if box is not None:
                    with _removing():
                        if box.status == "running":
                            box.stop(timeout=STOP_GRACE_S)
                        box.reload()
                        code = box.attrs["State"].get("ExitCode")
                        box.remove(force=True, v=True)
                proxy = self._find(proxy_name(room))
                if proxy is not None:
                    with _removing():
                        self._followers.drain(room, lambda: halt(proxy, STOP_GRACE_S), lambda: proxy.logs(stdout=False, stderr=True, stream=True, follow=False))
                        proxy.remove(force=True, v=True)
                network = self._find(room_name(room), network=True)
                if network is not None:
                    with _removing(network=room_name(room)):
                        network.remove()
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not remove the room: {exc}") from exc
        return code

    def held(self) -> set[str]:
        try:
            client = self._client()
            mine = {"label": [LABEL, f"{OWNER_LABEL}={self._owner}"]}
            labels = [box.labels or {} for box in client.containers.list(all=True, filters=mine)]
            labels += [net.attrs.get("Labels") or {} for net in client.networks.list(filters=mine)]
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc
        return {found[LABEL] for found in labels if LABEL in found}

    def pull(self, reference: str, progress: Callable[[Mapping[str, Any]], None] | None = None) -> Built:
        return imagestream.pull(self._client(), reference, progress, failures=ENGINE_FAILURES)

    def build(self, context: bytes, args: Mapping[str, str], labels: Mapping[str, str],
              progress: Callable[[Mapping[str, Any]], None] | None = None) -> Built:
        return imagestream.build(self._client(), context, args, labels, progress, timeout=BUILD_TIMEOUT_S, failures=ENGINE_FAILURES)

    def closure(self, image: str, path: str) -> Generator[bytes, None, None]:
        """The tar of `path` from a container that is created and never started, so no code of the image runs."""
        try:
            box = self._client().containers.create(image, ["/never-started"], network_mode="none")
            try:
                yield from box.get_archive(path)[0]
            finally:
                box.remove(force=True)
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not export the image: {exc}") from exc

    def tag(self, image: str, key: str) -> None:
        try:
            self._client().images.get(image).tag(IMAGE_REPO, key)
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not tag the image: {exc}") from exc

    def has_shell(self, image: str) -> bool:
        try:
            client = self._client()
            box = client.containers.create(image, ["/never-started"], network_mode="none")
            with contextlib.ExitStack() as stack:
                stack.callback(box.remove, force=True, v=True)
                return gate.shell_in(lambda path: _stat(client.api, box, path))
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not read the image: {exc}") from exc

    def images(self) -> list[Built]:
        try:
            held = self._client().images.list(name=IMAGE_REPO)
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc
        keys = [(image, tag.rpartition(":")) for image in held for tag in image.tags]
        return [Built(image.id, str(image.attrs.get("Architecture", "")), key, str(image.labels.get(BASE_LABEL, "")),
                      str(image.labels.get(LOCK_LABEL, "")))
                for image, (repo, _, key) in keys if repo == IMAGE_REPO and KEY.fullmatch(key)]

    def remove_image(self, reference: str) -> bool:
        """The tag first (the owner's names stay); a digest name goes with the last tag, or nothing would ever remove it."""
        client = self._client()
        try:
            image = client.images.get(reference)
            client.images.remove(reference)
            with contextlib.suppress(NotFound):
                rest = client.images.get(image.id)
                if all("@" in name for name in rest.tags):
                    client.images.remove(rest.id)
        except NotFound:
            return False
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not remove the image: {exc}") from exc
        return True

    def wait(self, room: str, timeout_s: float) -> int | None:
        """A wait the client gives up on raises one of several errors, by where it was reading, so a failure is a timeout when the room still runs."""
        try:
            box = self._client().containers.get(room_name(room))
            try:
                return int(box.wait(timeout=timeout_s)["StatusCode"])
            except ENGINE_FAILURES:
                box.reload()
                if box.status == "running":
                    return None
                raise
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc

    def logs(self, room: str, limit: int) -> tuple[bytes, bytes]:
        """The json-file log is capped (`recipe.ROOM_LOG`), so reading it whole holds at most that."""
        try:
            box = self._client().containers.get(room_name(room))
            return box.logs(stdout=True, stderr=False)[:limit], box.logs(stdout=False, stderr=True, tail=5)
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc

    def places(self) -> Places:
        try:
            client = self._client()
            info = client.info()
            return desktop.places(info, str(info["DockerRootDir"]), *(str(volume.attrs["Mountpoint"]) for volume in client.volumes.list()))
        except (*ENGINE_FAILURES, KeyError) as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc

    def holds(self, reference: str) -> bool:
        try:
            return bool(self._client().images.list(name=reference))
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc

    def reachable(self) -> bool:
        try:
            return bool(self._client().ping())
        except ENGINE_FAILURES:
            return False

    def runtimes(self) -> frozenset[str]:
        try:
            listed = self._client().info().get("Runtimes") or {}
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc
        return frozenset(str(name) for name in listed)

    def _client(self) -> docker.DockerClient:
        with self._lock:
            if self._built is None:
                self._built = docker.DockerClient(base_url=f"unix://{self._socket}", timeout=ENGINE_TIMEOUT_S)
            return self._built

    def _find(self, name: str, *, network: bool = False) -> Any:
        """The container (or, with `network`, the network) of this name, or None."""
        try:
            return (self._client().networks if network else self._client().containers).get(name)
        except NotFound:
            return None
        except ENGINE_FAILURES as exc:
            raise EngineError(f"the engine did not answer: {exc}") from exc

    def _discard(self, room: str) -> None:
        """What a failed start made, best effort: the failure being reported is the start's, not this."""
        with contextlib.suppress(EngineError):
            self.remove(room)
