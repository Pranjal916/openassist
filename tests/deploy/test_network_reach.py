"""Who can reach whom by network, against the hop table: two services may share a network only where the table has a `tcp` row between them or the pair is on the reasoned allowlist (else one could dial the other's TCP listener and skip the peer-uid check)."""

from __future__ import annotations

from itertools import combinations
from pathlib import Path

import pytest
import yaml

from core.util import hops

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
TABLE = REPO / "deploy" / "uids.table"

#: The trusted half is one trust domain on one network; nothing from the agent may be on it.
TRUSTED_HALF = {"console", "sentinel", "vault"}
TRUSTED_NETWORK = "openassist_trusted"  # `PROJECT`_trusted, the name compose gives it
#: The egress proxies meet on `exit`, the network with the route out; none listens for another.
PROXIES = {"smokescreen", "smokescreen-edge", "smokescreen-channels"}
EXIT_NETWORK = "openassist_exit"
#: The gateway's fixed audit queues (`audit.BaseReservedKeys`, gateway/internal/audit/fairness.go), kept in step by hand.
BASE_RESERVED_KEYS = 3


#: The compose project (`name:` in docker-compose.yml): an unnamed network `k` is `openassist_k`.
PROJECT = "openassist"


def _networks(svc: dict) -> set[str]:
    """Network KEYS the service names; none and no `network_mode` means compose's `default`."""
    nets = svc.get("networks") or []
    keys = set(nets.keys() if isinstance(nets, dict) else nets)
    if not keys and not svc.get("network_mode"):
        return {"default"}
    return keys


def _effective(compose: dict, svc: dict) -> set[str]:
    """The networks a service is really on, by the name docker gives them (a top-level `name:` wins, else `<project>_<key>`)."""
    return {_name(compose, key) for key in _networks(svc)}


def _name(compose: dict, key: str) -> str:
    return ((compose.get("networks") or {}).get(key) or {}).get("name") or f"{PROJECT}_{key}"


def _is_init(name: str) -> bool:
    """A root one-shot that applies volume lines and exits; it serves no port."""
    return name.startswith("volume-init")


#: Test doubles that only a layered stack adds, and the networks each may sit on; `stub` is a provider and the page the edge fetches (so also on `egress`).
OVERLAY_DOUBLES = {"stub": {"trusted", "egress"}}


class _Reset:
    """`!reset`: the base value is dropped, and for `networks` that means the `default` network."""


class _Overridden(list):
    """A `networks` value tagged `!override`: it replaces the base list instead of merging."""


def _loader() -> type:
    class Loader(yaml.SafeLoader):
        pass

    def tagged(loader, suffix, node):
        value = (loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode)
                 else loader.construct_mapping(node) if isinstance(node, yaml.MappingNode)
                 else loader.construct_scalar(node))
        if suffix == "reset":
            return _Reset()
        return _Overridden(value) if suffix == "override" and isinstance(value, list) else value

    Loader.add_multi_constructor("!", tagged)
    return Loader


def merged_compose(*files: Path) -> dict:
    """The compose files layered as `docker compose -f a -f b` does, for a service's `networks`: unioned across files unless the later one tags them `!override`."""
    out: dict = {"services": {}, "networks": {}}
    for path in files:
        doc = yaml.load(path.read_text(encoding="utf-8"), Loader=_loader()) or {}
        out["networks"].update(doc.get("networks") or {})
        for name, svc in (doc.get("services") or {}).items():
            have = out["services"].setdefault(name, {"networks": []})
            for key, value in (svc or {}).items():
                if key == "environment":
                    env = (dict(item.split("=", 1) for item in value) if isinstance(value, list)
                           else dict(value or {}))
                    have.setdefault("environment", {}).update({k: str(v) for k, v in env.items()})
                    continue
                if key != "networks":
                    have.setdefault(key, value)
                    continue
                if isinstance(value, _Reset):
                    have["networks"] = []
                    continue
                nets = list(value.keys()) if isinstance(value, dict) else list(value or [])
                if isinstance(value, _Overridden):
                    have["networks"] = nets
                else:
                    have["networks"] = list(dict.fromkeys(have["networks"] + nets))
    return out


def unexplained_shared_networks(table: hops.Table, compose: dict,
                                doubles: dict[str, set[str]] | None = None) -> list[str]:
    services = compose["services"]
    doubles = OVERLAY_DOUBLES if doubles is None else doubles
    tcp = {frozenset((h.caller, h.callee)) for h in table.hops if h.transport == "tcp"}
    out: list[str] = []
    for a, b in combinations(sorted(services), 2):
        if _is_init(a) or _is_init(b):
            continue
        for net in sorted(_effective(compose, services[a]) & _effective(compose, services[b])):
            if frozenset((a, b)) in tcp:
                continue
            if any(x in doubles and _effective(compose, services[x]) <= {f"{PROJECT}_{k}" for k in doubles[x]}
                   for x in (a, b)):
                continue
            if net == TRUSTED_NETWORK and {a, b} <= TRUSTED_HALF:
                continue
            if net == EXIT_NETWORK and {a, b} <= PROXIES:
                continue
            out.append(f"{a} and {b} share the `{net}` network and the hop table has no `tcp` "
                       f"row between them, so {a} could dial {b} by TCP and skip the peer-uid check")
    return out


def _table() -> hops.Table:
    return hops.parse(TABLE.read_text(encoding="utf-8"), source=str(TABLE))


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


DEPLOY = REPO / "deploy"
#: Every stack the repo ships: the base alone and each layering of it.
STACKS = {
    "base": [COMPOSE],
    "journey": [COMPOSE, DEPLOY / "journey.override.yml"],
}


def test_services_share_a_network_only_where_a_tcp_hop_says_so():
    assert unexplained_shared_networks(_table(), _compose()) == []


def test_no_shipped_stack_puts_two_services_on_a_network_without_a_tcp_hop():
    """An overlay can re-attach a service to a network the base file took it off, so every layering is checked."""
    for name, files in STACKS.items():
        assert unexplained_shared_networks(_table(), merged_compose(*files)) == [], name


@pytest.mark.parametrize("stack, overlay, needle", [
    # the overlay alone is five lines and the base file passes by itself: the merge is what is under test, in every layering
    (None, "services:\n  vault:\n    networks: [room]\n", "agent and vault share the `openassist_room` network"),
    ("base", "services:\n  agent:\n    networks: [room, trusted]\n", "agent and console share the `openassist_trusted` network"),
    ("base", "services:\n  agent:\n    networks: !reset null\n  vault:\n    networks: !reset null\n", "agent and vault share the `openassist_default` network"),
    ("base", "networks:\n  room:\n    name: openassist_trusted\n", "agent and console share the `openassist_trusted` network"),
    ("journey", "services:\n  stub:\n    networks: [room]\n", "agent and stub share the `openassist_room` network"),
    ("journey", "networks:\n  trusted:\n    name: openassist_room\n", "agent and stub share the `openassist_room` network"),
], ids=["vault re-added on the room", "agent joins trusted", "!reset to default", "room aliased onto trusted", "double on the room", "trusted aliased onto the room"])
def test_an_overlay_that_joins_the_agent_to_a_trusted_network_is_caught(tmp_path, stack, overlay, needle):
    """Compose MERGES `networks` across `-f` files, `!reset` puts a service on `default`, and a top-level `name:` makes two keys one network; the doubles' allowlist compares network names, not keys."""
    extra = tmp_path / "overlay.yml"
    extra.write_text(overlay, encoding="utf-8")
    for name in ([stack] if stack else list(STACKS)):
        found = unexplained_shared_networks(_table(), merged_compose(*STACKS[name], extra))
        assert any(needle in line for line in found), (name, found)


ROUTE_ENV = "OPENASSIST_ROOM_ROUTE"


def route_statement_problems(compose: dict) -> list[str]:
    """A service stating the agent has no route to it (`OPENASSIST_ROOM_ROUTE=none`) must share no network with the agent."""
    services = compose["services"]
    agent = _effective(compose, services["agent"])
    return [f"{name} says the agent has no route to it and shares {sorted(agent & _effective(compose, svc))} with the agent"
            for name, svc in services.items()
            if name != "agent" and (svc.get("environment") or {}).get(ROUTE_ENV) == "none"
            and agent & _effective(compose, svc)]


def test_a_service_that_states_the_room_has_no_route_shares_no_network_with_the_agent(tmp_path):
    for name, files in STACKS.items():
        merged = merged_compose(*files)
        assert (merged["services"]["console"].get("environment") or {}).get(ROUTE_ENV) == "none", name
        assert route_statement_problems(merged) == [], name
    # NEGATIVE CONTROL: console back on `room` while the statement stays set must fail.
    back = tmp_path / "back.yml"
    back.write_text("services:\n  console:\n    networks: [room]\n", encoding="utf-8")
    for name, files in STACKS.items():
        found = route_statement_problems(merged_compose(*files, back))
        assert any("console says the agent has no route" in x for x in found), name


def test_the_shipped_policy_clears_the_gateways_reserved_audit_keys():
    """The gateway reserves 3 fixed queues plus one `bearer:<service>` per unix caller of the sentinel and refuses to start unless `max_live_caller_keys` exceeds that."""
    import json

    callers = {h.caller for h in _table().hops if h.callee == "sentinel" and h.transport == "unix"}
    ceiling = json.loads((REPO / "config" / "policy.json").read_text())["max_live_caller_keys"]
    assert ceiling > BASE_RESERVED_KEYS + len(callers), (
        f"max_live_caller_keys is {ceiling} and the gateway reserves {BASE_RESERVED_KEYS + len(callers)} keys "
        f"(3 fixed, one per {sorted(callers)})")
