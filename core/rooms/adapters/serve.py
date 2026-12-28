"""`openassist rooms`: the broker as a process, on the hop socket only, with no port.

  OPENASSIST_DOCKER_SOCKET        the engine's socket (default /var/run/docker.sock)
  OPENASSIST_ROOMS_PROXY_IMAGE    each room proxy's smokescreen image (default `openassist-smokescreen:local`)
  OPENASSIST_ROOMS_DIR            the audit log's directory (default <data dir>/rooms)
  OPENASSIST_VAULT_URL            the vault (default http://vault)
  OPENASSIST_MCP_URL              the bridge (default http://bridge)
  OPENASSIST_POLICY_DIR           the plugin store, read-only; starts are admitted against it
  OPENASSIST_EXEC_PUBLIC_KEY      the sentinel's public key for call tickets; none refuses every call

Builds stand on `config/plugins/bases.json` and the shipped per-kind Dockerfile templates.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from core import datadir
from core.plugins.adapters.roomstore import PluginStore
from core.rooms.adapters.bridge import HopBridge
from core.rooms.adapters.engine import DEFAULT_SOCKET, ENGINE_TIMEOUT_S, SMOKESCREEN_IMAGE, DockerEngine
from core.rooms.adapters.http import create_app
from core.rooms.adapters import datalock, sources
from core.rooms.adapters.journal import SqliteJournal
from core.rooms.adapters.vault import DEFAULT_URL, URL_ENV, HostdVault
from core.rooms.app import madeback
from core.rooms.app.broker import Broker
from core.rooms.app.fetch import Packages
from core.rooms.app.images import Images
from core.rooms.domain import ticket
from core.rooms.domain.answer import Cleaner
from core.rooms.domain.grants import CALLEE, Grants, GrantsError, agree
from core.rooms.domain.image import Bases, ImageError, parse_bases
from core.rooms.domain.policy import Policy
from core.util import hops, watchdog

if TYPE_CHECKING:
    from core.rooms.adapters.egressdb import SqliteEgress

__all__ = ["RoomsConfigError", "bases_from", "engine_from", "exec_key_from", "grants_from", "images_from", "policy_from", "serve"]

#: How often the sweep looks for rooms past their age.
SWEEP_EVERY_S = 60.0

#: SIGTERM's grace for an in-flight call, under compose's 15 s so the broker ends itself; rooms are reclaimed at next start.
SHUTDOWN_GRACE_S = 8.0


class RoomsConfigError(ValueError):
    """The broker cannot start as configured; the message names the key."""


def bases_from() -> Bases:
    """The shipped bases, closed (an unpinned base stops the start); the gate's busybox goes to the policy and the engine."""
    path = datadir.shipped_root() / "config" / "plugins" / "bases.json"
    try:
        return parse_bases(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ImageError) as exc:
        raise RoomsConfigError(f"{path}: {exc}") from exc


def policy_from(env: Mapping[str, str], bases: Bases) -> Policy:
    return Policy(engine_socket=env.get("OPENASSIST_DOCKER_SOCKET") or DEFAULT_SOCKET, gate_image=bases.gate.image, cert_image=bases.npm.lock)


def engine_from(env: Mapping[str, str], owner: str, bases: Bases, egress: SqliteEgress | None = None) -> DockerEngine:
    """`egress` is where each room's proxy log is kept. An engine given none follows nothing (a journey's own one-shots); `serve` always gives one."""
    return DockerEngine(env.get("OPENASSIST_DOCKER_SOCKET") or DEFAULT_SOCKET, owner=owner,
                        proxy_image=env.get("OPENASSIST_ROOMS_PROXY_IMAGE") or SMOKESCREEN_IMAGE, gate_image=bases.gate.image, egress=egress)


def grants_from(table: hops.Table) -> Grants:
    """The route grants, which refuse the start when they and the hop table name different callers of the broker."""
    grants = Grants()
    try:
        agree(grants, table.callers_of(CALLEE))
    except GrantsError as exc:
        raise RoomsConfigError(str(exc)) from exc
    return grants


def images_from(broker: Broker, engine: DockerEngine, journal: SqliteJournal, bases: Bases) -> Images:
    """The image use case over the shipped bases and templates."""
    shipped = datadir.shipped_root() / "config" / "plugins"
    return Images(broker, engine, bases, {kind: (shipped / f"{kind}.Dockerfile").read_bytes() for kind in ("pypi", "npm", "bundled")}, journal, sources.read,
                  lambda key: _shipped_lock(shipped / "locks", key))


def _shipped_lock(directory: Path, key: str) -> str | None:
    """The lock shipped under a request id, or none; non-text bytes read as what `lock.check` refuses."""
    try:
        return (directory / f"{key}.lock").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def _say(line: str) -> None:
    print(f"  rooms  {line}", file=sys.stderr, flush=True)


def _sweep_forever(broker: Broker) -> None:
    while True:
        try:
            broker.sweep()
        except Exception as exc:                                     # noqa: BLE001
            print(f"  rooms  sweep failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(SWEEP_EVERY_S)


def exec_key_from(env: Mapping[str, str]) -> Ed25519PublicKey | None:
    """The sentinel's public key. Unset is a broker that refuses every call; set to anything else than a key is no broker."""
    raw = env.get("OPENASSIST_EXEC_PUBLIC_KEY", "").strip()
    if not raw:
        return None
    if (key := ticket.public_key(raw)) is None:
        raise RoomsConfigError("OPENASSIST_EXEC_PUBLIC_KEY: not a base64 Ed25519 public key")
    return key


def serve(env: Mapping[str, str] | None = None, *, clean: Cleaner) -> None:
    """`clean` is the output filter, which lives above this package's layer (`core.tools.outputfilter`) and so is handed in."""
    env = os.environ if env is None else env
    if hops.hop_dir() is None:
        raise RoomsConfigError(f"{hops.HOP_DIR_ENV} is not set: the broker answers its hop socket "
                               f"alone and has no other way to be asked")
    bases = bases_from()
    policy = policy_from(env, bases)
    where = Path(env.get("OPENASSIST_ROOMS_DIR") or datadir.data_root() / "rooms")
    try:
        held = datalock.take(where)                              # before the journal or the engine: `reclaim` would remove a running broker's rooms
    except datalock.BrokerRunning as exc:
        raise RoomsConfigError(str(exc)) from exc
    journal = SqliteJournal(where)
    engine = engine_from(env, journal.owner, bases, journal.egress)
    store = Path(env["OPENASSIST_POLICY_DIR"]) if env.get("OPENASSIST_POLICY_DIR") else None
    plugins = PluginStore(store)
    broker = Broker(engine, journal, policy, HostdVault(env.get(URL_ENV) or DEFAULT_URL), bridge=HopBridge(), plugins=plugins,
                    exec_key=exec_key_from(env), clean=clean, probe_image=bases.gate.image, cert_image=bases.npm.lock, egress=journal.egress)
    print("  rooms  the broker: images and folders from the plugin store", flush=True)
    broker.reclaim(_say)                                         # before it answers a call: what the last run left holds tokens no session can use
    madeback.backfill(engine, journal, plugins.image_keys, _say)    # removes nothing: an image made before `made` was kept becomes removable once proven
    threading.Thread(target=_sweep_forever, args=(broker,), daemon=True).start()
    app = create_app(broker, images_from(broker, engine, journal, bases), grants_from(hops.load()), Packages(broker, bases))
    # `/healthz` pings the engine, whose client gives up after `ENGINE_TIMEOUT_S`: a slow engine is not a wedged broker, and an answer that late is.
    watchdog.start("rooms", watchdog.hop_ok("rooms", "/healthz", timeout=ENGINE_TIMEOUT_S + 5))
    try:
        hops.run(app, "rooms", host="127.0.0.1", port=0, tcp=False, graceful_s=SHUTDOWN_GRACE_S)
    finally:
        held.close()
